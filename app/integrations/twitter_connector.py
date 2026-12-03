"""X (Twitter) publishing through Composio.

Verified against the live Composio schemas (twitter toolkit 20261101_00):
``TWITTER_UPLOAD_MEDIA`` (required, file_uploadable ``media``; images only, under ~5 MB)
returns a media id, and ``TWITTER_CREATION_OF_A_POST`` posts ``text`` with up to 4
``media_media_ids``. Composio offers no managed OAuth for X, so the connection needs an auth
config with your own X developer app credentials (TWITTER_AUTH_CONFIG_ID).
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

from app.config import Settings
from app.integrations.base_connector import BaseConnector
from app.integrations.video_wait import wait_until_ready
from app.integrations.composio_client import (
    AccountResolver,
    ComposioClient,
    ComposioNotConfiguredError,
    ToolNotAvailableError,
    build_file_value,
    extract_first,
    not_connected_message,
)
from app.integrations.linkedin_connector import outcome_from_error
from app.schemas.connector_schema import ConnectorCapabilities, ConnectorState, ConnectorStatus, PublishOutcome
from app.schemas.input_schema import Platform
from app.schemas.post_schema import ErrorKind, PublishStatus
from app.utils.logger import get_logger
from app.utils.retry_handler import PermanentError

log = get_logger(__name__)

TOOLKIT = "twitter"
MEDIA_ID_KEYS = ("media_id_string", "media_id", "id")
POST_ID_KEYS = ("id", "tweet_id")


class TwitterConnector(BaseConnector):
    platform = Platform.TWITTER
    mode = "composio"
    supports_video = True

    def __init__(self, settings: Settings, client: ComposioClient):
        self.settings = settings
        self.client = client
        self._capabilities: Optional[ConnectorCapabilities] = None
        self._account = AccountResolver(client, TOOLKIT, settings.twitter_connected_account_id)
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        self._capabilities = None
        self._account.reset()
        self.client.reset()

    async def get_capabilities(self, refresh: bool = False) -> ConnectorCapabilities:
        async with self._lock:
            if self._capabilities and not refresh:
                return self._capabilities
            caps = ConnectorCapabilities(platform=self.platform)
            try:
                post_tool = await self.client.get_tool(self.settings.twitter_post_action)
            except ComposioNotConfiguredError as exc:
                caps.notes.append(str(exc))
                return caps  # not cached: configuration may change
            except ToolNotAvailableError as exc:
                caps.verified = True
                caps.notes.append(str(exc))
                self._capabilities = caps
                return caps
            caps.verified = True
            if "text" in post_tool.properties:
                caps.can_publish_text = True
                caps.actions["publish_text"] = post_tool.slug
            else:
                caps.notes.append(f"{post_tool.slug} schema has no 'text' field: {sorted(post_tool.properties)}")
            if caps.can_publish_text and "media_media_ids" in post_tool.properties:
                try:
                    upload = await self.client.get_tool(self.settings.twitter_upload_media_action)
                except ToolNotAvailableError as exc:
                    caps.notes.append(f"Images not attached: {exc}")
                else:
                    if "media" in upload.properties and build_file_value(upload.properties["media"], "probe.png") is not None:
                        caps.can_publish_image = True
                        caps.actions["upload_media"] = upload.slug
                    else:
                        caps.notes.append(f"{upload.slug} has no single-file 'media' field; posts are sent text-only")
            self._capabilities = caps
            return caps

    def _failed(self, exc: BaseException) -> PublishOutcome:
        outcome = outcome_from_error(exc)
        if outcome.error_kind == ErrorKind.AUTH:  # account may have been reconnected: rediscover next time
            self._account.reset()
        return outcome

    async def check_status(self) -> ConnectorStatus:
        lookup = await self._account.get(refresh=True)
        state = ConnectorState(lookup.state)
        caps = await self.get_capabilities() if state == ConnectorState.CONNECTED else None
        return ConnectorStatus(
            platform=self.platform,
            mode=self.mode,
            state=state,
            connected_account_id=lookup.account_id,
            capabilities=caps,
            error=lookup.error,
        )

    async def _upload(self, image_path: Path, account_id: Optional[str]) -> str:
        upload = await self.client.get_tool(self.settings.twitter_upload_media_action)
        args: dict[str, Any] = {"media": build_file_value(upload.properties["media"], str(image_path.resolve()))}
        if "media_category" in upload.properties:
            args["media_category"] = "tweet_image"
        # An uploaded but unused media id is invisible, so the upload is safe to retry.
        data = await self.client.execute(upload.slug, args, toolkit=TOOLKIT, connected_account_id=account_id, mutating=False)
        media_id = extract_first(data, MEDIA_ID_KEYS)
        if not media_id:
            raise PermanentError(f"{upload.slug} returned no media id")
        return media_id

    async def _upload_video(self, video_path: Path, account_id: Optional[str]) -> str:
        """Chunked upload (TWITTER_UPLOAD_LARGE_MEDIA, category tweet_video), then wait for X to process it."""
        s = self.settings
        upload = await self.client.get_tool(s.twitter_upload_video_action)
        value = await self.client.file_value(upload.properties["media"], video_path, upload.slug, TOOLKIT)
        if value is None:
            raise PermanentError(f"{upload.slug} has an unknown media field format")
        args: dict[str, Any] = {"media": value}
        if "media_category" in upload.properties:
            args["media_category"] = "tweet_video"
        data = await self.client.execute(upload.slug, args, toolkit=TOOLKIT, connected_account_id=account_id, mutating=False)
        media_id = extract_first(data, MEDIA_ID_KEYS)
        if not media_id:
            raise PermanentError(f"{upload.slug} returned no media id")

        async def status() -> Optional[str]:
            try:
                tool = await self.client.get_tool(s.twitter_media_status_action)
            except Exception:
                return None
            info = await self.client.execute(tool.slug, {"media_id": media_id}, toolkit=TOOLKIT,
                                             connected_account_id=account_id, mutating=False)
            return extract_first(info, ("state",))

        await wait_until_ready(status, s.video_processing_timeout_seconds)
        return media_id

    async def publish(self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None,
                      video_path: Optional[Path] = None, reply_to: Optional[str] = None) -> PublishOutcome:
        try:
            caps = await self.get_capabilities()
        except Exception as exc:  # transient schema fetch failure
            return outcome_from_error(exc)
        if not caps.can_publish_text:
            return PublishOutcome(
                status=PublishStatus.UNSUPPORTED,
                error="; ".join(caps.notes) or "X publishing action not available",
                error_kind=ErrorKind.UNSUPPORTED,
            )
        warnings: list[str] = []
        try:
            account = await self._account.get()
            if account.state != "CONNECTED":
                return PublishOutcome(
                    status=PublishStatus.FAILED, error=not_connected_message(TOOLKIT, account), error_kind=ErrorKind.AUTH
                )
            args: dict[str, Any] = {"text": text}
            if reply_to:  # a reply under another post (a thread)
                tool = await self.client.get_tool(caps.actions["publish_text"])
                key = next((k for k in ("reply_in_reply_to_tweet_id", "in_reply_to_tweet_id") if k in tool.properties), None)
                if key:
                    args[key] = reply_to
                else:
                    warnings.append("Posted on its own: the X action has no reply field")
            if video_path is not None:
                try:  # an unused uploaded media id is invisible, so falling back to the image is safe
                    args["media_media_ids"] = [await self._upload_video(video_path, account.account_id)]
                    image_path = None
                except Exception as exc:
                    log.warning("X video upload failed: %s", exc)
                    warnings.append(f"Video not attached: X video upload failed ({str(exc)[:160]}); posted with the image")
            if image_path is not None:
                if caps.can_publish_image:
                    args["media_media_ids"] = [await self._upload(image_path, account.account_id)]
                else:
                    warnings.append("Image not attached: the X media upload action is not available")
            data = await self.client.execute(
                caps.actions["publish_text"], args, toolkit=TOOLKIT, connected_account_id=account.account_id, mutating=True
            )
        except Exception as exc:
            return self._failed(exc)
        post_id = extract_first(data, POST_ID_KEYS)
        if not post_id:
            warnings.append("X confirmed success but returned no post id")
        return PublishOutcome(
            status=PublishStatus.PUBLISHED, external_post_id=post_id, warnings=warnings, raw={"keys": sorted(data.keys())[:20]}
        )
