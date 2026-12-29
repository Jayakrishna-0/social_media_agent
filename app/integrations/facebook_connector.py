"""Facebook Page publishing through Composio.

Composio's Facebook toolkit (checked against the live schemas, version 20261211_01):

* ``FACEBOOK_LIST_MANAGED_PAGES`` (optional ``fields``, ``limit``, ``after``): the Pages the user manages.
  ``tasks`` on each Page says what the user's role allows; posting needs ``CREATE_CONTENT``.
* ``FACEBOOK_CREATE_POST`` (required ``page_id``, ``message``): a text post.
* ``FACEBOOK_CREATE_PHOTO_POST`` (required ``page_id``; ``photo`` = a local file, ``message`` = caption).

Meta no longer lets apps post into Facebook groups, so only Pages are offered. Slugs are configurable and
checked against the live schema before use.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from app.integrations.base_connector import UnsupportedOperationError
from app.integrations.channel_connector import MAX_PAGES, ComposioChannelConnector, dicts_with
from app.integrations.composio_client import build_file_value, extract_first
from app.schemas.connector_schema import ConnectorCapabilities, DiscoveredDestination, PublishOutcome
from app.schemas.input_schema import Platform
from app.schemas.post_schema import ErrorKind, PublishStatus
from app.utils.logger import get_logger

log = get_logger(__name__)

PAGE_FIELDS = "id,name,tasks,category"
PHOTO_FIELDS = ("photo", "media")  # file_uploadable fields of the photo action, in order of preference
POST_ID_KEYS = ("post_id", "id")


class FacebookConnector(ComposioChannelConnector):
    platform = Platform.FACEBOOK
    toolkit = "facebook"

    async def _build_capabilities(self, caps: ConnectorCapabilities) -> None:
        s = self.settings
        pages = await self._tool(s.facebook_list_pages_action)
        post = await self._tool(s.facebook_post_action)
        photo = await self._tool(s.facebook_photo_action)
        if pages:
            caps.can_discover_groups = True
            caps.actions["list_destinations"] = pages.slug
        else:
            caps.notes.append(f"Page list action {s.facebook_list_pages_action} not available")
        if post and {"page_id", "message"} <= set(post.properties):
            caps.can_publish_text = True
            caps.actions["publish_text"] = post.slug
        else:
            caps.notes.append(f"Post action {s.facebook_post_action} not available")
        field = _photo_field(photo)
        if photo and field and "page_id" in photo.properties:
            caps.can_publish_image = True
            caps.actions["publish_image"] = photo.slug
        elif photo:
            caps.notes.append(f"{photo.slug} has no file upload field; posts go out without the image")

    async def list_destinations(self) -> list[DiscoveredDestination]:
        caps = await self.get_capabilities()
        if not caps.can_discover_groups:
            raise UnsupportedOperationError("; ".join(caps.notes) or "Facebook Pages cannot be listed")
        account = await self._connected_account()
        pages: dict[str, DiscoveredDestination] = {}
        args: dict[str, Any] = {"fields": PAGE_FIELDS, "limit": 100}
        for _ in range(MAX_PAGES):
            data = await self._read(caps.actions["list_destinations"], args, account)
            for page in dicts_with(data, "id", "name"):
                if "cursors" in page or page["id"] in pages:
                    continue
                pages[page["id"]] = _page(page)
            after = _next_cursor(data)
            if not after:
                break
            args = {**args, "after": after}
        return list(pages.values())

    def _hint(self, message: str) -> Optional[str]:
        low = message.lower()
        if "permission" in low or "(#200)" in low or "(#10)" in low:
            return "Facebook refused: your role on this Page cannot publish, or the app lacks the Page permission. Reconnect Facebook and allow Page access"
        if "page_id" in low and ("invalid" in low or "does not exist" in low):
            return "That Page is no longer available to this account; refresh your Pages in Connections"
        return None

    async def publish(self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None) -> PublishOutcome:
        if not target_id:
            return PublishOutcome(status=PublishStatus.SKIPPED, error="No Facebook Page selected")
        try:
            caps = await self.get_capabilities()
        except Exception as exc:
            return self._failed(exc)
        if not caps.can_publish_text:
            return PublishOutcome(status=PublishStatus.UNSUPPORTED, error_kind=ErrorKind.UNSUPPORTED,
                                  error="; ".join(caps.notes) or "Facebook posting is not available")
        account = await self._account.get()
        if account.state != "CONNECTED":
            return self._not_connected(account)
        warnings: list[str] = []
        use_photo = image_path is not None and caps.can_publish_image
        if image_path is not None and not use_photo:
            warnings.append("Image not attached: the Facebook photo action has no file upload field")
        try:
            tool = await self.client.get_tool(caps.actions["publish_image" if use_photo else "publish_text"])
            args: dict[str, Any] = {"page_id": target_id, "message": text}
            if use_photo:
                field = _photo_field(tool)
                args[field] = build_file_value(tool.properties[field], str(image_path.resolve()))
            data = await self.client.execute(tool.slug, args, toolkit=self.toolkit,
                                             connected_account_id=account.account_id, mutating=True)
        except Exception as exc:
            return self._failed(exc)
        post_id = extract_first(data, POST_ID_KEYS)
        if not post_id:
            warnings.append("Facebook confirmed the post but returned no post id")
        return PublishOutcome(status=PublishStatus.PUBLISHED, external_post_id=post_id, warnings=warnings,
                              raw={"keys": sorted(data.keys())[:20]})


def _photo_field(tool) -> Optional[str]:
    if tool is None:
        return None
    return next((f for f in PHOTO_FIELDS if f in tool.properties and build_file_value(tool.properties[f], "probe.png") is not None),
                None)


def _page(page: dict) -> DiscoveredDestination:
    tasks = page.get("tasks")
    can_post = not isinstance(tasks, list) or "CREATE_CONTENT" in tasks or "MANAGE" in tasks
    return DiscoveredDestination(
        destination_id=page["id"], name=page["name"], kind="page", can_post=can_post,
        problem=None if can_post else "Your role on this Page can't create posts (ask a Page admin for Content access)",
    )


def _next_cursor(data: Any) -> Optional[str]:
    """The 'after' cursor when Facebook says there is a next page."""
    if isinstance(data, dict):
        paging = data.get("paging")
        if isinstance(paging, dict) and paging.get("next"):
            after = (paging.get("cursors") or {}).get("after")
            if isinstance(after, str) and after:
                return after
        for value in data.values():
            found = _next_cursor(value) if isinstance(value, dict) else None
            if found:
                return found
    return None
