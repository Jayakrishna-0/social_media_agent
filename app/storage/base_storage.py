"""Storage abstraction. JSON today; a PostgreSQL implementation can satisfy the same contract."""
from __future__ import annotations

from abc import ABC, abstractmethod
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
