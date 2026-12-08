"""LinkedIn publishing through Composio.

Documented Composio LinkedIn toolkit (docs.composio.dev/toolkits/linkedin, checked 2026-11):
``LINKEDIN_CREATE_LINKED_IN_POST`` (required: ``author``, ``commentary``; optional ``images``,
``visibility``, ``lifecycleState``...) and ``LINKEDIN_GET_MY_INFO`` (author identity).
The slugs are configurable and are verified against the live schema before use; the
``images`` element format is undocumented, so images are attached only when the live schema
exposes an unambiguous file_uploadable field.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

from app.auth.context import PerUser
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
from app.schemas.connector_schema import ConnectorCapabilities, ConnectorState, ConnectorStatus, PublishOutcome
from app.schemas.input_schema import Platform
from app.schemas.post_schema import ErrorKind, PublishStatus
from app.utils.logger import get_logger
from app.utils.retry_handler import AmbiguousError, AuthError, PermanentError, TransientError

log = get_logger(__name__)

TOOLKIT = "linkedin"
TEXT_FIELDS = ("commentary", "text", "content")
POST_ID_KEYS = ("id", "post_id", "postId", "urn", "x-restli-id", "x_restli_id", "share_urn", "activity")


def outcome_from_error(exc: BaseException) -> PublishOutcome:
    if isinstance(exc, AuthError):
        kind = ErrorKind.AUTH
    elif isinstance(exc, AmbiguousError):
        kind = ErrorKind.AMBIGUOUS
    elif isinstance(exc, TransientError):
        kind = ErrorKind.TRANSIENT
    else:
        kind = ErrorKind.PERMANENT
    return PublishOutcome(status=PublishStatus.FAILED, error=str(exc), error_kind=kind)


class LinkedInConnector(BaseConnector):
    platform = Platform.LINKEDIN
    mode = "composio"
    supports_video = True

    def __init__(self, settings: Settings, client: ComposioClient):
        self.settings = settings
        self.client = client
        self._capabilities: Optional[ConnectorCapabilities] = None
        # Each user's LinkedIn author; the LINKEDIN_AUTHOR_URN pin applies to the owner only.
        self._author_urns: PerUser[str] = PerUser(lambda u: settings.linkedin_author_urn if u.uses_env_pins else None)
        self._account = AccountResolver(client, TOOLKIT, settings.linkedin_connected_account_id)
        self._lock = asyncio.Lock()

    @property
    def _author_urn(self) -> Optional[str]:
        return self._author_urns.get()

    @_author_urn.setter
    def _author_urn(self, value: Optional[str]) -> None:
        self._author_urns.set(value)

    def invalidate(self) -> None:
        self._capabilities = None
        self._author_urns.reset()
        self._account.reset()
        self.client.reset()

    async def get_capabilities(self, refresh: bool = False) -> ConnectorCapabilities:
        async with self._lock:
            if self._capabilities and not refresh:
                return self._capabilities
            caps = ConnectorCapabilities(platform=self.platform)
            try:
                post_tool = await self.client.get_tool(self.settings.linkedin_post_action)
            except ComposioNotConfiguredError as exc:
                caps.notes.append(str(exc))
                return caps  # not cached: configuration may change
            except ToolNotAvailableError as exc:
                caps.verified = True
                caps.notes.append(str(exc))
                self._capabilities = caps
                return caps
            props = post_tool.properties
            text_field = next((f for f in TEXT_FIELDS if f in props), None)
            caps.verified = True
            if text_field and "author" in props:
                caps.can_publish_text = True
                caps.actions["publish_text"] = post_tool.slug
            else:
                caps.notes.append(f"{post_tool.slug} schema has no recognised author/text fields: {sorted(props)}")
            if "images" in props and build_file_value(props["images"], "probe.png") is not None:
                caps.can_publish_image = True
                caps.actions["publish_image"] = post_tool.slug
            elif "images" in props:
                caps.notes.append("'images' field exists but its element schema is not a single file upload; posts are sent text-only")
            if not self.settings.linkedin_author_urn:  # capabilities are shared by every user
                caps.actions["profile"] = self.settings.linkedin_profile_action
            self._capabilities = caps
            return caps

    def _failed(self, exc: BaseException) -> PublishOutcome:
        outcome = outcome_from_error(exc)
        if outcome.error_kind == ErrorKind.AUTH:  # account may have been reconnected: rediscover next time
            self._account.reset()
            self._author_urns.reset()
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

    async def _resolve_author(self, account_id: Optional[str]) -> str:
        """Author URN fetched automatically from the connected profile (LINKEDIN_GET_MY_INFO)."""
        if self._author_urn:
            return self._author_urn
        data = await self.client.execute(
            self.settings.linkedin_profile_action,
            {},
            toolkit=TOOLKIT,
            connected_account_id=account_id,
            mutating=False,
        )
        urn = extract_first(data, ("author_urn", "urn", "person_urn"))
        if urn and urn.startswith("urn:li:"):
            self._author_urn = urn
            return urn
        member_id = extract_first(data, ("sub", "id", "person_id"))
        if not member_id:
            raise PermanentError("Could not determine LinkedIn member id from profile response; set LINKEDIN_AUTHOR_URN")
        self._author_urn = member_id if member_id.startswith("urn:li:") else f"urn:li:person:{member_id}"
        return self._author_urn

    async def _publish_video(self, text: str, video_path: Path) -> tuple[Optional[PublishOutcome], Optional[str]]:
        """Upload the MP4 (LINKEDIN_UPLOAD_VIDEO), wait until LinkedIn has processed it, post it
        (LINKEDIN_CREATE_VIDEO_POST). Returns (outcome, None) once something was posted or the post
        step failed, or (None, warning) when the video could not be prepared, so the caller posts
        the image instead."""
        s = self.settings
        try:
            upload = await self.client.get_tool(s.linkedin_upload_video_action)
            post = await self.client.get_tool(s.linkedin_video_post_action)
            account = await self._account.get()
            if account.state != "CONNECTED":
                return PublishOutcome(status=PublishStatus.FAILED, error=not_connected_message(TOOLKIT, account),
                                      error_kind=ErrorKind.AUTH), None
            value = await self.client.file_value(upload.properties.get("file", {}), video_path, upload.slug, TOOLKIT)
            if value is None:
                return None, "Video not attached: LinkedIn's video upload field has an unknown format"
            data = await self.client.execute(upload.slug, {"file": value}, toolkit=TOOLKIT,
                                             connected_account_id=account.account_id, mutating=False)
            urn = next((v for v in _strings(data) if v.startswith("urn:li:video:")), None)
            if not urn:
                return None, f"Video not attached: {upload.slug} returned no video URN"

            async def status() -> Optional[str]:
                try:
                    tool = await self.client.get_tool(s.linkedin_get_videos_action)
                except ToolNotAvailableError:
                    return None
                args = {"video_urn": urn} if "video_urn" in tool.properties else {"video_ids": [urn]}
                info = await self.client.execute(tool.slug, args, toolkit=TOOLKIT,
                                                 connected_account_id=account.account_id, mutating=False)
                return extract_first(info, ("status",))

            await wait_until_ready(status, s.video_processing_timeout_seconds)
        except Exception as exc:  # nothing has been posted yet: fall back to the image post
            log.warning("LinkedIn video upload failed: %s", exc)
            return None, f"Video not attached: LinkedIn video upload failed ({str(exc)[:160]}); posted with the image"
        args: dict[str, Any] = {"video_urn": urn, "commentary": text}
        if "visibility" in post.properties and s.linkedin_visibility in (post.properties["visibility"].get("enum") or [s.linkedin_visibility]):
            args["visibility"] = s.linkedin_visibility
        try:
            data = await self.client.execute(post.slug, args, toolkit=TOOLKIT,
                                             connected_account_id=account.account_id, mutating=True)
        except Exception as exc:
            return self._failed(exc), None
        post_id = extract_first(data, POST_ID_KEYS)
        return PublishOutcome(status=PublishStatus.PUBLISHED, external_post_id=post_id,
                              warnings=[] if post_id else ["LinkedIn confirmed success but returned no post id"],
                              raw={"keys": sorted(data.keys())[:20], "video_urn": urn}), None

    async def publish(self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None,
                      video_path: Optional[Path] = None) -> PublishOutcome:
        video_warning = None
        if video_path is not None:
            outcome, video_warning = await self._publish_video(text, video_path)
            if outcome is not None:
                return outcome
        outcome = await self._publish_post(text, image_path)
        if video_warning:
            outcome.warnings = [video_warning, *outcome.warnings]
        return outcome

    async def _publish_post(self, text: str, image_path: Optional[Path] = None) -> PublishOutcome:
        try:
            caps = await self.get_capabilities()
        except Exception as exc:  # transient schema fetch failure
            return outcome_from_error(exc)
        if not caps.can_publish_text:
            return PublishOutcome(
                status=PublishStatus.UNSUPPORTED,
                error="; ".join(caps.notes) or "LinkedIn publishing action not available",
                error_kind=ErrorKind.UNSUPPORTED,
            )
        try:
            account = await self._account.get()
            if account.state != "CONNECTED":
                return PublishOutcome(
                    status=PublishStatus.FAILED, error=not_connected_message(TOOLKIT, account), error_kind=ErrorKind.AUTH
                )
            author = await self._resolve_author(account.account_id)
            post_tool = await self.client.get_tool(caps.actions["publish_text"])
        except Exception as exc:
            return self._failed(exc)

        props = post_tool.properties
        text_field = next(f for f in TEXT_FIELDS if f in props)
        args: dict[str, Any] = {"author": author, text_field: text}
        if "visibility" in props:
            args["visibility"] = self.settings.linkedin_visibility
        if "lifecycleState" in props:
            args["lifecycleState"] = "PUBLISHED"
        warnings: list[str] = []
        if image_path is not None:
            if caps.can_publish_image:
                args["images"] = build_file_value(props["images"], str(image_path.resolve()))
            else:
                warnings.append("Image not attached: the LinkedIn action schema does not expose a verifiable image upload field")

        try:
            data = await self.client.execute(
                post_tool.slug, args, toolkit=TOOLKIT, connected_account_id=account.account_id, mutating=True
            )
        except Exception as exc:
            return self._failed(exc)
        post_id = extract_first(data, POST_ID_KEYS)
        if not post_id:
            warnings.append("LinkedIn confirmed success but returned no post id")
        return PublishOutcome(
            status=PublishStatus.PUBLISHED,
            external_post_id=post_id,
            warnings=warnings,
            raw={"keys": sorted(data.keys())[:20]},
        )


def _strings(data: Any):
    """Every string value in a response, depth first (the video URN's key name is not documented)."""
    if isinstance(data, str):
        yield data
    elif isinstance(data, dict):
        for value in data.values():
            yield from _strings(value)
    elif isinstance(data, list):
        for value in data:
            yield from _strings(value)
