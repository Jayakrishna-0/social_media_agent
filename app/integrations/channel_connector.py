"""Shared plumbing for Composio connectors that post into picked places (Facebook Pages, Slack channels)."""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from app.auth.context import PerUser, current_user
from app.config import Settings
from app.integrations.base_connector import ChannelConnector, UnsupportedOperationError
from app.integrations.composio_client import (
    AccountLookup,
    AccountResolver,
    ComposioClient,
    ComposioNotConfiguredError,
    ToolNotAvailableError,
    ToolSpec,
    not_connected_message,
)
from app.integrations.linkedin_connector import outcome_from_error
from app.schemas.connector_schema import ConnectorCapabilities, ConnectorState, ConnectorStatus, PublishOutcome
from app.schemas.post_schema import ErrorKind, PublishStatus

MAX_PAGES = 10  # list pages read per refresh (100+ items each): enough for any normal account


class ComposioChannelConnector(ChannelConnector):
    toolkit: str
    mode = "composio"
    supports_video = False  # images and text only for now

    def __init__(self, settings: Settings, client: ComposioClient):
        self.settings = settings
        self.client = client
        pinned = getattr(settings, f"{self.platform.value}_connected_account_id", None)
        self._account = AccountResolver(client, self.toolkit, pinned)
        self._caps: PerUser[ConnectorCapabilities] = PerUser()
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def _lock(self) -> asyncio.Lock:
        return self._locks.setdefault(current_user().composio_user_id, asyncio.Lock())

    def invalidate(self) -> None:
        self._caps.reset()
        self._account.reset()
        self.client.reset()

    async def _tool(self, slug: str) -> Optional[ToolSpec]:
        try:
            return await self.client.get_tool(slug)
        except ToolNotAvailableError:
            return None

    async def _build_capabilities(self, caps: ConnectorCapabilities) -> None:
        """Fill in what the live tool schemas allow (subclasses)."""
        raise NotImplementedError

    async def get_capabilities(self, refresh: bool = False) -> ConnectorCapabilities:
        async with self._lock:
            cached = self._caps.get()
            if cached and not refresh:
                return cached
            caps = ConnectorCapabilities(platform=self.platform)
            try:
                await self._build_capabilities(caps)
            except ComposioNotConfiguredError as exc:
                caps.notes.append(str(exc))
                return caps  # not cached: the configuration may change
            caps.verified = True
            self._caps.set(caps)
            return caps

    async def check_status(self) -> ConnectorStatus:
        lookup = await self._account.get(refresh=True)
        state = ConnectorState(lookup.state)
        caps = await self.get_capabilities() if state == ConnectorState.CONNECTED else None
        return ConnectorStatus(platform=self.platform, mode=self.mode, state=state,
                               connected_account_id=lookup.account_id, capabilities=caps, error=lookup.error)

    async def _connected_account(self) -> AccountLookup:
        account = await self._account.get()
        if account.state != "CONNECTED":
            raise UnsupportedOperationError(not_connected_message(self.toolkit, account))
        return account

    async def _read(self, slug: str, args: dict[str, Any], account: AccountLookup) -> dict[str, Any]:
        return await self.client.execute(slug, args, toolkit=self.toolkit, connected_account_id=account.account_id,
                                         mutating=False)

    def _hint(self, message: str) -> Optional[str]:
        """A plain-words explanation for a platform error, when one is known (subclasses)."""
        return None

    def _failed(self, exc: BaseException) -> PublishOutcome:
        outcome = outcome_from_error(exc)
        hint = self._hint(str(exc))
        if hint:
            outcome.error = f"{hint} ({outcome.error})"
        if outcome.error_kind == ErrorKind.AUTH:  # the account may have been reconnected: look it up again next time
            self._account.reset()
            self._caps.reset()
        return outcome

    def _not_connected(self, account: AccountLookup) -> PublishOutcome:
        return PublishOutcome(status=PublishStatus.FAILED, error=not_connected_message(self.toolkit, account),
                              error_kind=ErrorKind.AUTH)


def dicts_with(data: Any, *keys: str) -> list[dict]:
    """Every dict (depth first) that has a non-empty string under each of ``keys``."""
    out: list[dict] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if all(isinstance(node.get(k), str) and node.get(k) for k in keys):
                out.append(node)
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return out
