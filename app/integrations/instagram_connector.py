"""Instagram publishing through Composio (Business/Creator accounts only).

Verified against the live Composio schemas (instagram toolkit 20261101_00):
``INSTAGRAM_POST_IG_USER_MEDIA`` creates a media container (required ``ig_user_id``; image via
the file_uploadable ``image_file`` or a public ``image_url``; ``caption``), then
``INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH`` publishes it (required ``ig_user_id``, ``creation_id``).
``INSTAGRAM_GET_USER_INFO`` returns the account's IG user id. Instagram has no text-only posts.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

from app.auth.context import PerUser
from app.config import Settings
from app.integrations.base_connector import BaseConnector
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

TOOLKIT = "instagram"
IMAGE_FIELD = "image_file"
CONTAINER_ID_KEYS = ("id", "creation_id", "container_id")
POST_ID_KEYS = ("id", "media_id", "post_id")
PUBLISH_WAIT_SECONDS = 60
VIDEO_FIELD = "video_file"
VIDEO_PUBLISH_WAIT_SECONDS = 300  # Reels take 30-120 s (sometimes more) to process


class InstagramConnector(BaseConnector):
    supports_video = True
    platform = Platform.INSTAGRAM
    mode = "composio"

    def __init__(self, settings: Settings, client: ComposioClient):
        self.settings = settings
        self.client = client
        self._capabilities: Optional[ConnectorCapabilities] = None
        # Each user's Instagram account id; the INSTAGRAM_USER_ID pin applies to the owner only.
        self._ig_user_ids: PerUser[str] = PerUser(lambda u: settings.instagram_user_id if u.uses_env_pins else None)
        self._account = AccountResolver(client, TOOLKIT, settings.instagram_connected_account_id)
        self._lock = asyncio.Lock()

    @property
    def _ig_user_id(self) -> Optional[str]:
        return self._ig_user_ids.get()

    @_ig_user_id.setter
    def _ig_user_id(self, value: Optional[str]) -> None:
        self._ig_user_ids.set(value)

    def invalidate(self) -> None:
        self._capabilities = None
        self._ig_user_ids.reset()
        self._account.reset()
        self.client.reset()

    async def get_capabilities(self, refresh: bool = False) -> ConnectorCapabilities:
        async with self._lock:
            if self._capabilities and not refresh:
                return self._capabilities
            caps = ConnectorCapabilities(platform=self.platform)
            try:
                create = await self.client.get_tool(self.settings.instagram_create_media_action)
                publish = await self.client.get_tool(self.settings.instagram_publish_action)
            except ComposioNotConfiguredError as exc:
                caps.notes.append(str(exc))
                return caps  # not cached: configuration may change
            except ToolNotAvailableError as exc:
                caps.verified = True
                caps.notes.append(str(exc))
                self._capabilities = caps
                return caps
            caps.verified = True
            image_ok = IMAGE_FIELD in create.properties and build_file_value(create.properties[IMAGE_FIELD], "probe.jpg") is not None
            if not image_ok:
                caps.notes.append(f"{create.slug} has no single-file '{IMAGE_FIELD}' upload field: {sorted(create.properties)}")
            elif "creation_id" not in publish.properties:
                caps.notes.append(f"{publish.slug} has no 'creation_id' field: {sorted(publish.properties)}")
            else:
                caps.can_publish_image = True
                caps.actions["create_media"] = create.slug
                caps.actions["publish_media"] = publish.slug
            caps.notes.append("Instagram posts always need an image; text-only posts are not possible")
            self._capabilities = caps
            return caps

    def _failed(self, exc: BaseException) -> PublishOutcome:
        outcome = outcome_from_error(exc)
        if outcome.error_kind == ErrorKind.AUTH:  # account may have been reconnected: rediscover next time
            self._account.reset()
            self._ig_user_ids.reset()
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

    async def _resolve_ig_user_id(self, account_id: Optional[str]) -> str:
        """IG user id of the connected Business/Creator account (INSTAGRAM_GET_USER_INFO)."""
        if self._ig_user_id:
            return self._ig_user_id
        data = await self.client.execute(
            self.settings.instagram_user_info_action, {}, toolkit=TOOLKIT, connected_account_id=account_id, mutating=False
        )
        user_id = extract_first(data, ("id", "user_id", "ig_user_id"))
        if not user_id:
            raise PermanentError("Could not determine the Instagram user id from the profile response; set INSTAGRAM_USER_ID")
        self._ig_user_id = user_id
        return user_id

    async def publish(self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None,
                      video_path: Optional[Path] = None) -> PublishOutcome:
        if image_path is None and video_path is None:
            return PublishOutcome(
                status=PublishStatus.FAILED, error="Instagram posts need an image", error_kind=ErrorKind.PERMANENT
            )
        try:
            caps = await self.get_capabilities()
        except Exception as exc:  # transient schema fetch failure
            return outcome_from_error(exc)
        if not caps.can_publish_image:
            return PublishOutcome(
                status=PublishStatus.UNSUPPORTED,
                error="; ".join(caps.notes) or "Instagram publishing actions not available",
                error_kind=ErrorKind.UNSUPPORTED,
            )
        try:
            account = await self._account.get()
            if account.state != "CONNECTED":
                return PublishOutcome(
                    status=PublishStatus.FAILED, error=not_connected_message(TOOLKIT, account), error_kind=ErrorKind.AUTH
                )
            ig_user_id = await self._resolve_ig_user_id(account.account_id)
            create = await self.client.get_tool(caps.actions["create_media"])
            publish = await self.client.get_tool(caps.actions["publish_media"])
        except Exception as exc:
            return self._failed(exc)

        # Sent as-is: Composio URL-encodes the caption itself. Pre-encoding '#' as '%23' (as the
        # schema text suggests) shows up literally on Instagram.
        args: dict[str, Any] = {"ig_user_id": ig_user_id, "caption": text}
        warnings: list[str] = []
        creation_id, wait = None, PUBLISH_WAIT_SECONDS
        video_value = (build_file_value(create.properties[VIDEO_FIELD], str(video_path.resolve()))
                       if video_path is not None and VIDEO_FIELD in create.properties else None)
        if video_path is not None and video_value is None:
            warnings.append("Video not attached: the Instagram action has no video upload field; posted with the image")
        if video_value is not None:
            reel = {**args, VIDEO_FIELD: video_value, "media_type": "REELS"}
            if "share_to_feed" in create.properties:
                reel["share_to_feed"] = True
            try:  # an unpublished container is invisible, so falling back to the image is safe
                container = await self.client.execute(create.slug, reel, toolkit=TOOLKIT,
                                                      connected_account_id=account.account_id, mutating=False)
                creation_id = extract_first(container, CONTAINER_ID_KEYS)
                wait = VIDEO_PUBLISH_WAIT_SECONDS
            except Exception as exc:
                log.warning("Instagram Reel upload failed: %s", exc)
                warnings.append(f"Video not attached: Instagram Reel upload failed ({str(exc)[:160]}); posted with the image")
        if creation_id is None and image_path is None:
            return PublishOutcome(status=PublishStatus.FAILED, error=warnings[-1] if warnings else "Instagram posts need an image",
                                  error_kind=ErrorKind.PERMANENT, warnings=warnings)
        try:
            if creation_id is None:
                # A container is not visible to anyone until it is published, so this step is safe to retry.
                container = await self.client.execute(
                    create.slug, {**args, IMAGE_FIELD: build_file_value(create.properties[IMAGE_FIELD], str(image_path.resolve()))},
                    toolkit=TOOLKIT, connected_account_id=account.account_id, mutating=False,
                )
                creation_id = extract_first(container, CONTAINER_ID_KEYS)
            if not creation_id:
                raise PermanentError(f"{create.slug} returned no container id")
            publish_args: dict[str, Any] = {"ig_user_id": ig_user_id, "creation_id": creation_id}
            if "max_wait_seconds" in publish.properties:
                publish_args["max_wait_seconds"] = wait
            data = await self.client.execute(
                publish.slug, publish_args, toolkit=TOOLKIT, connected_account_id=account.account_id, mutating=True
            )
        except Exception as exc:
            return self._failed(exc)
        post_id = extract_first(data, POST_ID_KEYS)
        if not post_id:
            warnings.append("Instagram confirmed success but returned no media id")
        return PublishOutcome(
            status=PublishStatus.PUBLISHED, external_post_id=post_id, warnings=warnings, raw={"keys": sorted(data.keys())[:20]}
        )
