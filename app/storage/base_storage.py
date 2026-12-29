"""Storage abstraction. JSON today; a PostgreSQL implementation can satisfy the same contract."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Optional, TypeVar

T = TypeVar("T")

Record = dict[str, Any]
Items = dict[str, Record]


class Collection(str, Enum):
    TOPICS = "topics"
    HISTORY = "posting_history"
    SCHEDULES = "schedules"
    WHATSAPP_GROUPS = "whatsapp_groups"
    DESTINATIONS = "destinations"  # Facebook Pages and Slack channels found from the connected accounts
    CONNECTOR_STATUS = "connector_status"
    USERS = "users"
    BRANDS = "brands"  # one brand profile per user, keyed by user id


class StorageError(RuntimeError):
    pass


class BaseStorage(ABC):
    """Key/value collections of JSON-serialisable records with atomic read-modify-write."""

    @abstractmethod
    async def get(self, collection: Collection, key: str) -> Optional[Record]: ...

    @abstractmethod
    async def list(self, collection: Collection) -> list[Record]: ...

    @abstractmethod
    async def upsert(self, collection: Collection, key: str, value: Record) -> None: ...

    @abstractmethod
    async def delete(self, collection: Collection, key: str) -> bool: ...

    @abstractmethod
    async def mutate(self, collection: Collection, fn: Callable[[Items], T]) -> T:
        """Run ``fn`` on the whole collection under an exclusive lock and persist the result.

        ``fn`` mutates the dict in place and may return a value. This is the transaction
        primitive used for angle reservation and status transitions.
        """

    @abstractmethod
    async def initialize(self) -> None:
        """Create empty collections if missing."""

    # -- targeted reads and writes ------------------------------------------------------------
    # These read only the records an action needs. The defaults below work on the whole collection
    # (right for the JSON files, which are read whole anyway); PostgresStorage answers them with
    # indexed queries, so a save or a lookup costs the same with ten posts or a hundred thousand.
    #
    # ``where`` maps a field to: a value (equal), a list (any of), None (empty), or (op, value) with op
    # one of < <= > >= != . The key "owner" means the owning user, a record without one being the owner
    # account's (app.auth.context.owner_of). ``visible_only`` keeps the current user's records only.

    async def find(
        self,
        collection: Collection,
        *,
        where: Optional[dict[str, Any]] = None,
        visible_only: bool = False,
        order_by: Optional[str] = None,
        descending: bool = False,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[Record]:
        records = [r for r in await self.list(collection) if _matches(r, where, visible_only)]
        if order_by:
            records.sort(key=lambda r: _sortable(r.get(order_by)), reverse=descending)
        return records[offset: None if limit is None else offset + limit]

    async def count(self, collection: Collection, *, where: Optional[dict[str, Any]] = None,
                    visible_only: bool = False) -> int:
        return len(await self.find(collection, where=where, visible_only=visible_only))

    async def mutate_one(
        self,
        collection: Collection,
        key: str,
        fn: Callable[[Optional[Record], list[Record]], tuple[T, Optional[Record]]],
        *,
        related: Optional[dict[str, Any]] = None,
    ) -> T:
        """Atomically read one record (None if absent) and, with ``related`` (``find`` arguments), the
        records it is checked against, then store what ``fn`` returns.

        ``fn(record, related_records)`` returns ``(result, record_to_store)``; None stores nothing. It runs
        under the same lock as ``mutate``, so the check and the write cannot be split by another writer.
        """

        def op(items: Items) -> T:
            others: list[Record] = []
            if related:
                others = [r for r in items.values() if _matches(r, related.get("where"), related.get("visible_only", False))]
                if related.get("order_by"):
                    others.sort(key=lambda r: _sortable(r.get(related["order_by"])), reverse=related.get("descending", False))
                if related.get("limit") is not None:
                    others = others[: related["limit"]]
            result, record = fn(items.get(key), others)
            if record is not None:
                items[key] = record
            return result

        return await self.mutate(collection, op)

    async def find_destination(self, idempotency_key: str) -> Optional[Record]:
        """The publish result (DestinationResult as a dict) that used this idempotency key, if any."""
        for raw in await self.list(Collection.HISTORY):
            for dest in raw.get("destination_results", []):
                if dest.get("idempotency_key") == idempotency_key:
                    return dest
        return None


_OPS = {
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
    "!=": lambda a, b: a != b,
}


def _sortable(value: Any) -> Any:
    """Dates stored as ISO text compare as dates; empty values sort first."""
    if isinstance(value, str):
        try:
            return (1, datetime.fromisoformat(value))
        except ValueError:
            return (1, value)
    return (0, "") if value is None else (1, value)


def _matches(raw: Record, where: Optional[dict[str, Any]], visible_only: bool) -> bool:
    from app.auth.context import owner_of, visible

    if visible_only and not visible(raw):
        return False
    for field, cond in (where or {}).items():
        value = owner_of(raw) if field == "owner" else raw.get(field)
        if isinstance(cond, tuple):
            op, expected = cond
            if expected is None:  # ("!=", None): has a value
                if (value is None) == (op == "!="):
                    return False
                continue
            if value is None:
                return False
            if isinstance(expected, datetime):
                value = datetime.fromisoformat(value) if isinstance(value, str) else value
            if not _OPS[op](value, expected):
                return False
        elif isinstance(cond, list):
            if value not in cond:
                return False
        elif value != cond:
            return False
    return True
