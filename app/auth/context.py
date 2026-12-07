"""Who the current work is for.

The logged-in user is put in a context variable by the auth dependency (each request) and by the
scheduler (each scheduled run). asyncio tasks and ``asyncio.to_thread`` copy the context, so
background work started from a request keeps acting for the same user.

* Composio calls REQUIRE a user (``current_user()`` raises otherwise): nothing is ever posted with
  a guessed account.
* Storage managers filter by ``current_user_or_none()``: no user means a system task (startup
  recovery, scheduler reconcile) that sees every record.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Generic, Iterator, Optional, TypeVar

T = TypeVar("T")

# Records saved before accounts existed have no owner: they belong to this user, which is the
# account the X-API-Key logs in as (its Composio user id is COMPOSIO_USER_ID, so existing
# connections keep working).
OWNER_USER_ID = "owner"


@dataclass(frozen=True)
class UserContext:
    """Who the work is for: a user, and (when one is selected) one of their brands.

    Each brand has its own Composio user id, so its connected accounts are separate. The user's
    first ("default") brand keeps the user's own Composio id, so connections made before brands
    existed keep working, and records saved without a brand belong to it.
    """

    user_id: str
    composio_user_id: str
    email: Optional[str] = None
    brand_id: Optional[str] = None  # None: no brand selected (API key scripts, users without brands)
    default_brand: bool = True

    @property
    def is_owner(self) -> bool:
        return self.user_id == OWNER_USER_ID

    @property
    def uses_env_pins(self) -> bool:
        """The .env account pins belong to the owner's original (default) brand only."""
        return self.is_owner and self.default_brand

    @property
    def scope_id(self) -> str:
        """The key for data kept per brand (the user id for the default brand)."""
        return self.brand_id if self.brand_id and not self.default_brand else self.user_id


class NoUserContextError(RuntimeError):
    """Code that acts for a user ran without one (a bug: it would otherwise guess an account)."""


_current: ContextVar[Optional[UserContext]] = ContextVar("current_user", default=None)


def current_user_or_none() -> Optional[UserContext]:
    return _current.get()


def current_user() -> UserContext:
    user = _current.get()
    if user is None:
        raise NoUserContextError("No logged-in user for this operation")
    return user


def set_current_user(user: Optional[UserContext]) -> None:
    """Set the user for the rest of this task (used by the request auth dependency)."""
    _current.set(user)


@contextmanager
def as_user(user: UserContext) -> Iterator[UserContext]:
    token = _current.set(user)
    try:
        yield user
    finally:
        _current.reset(token)


def owner_of(raw: dict[str, Any]) -> str:
    """Owner of a stored record (records from before accounts existed belong to the owner)."""
    return raw.get("user_id") or OWNER_USER_ID


def visible(raw: dict[str, Any]) -> bool:
    """True when the current user (and brand) may see this record (always true for system tasks).

    A record without a brand belongs to the user's default brand.
    """
    user = _current.get()
    if user is None:
        return True
    if owner_of(raw) != user.user_id:
        return False
    if user.brand_id is None:
        return True
    brand = raw.get("brand_id")
    return brand == user.brand_id or (brand is None and user.default_brand)


def stamp(record: Any) -> None:
    """Give a new record (pydantic model with user_id/brand_id) its owner and brand."""
    user = _current.get()
    if user is None:
        return
    if getattr(record, "user_id", None) is None:
        record.user_id = user.user_id
    if hasattr(record, "brand_id") and record.brand_id is None and user.brand_id and not user.default_brand:
        record.brand_id = user.brand_id


class PerUser(Generic[T]):
    """A value kept separately for each connected-account owner (e.g. the LinkedIn author a
    connector discovered). Keyed by Composio user id: one per user, or per brand when the user has
    several brands, because each brand connects its own accounts."""

    def __init__(self, default: Callable[[UserContext], Optional[T]] = lambda _user: None):
        self._values: dict[str, Optional[T]] = {}
        self._default = default

    def get(self) -> Optional[T]:
        user = current_user()
        if user.composio_user_id in self._values:
            return self._values[user.composio_user_id]
        return self._default(user)

    def set(self, value: Optional[T]) -> None:
        self._values[current_user().composio_user_id] = value

    def reset(self) -> None:
        """Forget the current account's value (back to the default)."""
        user = _current.get()
        if user is not None:
            self._values.pop(user.composio_user_id, None)

    def clear(self) -> None:
        self._values.clear()
