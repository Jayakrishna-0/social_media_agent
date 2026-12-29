"""Slack publishing through Composio.

Composio's Slack toolkit (checked against the live schemas, version 20261211_01):

* ``SLACK_LIST_CONVERSATIONS`` (``types``, ``exclude_archived``, ``limit``, ``cursor``): the channels.
* ``SLACK_SEND_MESSAGE`` (required ``channel``; ``markdown_text``): a message. ``SLACK_CHAT_POST_MESSAGE``
  (``text``) is the older one and is used when the first is missing.
* ``SLACK_UPLOAD_OR_CREATE_A_FILE_IN_SLACK`` (``file`` = a local file, ``channels``, ``initial_comment``):
  shares the picture into the channel with the post text as its message, so text and image arrive together.

Only channels the connected account is a member of are offered: Slack refuses posts to the others
("not_in_channel"). Slugs are configurable and checked against the live schema before use.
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

TEXT_FIELDS = ("markdown_text", "text")
CHANNEL_FIELDS = ("channel", "channel_id")
UPLOAD_CHANNEL_FIELDS = ("channels", "channel", "channel_id")
UPLOAD_TEXT_FIELDS = ("initial_comment",)
MESSAGE_ID_KEYS = ("ts", "message_ts")
FILE_ID_KEYS = ("id", "file_id")


def _first(props: dict, names: tuple[str, ...]) -> Optional[str]:
    return next((n for n in names if n in props), None)


class SlackConnector(ComposioChannelConnector):
    platform = Platform.SLACK
    toolkit = "slack"

    async def _build_capabilities(self, caps: ConnectorCapabilities) -> None:
        s = self.settings
        listing = await self._tool(s.slack_list_channels_action)
        send = await self._tool(s.slack_post_action) or await self._tool(s.slack_post_action_fallback)
        upload = await self._tool(s.slack_upload_action)
        if listing:
            caps.can_discover_groups = True
            caps.actions["list_destinations"] = listing.slug
        else:
            caps.notes.append(f"Channel list action {s.slack_list_channels_action} not available")
        if send and _first(send.properties, CHANNEL_FIELDS) and _first(send.properties, TEXT_FIELDS):
            caps.can_publish_text = True
            caps.actions["publish_text"] = send.slug
        else:
            caps.notes.append(f"Message action {s.slack_post_action} not available")
        if upload and _upload_ready(upload):
            caps.can_publish_image = True
            caps.actions["publish_image"] = upload.slug
        elif upload:
            caps.notes.append(f"{upload.slug} cannot share a file into a channel; posts go out without the image")

    async def list_destinations(self) -> list[DiscoveredDestination]:
        caps = await self.get_capabilities()
        if not caps.can_discover_groups:
            raise UnsupportedOperationError("; ".join(caps.notes) or "Slack channels cannot be listed")
        account = await self._connected_account()
        channels: dict[str, DiscoveredDestination] = {}
        args: dict[str, Any] = {"types": "public_channel,private_channel", "exclude_archived": True, "limit": 200}
        for _ in range(MAX_PAGES):
            data = await self._read(caps.actions["list_destinations"], args, account)
            for item in dicts_with(data, "id", "name"):
                found = _channel(item)
                if found and found.destination_id not in channels:
                    channels[found.destination_id] = found
            cursor = _next_cursor(data)
            if not cursor:
                break
            args = {**args, "cursor": cursor}
        return list(channels.values())

    def _hint(self, message: str) -> Optional[str]:
        low = message.lower()
        if "not_in_channel" in low:
            return "Not a member of this Slack channel: join it in Slack (or type /invite and add the app there), then try again"
        if "channel_not_found" in low:
            return "That Slack channel no longer exists or is not visible to this account; refresh your channels in Connections"
        if "is_archived" in low:
            return "That Slack channel is archived"
        if "restricted_action" in low:
            return "Posting in this Slack channel is restricted by the workspace"
        return None

    async def publish(self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None) -> PublishOutcome:
        if not target_id:
            return PublishOutcome(status=PublishStatus.SKIPPED, error="No Slack channel selected")
        try:
            caps = await self.get_capabilities()
        except Exception as exc:
            return self._failed(exc)
        if not caps.can_publish_text:
            return PublishOutcome(status=PublishStatus.UNSUPPORTED, error_kind=ErrorKind.UNSUPPORTED,
                                  error="; ".join(caps.notes) or "Slack posting is not available")
        account = await self._account.get()
        if account.state != "CONNECTED":
            return self._not_connected(account)
        warnings: list[str] = []
        use_upload = image_path is not None and caps.can_publish_image
        if image_path is not None and not use_upload:
            warnings.append("Image not attached: the Slack file upload is not available")
        try:
            tool = await self.client.get_tool(caps.actions["publish_image" if use_upload else "publish_text"])
            props = tool.properties
            if use_upload:  # one message: the picture with the post text above it
                file_field = _file_field(tool)
                args: dict[str, Any] = {
                    file_field: build_file_value(props[file_field], str(image_path.resolve())),
                    _first(props, UPLOAD_CHANNEL_FIELDS): target_id,
                    _first(props, UPLOAD_TEXT_FIELDS): text,
                }
                if "title" in props:
                    args["title"] = image_path.stem[:80]
            else:
                args = {_first(props, CHANNEL_FIELDS): target_id, _first(props, TEXT_FIELDS): text}
                if "unfurl_links" in props:
                    args["unfurl_links"] = True  # show the website preview under a link
            data = await self.client.execute(tool.slug, args, toolkit=self.toolkit,
                                             connected_account_id=account.account_id, mutating=True)
        except Exception as exc:
            return self._failed(exc)
        post_id = extract_first(data, MESSAGE_ID_KEYS) or (extract_first(data, FILE_ID_KEYS) if use_upload else None)
        if not post_id:
            warnings.append("Slack confirmed the message but returned no id")
        return PublishOutcome(status=PublishStatus.PUBLISHED, external_post_id=post_id, warnings=warnings,
                              raw={"keys": sorted(data.keys())[:20]})


def _file_field(tool) -> Optional[str]:
    return next((n for n, sub in tool.properties.items() if build_file_value(sub, "probe.png") is not None), None)


def _upload_ready(tool) -> bool:
    props = tool.properties
    return bool(_file_field(tool) and _first(props, UPLOAD_CHANNEL_FIELDS) and _first(props, UPLOAD_TEXT_FIELDS))


def _channel(item: dict) -> Optional[DiscoveredDestination]:
    """A channel the account can post in, from one conversations.list entry (None for anything else)."""
    cid = item["id"]
    if not cid[:1] in ("C", "G"):  # users (U...), DMs (D...) and teams (T...) are not channels
        return None
    if item.get("is_im") or item.get("is_mpim") or item.get("is_archived"):
        return None
    if item.get("is_member") is False:  # Slack refuses posts to channels the account has not joined
        return None
    private = bool(item.get("is_private") or item.get("is_group"))
    name = item["name"]
    return DiscoveredDestination(destination_id=cid, name=name if name.startswith("#") else f"#{name}",
                                 kind="private_channel" if private else "channel")


def _next_cursor(data: Any) -> Optional[str]:
    cursor = extract_first(data, ("next_cursor",))
    return cursor or None
