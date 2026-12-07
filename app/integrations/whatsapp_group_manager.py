"""WhatsApp group discovery and selection (data/whatsapp_groups.json), kept separately per user.

Only groups that were returned by the connected integration can be selected, so group ids
are never invented. Only groups that are both selected and enabled can receive posts.

Two users (or two brands of one user) can be members of the same group, so records are stored under
"<scope>:<group_id>", the scope being the user (default brand) or the brand; the owner's default
brand keeps the plain group id used before accounts existed.
"""
from __future__ import annotations

from typing import Iterable, Optional

from app.auth.context import OWNER_USER_ID, current_user_or_none, visible
from app.integrations.base_connector import GroupCapableConnector, UnsupportedOperationError
from app.schemas.connector_schema import GroupDiscoveryResponse, WhatsAppGroup
from app.schemas.post_schema import utcnow
from app.storage.base_storage import BaseStorage, Collection, Items
from app.storage.json_storage import to_record
from app.utils.logger import get_logger

log = get_logger(__name__)


class UnknownGroupError(KeyError):
    pass


def _scope() -> str:
    user = current_user_or_none()
    return user.scope_id if user else OWNER_USER_ID


def _key(scope: str, group_id: str) -> str:
    return group_id if scope == OWNER_USER_ID else f"{scope}:{group_id}"


def _mine(items: Items, _scope_unused: str = "") -> dict[str, dict]:
    """The current user's (and brand's) records, by group id."""
    return {raw["group_id"]: raw for raw in items.values() if visible(raw) and "group_id" in raw}


def _owner_fields() -> dict:
    user = current_user_or_none()
    if user is None:
        return {"user_id": OWNER_USER_ID, "brand_id": None}
    return {"user_id": user.user_id, "brand_id": None if user.default_brand else user.brand_id}


class WhatsAppGroupManager:
    def __init__(self, storage: BaseStorage, connector: GroupCapableConnector):
        self.storage = storage
        self.connector = connector

    async def discover(self) -> GroupDiscoveryResponse:
        """Fetch the current user's real groups from the integration and merge them into storage."""
        try:
            discovered = await self.connector.list_groups()
        except UnsupportedOperationError as exc:
            return GroupDiscoveryResponse(supported=False, groups=await self.list_known(), message=str(exc))
        now = utcnow()
        seen = {g.group_id for g in discovered}
        scope = _scope()
        owner = _owner_fields()

        def op(items: Items) -> None:
            mine = _mine(items)
            for group in discovered:
                existing = mine.get(group.group_id)
                record = (WhatsAppGroup.model_validate(existing) if existing
                          else WhatsAppGroup(group_id=group.group_id, name=group.name))
                record.user_id, record.brand_id = owner["user_id"], owner["brand_id"]
                record.name = group.name
                record.last_seen_at = now
                record.available = True
                items[_key(scope, group.group_id)] = to_record(record)
            for gid, raw in mine.items():
                if gid not in seen and raw.get("available", True):
                    raw["available"] = False

        await self.storage.mutate(Collection.WHATSAPP_GROUPS, op)
        message = None if discovered else "The connected account returned no groups"
        return GroupDiscoveryResponse(supported=True, groups=await self.list_known(), message=message)

    async def list_known(self) -> list[WhatsAppGroup]:
        groups = [WhatsAppGroup.model_validate(r) for r in await self.storage.list(Collection.WHATSAPP_GROUPS)
                  if visible(r)]
        return sorted(groups, key=lambda g: g.name.lower())

    async def list_selected(self) -> list[WhatsAppGroup]:
        return [g for g in await self.list_known() if g.selected]

    async def select(self, group_ids: Iterable[str], replace: bool = False) -> list[WhatsAppGroup]:
        wanted = list(dict.fromkeys(group_ids))

        def op(items: Items) -> None:
            mine = _mine(items)
            unknown = [g for g in wanted if g not in mine]
            if unknown:
                raise UnknownGroupError(f"Unknown group id(s) {unknown}; run discovery and choose from returned groups")
            if replace:
                for raw in mine.values():
                    raw["selected"] = False
            for gid in wanted:
                mine[gid]["selected"] = True

        await self.storage.mutate(Collection.WHATSAPP_GROUPS, op)
        return await self.list_selected()

    async def update(self, group_id: str, enabled: Optional[bool], selected: Optional[bool]) -> WhatsAppGroup:
        def op(items: Items) -> WhatsAppGroup:
            raw = _mine(items).get(group_id)
            if raw is None:
                raise UnknownGroupError(group_id)
            group = WhatsAppGroup.model_validate(raw)
            if enabled is not None:
                group.enabled = enabled
            if selected is not None:
                group.selected = selected
            raw.clear()
            raw.update(to_record(group))
            return group

        return await self.storage.mutate(Collection.WHATSAPP_GROUPS, op)

    async def remove(self, group_id: str) -> WhatsAppGroup:
        """Remove a group from the selection (the discovered record is kept)."""
        return await self.update(group_id, enabled=None, selected=False)

    async def clear(self) -> int:
        """Forget every saved group of the current user and brand (used when WhatsApp is disconnected)."""

        def op(items: Items) -> int:
            keys = [k for k, raw in items.items() if visible(raw)]
            for k in keys:
                del items[k]
            return len(keys)

        return await self.storage.mutate(Collection.WHATSAPP_GROUPS, op)

    async def resolve_targets(self, requested: Iterable[str]) -> tuple[list[WhatsAppGroup], dict[str, str]]:
        """Split requested ids into publishable groups and rejected ids with reasons."""
        known = {g.group_id: g for g in await self.list_known()}
        targets: list[WhatsAppGroup] = []
        rejected: dict[str, str] = {}
        for gid in dict.fromkeys(requested):
            group = known.get(gid)
            if group is None:
                rejected[gid] = "Group was never discovered for the connected account"
            elif not group.selected:
                rejected[gid] = "Group is not selected"
            elif not group.enabled:
                rejected[gid] = "Group is disabled"
            else:
                targets.append(group)
        return targets, rejected
