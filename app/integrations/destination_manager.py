"""Facebook Pages and Slack channels: discovery and selection, the way WhatsApp groups work.

* Only places the connected account returned can be picked, so ids are never invented.
* Each user, and each brand (which connects its own accounts), keeps its own list.
* Only places that are both selected and enabled receive posts.
* A place the last refresh no longer returned is kept but marked unavailable (it receives nothing).

Records are stored under "<platform>|<scope>|<destination id>" in Collection.DESTINATIONS.
"""
from __future__ import annotations

from typing import Iterable, Optional

from app.auth.context import OWNER_USER_ID, current_user_or_none, visible
from app.integrations.base_connector import BaseConnector, ChannelConnector, UnsupportedOperationError
from app.schemas.connector_schema import Destination, DestinationDiscoveryResponse
from app.schemas.input_schema import CHANNEL_PLATFORMS, Platform, channels_for
from app.schemas.post_schema import utcnow
from app.storage.base_storage import BaseStorage, Collection, Items
from app.storage.json_storage import to_record
from app.utils.logger import get_logger

log = get_logger(__name__)

# What each platform calls the places it posts to (for messages)
NOUNS = {Platform.FACEBOOK: ("Page", "Pages"), Platform.SLACK: ("channel", "channels")}


class UnknownDestinationError(KeyError):
    pass


def noun(platform: Platform, count: int = 1) -> str:
    one, many = NOUNS.get(platform, ("place", "places"))
    return one if count == 1 else many


def _scope() -> str:
    user = current_user_or_none()
    return user.scope_id if user else OWNER_USER_ID


def _key(platform: Platform, scope: str, destination_id: str) -> str:
    return f"{platform.value}|{scope}|{destination_id}"


def _owner_fields() -> dict:
    user = current_user_or_none()
    if user is None:
        return {"user_id": OWNER_USER_ID, "brand_id": None}
    return {"user_id": user.user_id, "brand_id": None if user.default_brand else user.brand_id}


def _mine(items: Items, platform: Platform) -> dict[str, dict]:
    """The current user's (and brand's) records for one platform, by destination id."""
    return {raw["destination_id"]: raw for raw in items.values()
            if raw.get("platform") == platform.value and visible(raw) and "destination_id" in raw}


