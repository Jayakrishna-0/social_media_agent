"""Connector contract shared by Composio-backed and mock connectors."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

from app.schemas.connector_schema import (
    ConnectorCapabilities,
    ConnectorStatus,
    DiscoveredDestination,
    DiscoveredGroup,
    PublishOutcome,
)
from app.schemas.input_schema import Platform


class UnsupportedOperationError(RuntimeError):
    """The connected integration does not support the requested operation."""


class BaseConnector(ABC):
    platform: Platform
    mode: str

    @abstractmethod
    async def get_capabilities(self, refresh: bool = False) -> ConnectorCapabilities:
        """Capabilities derived from the live integration, never assumed."""

    @abstractmethod
    async def check_status(self) -> ConnectorStatus: ...

    @abstractmethod
    async def publish(
        self,
        text: str,
        image_path: Optional[Path] = None,
        target_id: Optional[str] = None,
    ) -> PublishOutcome:
        """Publish one post/message to one destination.

        Must return ``PublishStatus.PUBLISHED`` only when the platform confirmed success.
        """

    def invalidate(self) -> None:
        """Drop cached capabilities/identity after reconfiguration."""

    # Composio-backed connectors keep ``self.settings``, ``self.client`` (ComposioClient) and
    # ``self._account`` (AccountResolver); mocks override both methods below.
    async def connect(self, callback_url: Optional[str] = None) -> Optional[str]:
        """Start connecting the account; returns the authorization link to open (None if already done)."""
        self._unpin_account()
        configured = getattr(self.settings, f"{self.platform.value}_auth_config_id", None)
        return await self.client.create_connect_link(self.platform.value, configured, callback_url)

    async def disconnect(self) -> int:
        """Remove the connected account(s); returns how many were removed."""
        removed = await self.client.disconnect(self.platform.value)
        self._unpin_account()
        return removed

    def _unpin_account(self) -> None:
        # A pinned <APP>_CONNECTED_ACCOUNT_ID (owner only) would hide a newly connected account,
        # so stop using it; then forget what was discovered about this user's old account.
        account = getattr(self, "_account", None)
        if account is not None:
            account.unpin()
            account.reset()
        self.invalidate()


class GroupCapableConnector(BaseConnector):
    @abstractmethod
    async def list_groups(self) -> list[DiscoveredGroup]:
        """Return the real groups available to the connected account, or raise UnsupportedOperationError."""


class ChannelConnector(BaseConnector):
    """A platform that posts into places the user picks from a list (Facebook Pages, Slack channels).

    ``publish`` receives the picked place's id as ``target_id``.
    """

    @abstractmethod
    async def list_destinations(self) -> list[DiscoveredDestination]:
        """The places the connected account can post to, exactly as the platform returned them.

        Raises UnsupportedOperationError when the account is not connected or the list cannot be read.
        """
