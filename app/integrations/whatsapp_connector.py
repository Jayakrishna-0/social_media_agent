"""WhatsApp publishing through Composio.

Composio's WhatsApp toolkit wraps the WhatsApp Business (Cloud) API. Its documented send
tools (``WHATSAPP_SEND_MESSAGE``, ``WHATSAPP_SEND_MEDIA``) describe individual phone-number
recipients; a ``WHATSAPP_LIST_GROUPS`` tool is listed for group discovery. We therefore do NOT
assume group messaging: it is enabled only when the live send-tool schema explicitly accepts a
group recipient (e.g. a ``recipient_type`` enum containing "group"). Otherwise every group
destination is reported as UNSUPPORTED. The connector is isolated so another provider can be
added later without touching the agents.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from app.auth.context import PerUser, current_user
from app.config import Settings
from app.integrations.base_connector import GroupCapableConnector, UnsupportedOperationError
from app.integrations.composio_client import (
    AccountLookup,
    AccountResolver,
    ComposioClient,
    ComposioNotConfiguredError,
    ToolNotAvailableError,
    ToolSpec,
    build_file_value,
    extract_first,
    not_connected_message,
    schema_mentions,
)
from app.integrations.linkedin_connector import outcome_from_error
from app.schemas.connector_schema import (
    ConnectorCapabilities,
    ConnectorState,
    ConnectorStatus,
    DiscoveredGroup,
    PublishOutcome,
)
from app.schemas.input_schema import Platform
from app.schemas.post_schema import ErrorKind, PublishStatus
from app.utils.file_handler import media_key
from app.utils.logger import get_logger

log = get_logger(__name__)

TOOLKIT = "whatsapp"
TEXT_FIELDS = ("text", "body", "message")
RECIPIENT_FIELDS = ("to_number", "to", "recipient", "group_id")
RECIPIENT_TYPE_FIELDS = ("recipient_type", "to_type")
MESSAGE_ID_KEYS = ("wamid", "message_id", "id")


def _supports_group_recipient(tool: ToolSpec) -> Optional[str]:
    """Return the recipient-type field name if the schema explicitly allows group recipients."""
    for name in RECIPIENT_TYPE_FIELDS:
        sub = tool.properties.get(name)
        if sub and schema_mentions(sub, "group"):
            return name
    return None


def _first(props: dict[str, Any], names: tuple[str, ...]) -> Optional[str]:
    return next((n for n in names if n in props), None)


class WhatsAppConnector(GroupCapableConnector):
    platform = Platform.WHATSAPP
    mode = "composio"

    def __init__(self, settings: Settings, client: ComposioClient):
        self.settings = settings
        self.client = client
        self._account = AccountResolver(client, TOOLKIT, settings.whatsapp_connected_account_id)
        # Per user: each account has its own sender number, and whether it can message groups
        # depends on that number. The WHATSAPP_PHONE_NUMBER_ID pin applies to the owner only.
        self._phone_ids: PerUser[str] = PerUser(lambda u: settings.whatsapp_phone_number_id if u.uses_env_pins else None)
        self._caps: PerUser[ConnectorCapabilities] = PerUser()
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def _phone_number_id(self) -> Optional[str]:
        return self._phone_ids.get()

    @_phone_number_id.setter
    def _phone_number_id(self, value: Optional[str]) -> None:
        self._phone_ids.set(value)

    @property
    def _capabilities(self) -> Optional[ConnectorCapabilities]:
        return self._caps.get()

    @_capabilities.setter
    def _capabilities(self, value: Optional[ConnectorCapabilities]) -> None:
        self._caps.set(value)

    @property
    def _lock(self) -> asyncio.Lock:
        return self._locks.setdefault(current_user().composio_user_id, asyncio.Lock())

    def invalidate(self) -> None:
        self._caps.reset()
        self._phone_ids.reset()
        self._account.reset()
        self.client.reset()

    def _failed(self, exc: BaseException) -> PublishOutcome:
        outcome = outcome_from_error(exc)
        if outcome.error_kind == ErrorKind.AUTH:  # rediscover the account/phone on the next attempt
            self.invalidate()
        return outcome

    async def _tool(self, slug: str) -> Optional[ToolSpec]:
        try:
            return await self.client.get_tool(slug)
        except ToolNotAvailableError:
            return None

    async def _resolve_phone_number_id(self, account: AccountLookup) -> Optional[str]:
        """Sender phone_number_id, discovered from Composio: env pin -> connected account -> phone-numbers tool."""
        if self._phone_number_id:
            return self._phone_number_id
        phone_id = account.fields.get("phone_number_id")
        if not phone_id:
            tool = await self._tool(self.settings.whatsapp_phone_numbers_action)
            if tool is not None:
                args = {r: account.fields[r] for r in tool.required if r in account.fields}
                waba = next((account.fields[k] for k in ("waba_id", "whatsapp_business_account_id", "business_account_id") if k in account.fields), None)
                for name in tool.required:
                    if name not in args and waba and ("waba" in name or "business_account" in name):
                        args[name] = waba
                if all(r in args for r in tool.required):
                    data = await self.client.execute(
                        tool.slug, args, toolkit=TOOLKIT, connected_account_id=account.account_id, mutating=False
                    )
                    phone_id = _first_phone_number_id(data)
        if phone_id:
            self._phone_number_id = phone_id
            log.info("Using WhatsApp sender phone_number_id %s from Composio", phone_id)
        return phone_id

    async def get_capabilities(self, refresh: bool = False) -> ConnectorCapabilities:
        async with self._lock:
            if self._capabilities and not refresh:
                return self._capabilities
            caps = ConnectorCapabilities(platform=self.platform)
            try:
                send_text = await self._tool(self.settings.whatsapp_send_text_action)
                send_media = await self._tool(self.settings.whatsapp_send_media_action)
                list_groups = await self._tool(self.settings.whatsapp_list_groups_action)
            except ComposioNotConfiguredError as exc:
                caps.notes.append(str(exc))
                return caps
            caps.verified = True
            cacheable = True

            if list_groups:
                caps.can_discover_groups = True
                caps.actions["list_groups"] = list_groups.slug
            else:
                caps.notes.append(f"Group discovery action {self.settings.whatsapp_list_groups_action} not available")

            if send_text is None:
                caps.notes.append(f"Send action {self.settings.whatsapp_send_text_action} not available")
            else:
                props = send_text.properties
                phone_id = self._phone_number_id
                if "phone_number_id" in send_text.required and not phone_id:
                    account = await self._account.get()
                    if account.state == "CONNECTED":
                        phone_id = await self._resolve_phone_number_id(account)
                    else:
                        cacheable = False  # re-check once the account is connected
                if "phone_number_id" in send_text.required and not phone_id:
                    caps.notes.append(
                        "Could not discover the WhatsApp sender phone_number_id from the connected Composio account"
                    )
                elif _first(props, TEXT_FIELDS) and _first(props, RECIPIENT_FIELDS):
                    caps.can_publish_text = True
                    caps.actions["send_text"] = send_text.slug
                    if _supports_group_recipient(send_text):
                        caps.can_message_groups = True
                    else:
                        caps.notes.append(
                            f"{send_text.slug} only documents individual phone-number recipients; "
                            "sending to WhatsApp groups is not supported by this integration"
                        )

            if send_media and caps.can_message_groups and _supports_group_recipient(send_media):
                media_props = send_media.properties
                file_field = next((n for n, s in media_props.items() if build_file_value(s, "probe.png") is not None), None)
                if file_field:
                    caps.can_publish_image = True
                    caps.actions["send_media"] = send_media.slug
                elif "link" in media_props and self.settings.public_media_base_url:
                    caps.can_publish_image = True
                    caps.actions["send_media"] = send_media.slug
                else:
                    caps.notes.append("Media send needs a public URL; set PUBLIC_MEDIA_BASE_URL to attach images")
            if cacheable:
                self._capabilities = caps
            return caps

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

    def _base_args(self, tool: ToolSpec) -> dict[str, Any]:
        args: dict[str, Any] = {}
        if "phone_number_id" in tool.properties and self._phone_number_id:
            args["phone_number_id"] = self._phone_number_id
        return args

    async def _connected(self) -> AccountLookup:
        account = await self._account.get()
        if account.state == "CONNECTED" and not self._phone_number_id:
            await self._resolve_phone_number_id(account)
        return account

    async def list_groups(self) -> list[DiscoveredGroup]:
        caps = await self.get_capabilities()
        if not caps.can_discover_groups:
            raise UnsupportedOperationError("; ".join(caps.notes) or "WhatsApp group discovery is not supported")
        account = await self._connected()
        if account.state != "CONNECTED":
            raise UnsupportedOperationError(not_connected_message(TOOLKIT, account))
        tool = await self.client.get_tool(caps.actions["list_groups"])
        missing = [r for r in tool.required if r not in self._base_args(tool)]
        if missing:
            raise UnsupportedOperationError(f"Group discovery requires parameters Composio did not provide: {missing}")
        data = await self.client.execute(
            tool.slug, self._base_args(tool), toolkit=TOOLKIT, connected_account_id=account.account_id, mutating=False
        )
        return _parse_groups(data)

    def _public_url(self, image_path: Path) -> Optional[str]:
        base = self.settings.public_media_base_url
        if not base:
            return None
        rel = media_key(image_path, save=False)  # "<folder>/<file>", wherever the media folders are
        return f"{base.rstrip('/')}/{quote(rel)}"

    supports_video = True

    async def publish(self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None,
                      video_path: Optional[Path] = None) -> PublishOutcome:
        if not target_id:
            return PublishOutcome(status=PublishStatus.SKIPPED, error="No WhatsApp group selected")
        try:
            caps = await self.get_capabilities()
            if not caps.can_message_groups:
                account = await self._connected()
                if account.state != "CONNECTED":  # report "not connected", not "unsupported"
                    return PublishOutcome(
                        status=PublishStatus.FAILED, error=not_connected_message(TOOLKIT, account), error_kind=ErrorKind.AUTH
                    )
                caps = await self.get_capabilities(refresh=True)
        except Exception as exc:
            return self._failed(exc)
        if not caps.can_message_groups:
            return PublishOutcome(
                status=PublishStatus.UNSUPPORTED,
                error="; ".join(caps.notes) or "WhatsApp group messaging is not supported by the connected integration",
                error_kind=ErrorKind.UNSUPPORTED,
            )
        warnings: list[str] = []
        media_path, media_type = image_path, "image"
        if video_path is not None and caps.can_publish_image:
            media_path, media_type = video_path, "video"  # same send-media action, media_type video
        elif video_path is not None:
            warnings.append("Video not sent: the WhatsApp integration cannot attach media for group messages")
        use_media = media_path is not None and caps.can_publish_image
        if image_path is not None and not use_media:
            warnings.append("Image not sent: the WhatsApp integration cannot attach media for group messages")
        try:
            account = await self._connected()
            if account.state != "CONNECTED":
                return PublishOutcome(
                    status=PublishStatus.FAILED, error=not_connected_message(TOOLKIT, account), error_kind=ErrorKind.AUTH
                )
            tool = await self.client.get_tool(caps.actions["send_media" if use_media else "send_text"])
        except Exception as exc:
            return self._failed(exc)

        props = tool.properties
        args = self._base_args(tool)
        args[_first(props, RECIPIENT_FIELDS) or "to_number"] = target_id
        type_field = _supports_group_recipient(tool)
        if type_field:
            args[type_field] = "group"
        if use_media:
            file_field = next((n for n, s in props.items() if build_file_value(s, "probe.png") is not None), None)
            if file_field:
                args[file_field] = build_file_value(props[file_field], str(media_path.resolve()))
            else:
                args["link"] = self._public_url(media_path)
            if "media_type" in props:
                args["media_type"] = media_type
            if "caption" in props:
                args["caption"] = text[:1024]
        else:
            args[_first(props, TEXT_FIELDS) or "text"] = text

        try:
            data = await self.client.execute(
                tool.slug, args, toolkit=TOOLKIT, connected_account_id=account.account_id, mutating=True
            )
        except Exception as exc:
            return self._failed(exc)
        message_id = extract_first(data.get("messages", data), MESSAGE_ID_KEYS)
        if not message_id:
            warnings.append("WhatsApp confirmed success but returned no message id")
        return PublishOutcome(status=PublishStatus.PUBLISHED, external_post_id=message_id, warnings=warnings)


def _first_phone_number_id(data: Any) -> Optional[str]:
    """First phone-number object's id ({"id", "display_phone_number"|"verified_name"}) in a response."""
    if isinstance(data, dict):
        if isinstance(data.get("id"), str) and ("display_phone_number" in data or "verified_name" in data):
            return data["id"]
        values = data.values()
    elif isinstance(data, list):
        values = data
    else:
        return None
    for value in values:
        found = _first_phone_number_id(value)
        if found:
            return found
    return None


def _parse_groups(data: Any) -> list[DiscoveredGroup]:
    """Extract (id, name) pairs exactly as returned by the integration. Never synthesises ids."""
    groups: dict[str, DiscoveredGroup] = {}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            gid = node.get("group_id") or node.get("id")
            name = node.get("subject") or node.get("name") or node.get("group_name")
            if isinstance(gid, str) and gid and isinstance(name, str):
                groups.setdefault(gid, DiscoveredGroup(group_id=gid, name=name))
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return list(groups.values())