class DestinationManager:
    def __init__(self, storage: BaseStorage, connectors: dict[Platform, BaseConnector]):
        self.storage = storage
        self.connectors = connectors

    def connector(self, platform: Platform) -> Optional[ChannelConnector]:
        connector = self.connectors.get(platform)
        return connector if isinstance(connector, ChannelConnector) else None

    @staticmethod
    def check_platform(platform: Platform) -> None:
        if platform not in CHANNEL_PLATFORMS:
            raise UnknownDestinationError(f"{platform.value} has no channels or Pages to pick")

    async def discover(self, platform: Platform) -> DestinationDiscoveryResponse:
        """Ask the connected account for its Pages/channels now and merge them into the saved list."""
        self.check_platform(platform)
        connector = self.connector(platform)
        if connector is None:
            return DestinationDiscoveryResponse(platform=platform, supported=False, destinations=await self.list_known(platform),
                                                message=f"{platform.value} is not set up on this server")
        try:
            found = await connector.list_destinations()
        except UnsupportedOperationError as exc:
            return DestinationDiscoveryResponse(platform=platform, supported=False,
                                                destinations=await self.list_known(platform), message=str(exc))
        now = utcnow()
        seen = {d.destination_id for d in found}
        scope, owner = _scope(), _owner_fields()

        def op(items: Items) -> None:
            mine = _mine(items, platform)
            for d in found:
                existing = mine.get(d.destination_id)
                record = (Destination.model_validate(existing) if existing
                          else Destination(platform=platform, destination_id=d.destination_id, name=d.name))
                record.user_id, record.brand_id = owner["user_id"], owner["brand_id"]
                record.name, record.kind = d.name, d.kind
                record.can_post, record.problem = d.can_post, d.problem
                record.last_seen_at, record.available = now, True
                items[_key(platform, scope, d.destination_id)] = to_record(record)
            for destination_id, raw in mine.items():
                if destination_id not in seen and raw.get("available", True):
                    raw["available"] = False

        await self.storage.mutate(Collection.DESTINATIONS, op)
        message = None if found else f"The connected account returned no {noun(platform, 2)}"
        log.info("Found %d %s %s for %s", len(found), platform.value, noun(platform, len(found)), scope)
        return DestinationDiscoveryResponse(platform=platform, supported=True,
                                            destinations=await self.list_known(platform), message=message)

    async def list_known(self, platform: Platform) -> list[Destination]:
        records = await self.storage.find(Collection.DESTINATIONS, where={"platform": platform.value}, visible_only=True)
        found = [Destination.model_validate(r) for r in records]
        return sorted(found, key=lambda d: d.name.lower())

    async def list_selected(self, platform: Platform) -> list[Destination]:
        return [d for d in await self.list_known(platform) if d.selected]

    async def default_ids(self, platform: Platform) -> list[str]:
        """Where a post goes when none were picked: every selected, enabled, still-available place."""
        return [d.destination_id for d in await self.list_selected(platform) if d.enabled and d.available]

    async def select(self, platform: Platform, destination_ids: Iterable[str], replace: bool = False) -> list[Destination]:
        self.check_platform(platform)
        wanted = list(dict.fromkeys(destination_ids))

        def op(items: Items) -> None:
            mine = _mine(items, platform)
            unknown = [d for d in wanted if d not in mine]
            if unknown:
                raise UnknownDestinationError(
                    f"Unknown {platform.value} {noun(platform, len(unknown))} {unknown}; refresh the list and pick from it")
            if replace:
                for raw in mine.values():
                    raw["selected"] = False
            for destination_id in wanted:
                mine[destination_id]["selected"] = True

        await self.storage.mutate(Collection.DESTINATIONS, op)
        return await self.list_selected(platform)

    async def update(self, platform: Platform, destination_id: str, enabled: Optional[bool],
                     selected: Optional[bool]) -> Destination:
        self.check_platform(platform)

        def op(items: Items) -> Destination:
            raw = _mine(items, platform).get(destination_id)
            if raw is None:
                raise UnknownDestinationError(destination_id)
            record = Destination.model_validate(raw)
            if enabled is not None:
                record.enabled = enabled
            if selected is not None:
                record.selected = selected
            raw.clear()
            raw.update(to_record(record))
            return record

        return await self.storage.mutate(Collection.DESTINATIONS, op)

    async def clear(self, platform: Platform) -> int:
        """Forget the current user's (and brand's) saved list for one platform (used on disconnect)."""

        def op(items: Items) -> int:
            keys = [k for k, raw in items.items() if raw.get("platform") == platform.value and visible(raw)]
            for k in keys:
                del items[k]
            return len(keys)

        return await self.storage.mutate(Collection.DESTINATIONS, op)

    async def resolve_targets(self, platform: Platform, requested: Iterable[str]) -> tuple[list[Destination], dict[str, str]]:
        """Split requested ids into places that may receive the post and rejected ids with the reason."""
        known = {d.destination_id: d for d in await self.list_known(platform)}
        targets: list[Destination] = []
        rejected: dict[str, str] = {}
        word = noun(platform)
        for destination_id in dict.fromkeys(requested):
            d = known.get(destination_id)
            if d is None:
                rejected[destination_id] = f"This {word} was never found for the connected account"
            elif not d.available:
                rejected[destination_id] = f"{d.name} is no longer available (deleted, archived or access removed)"
            elif not d.selected:
                rejected[destination_id] = f"{d.name} is not selected in Connections"
            elif not d.enabled:
                rejected[destination_id] = f"{d.name} is turned off in Connections"
            else:
                targets.append(d)
        return targets, rejected

    async def validate_keys(self, keys: list[str]) -> dict[str, str]:
        """Check "<platform>:<id>" picks (e.g. for a schedule); returns {key: reason} for the ones that cannot be used."""
        problems: dict[str, str] = {}
        for platform in CHANNEL_PLATFORMS:
            ids = channels_for(platform, keys)
            if not ids:
                continue
            _, rejected = await self.resolve_targets(platform, ids)
            problems.update({f"{platform.value}:{i}": reason for i, reason in rejected.items()})
        return problems
