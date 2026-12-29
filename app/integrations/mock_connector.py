"""In-memory connectors for tests and local dry runs. They never contact a real platform."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app.auth.context import current_user, current_user_or_none
from app.integrations.base_connector import ChannelConnector, GroupCapableConnector, UnsupportedOperationError
from app.schemas.connector_schema import (
    ConnectorCapabilities,
    ConnectorState,
    ConnectorStatus,
    DiscoveredDestination,
    DiscoveredGroup,
    PublishOutcome,
)
from app.schemas.input_schema import Platform
from app.schemas.post_schema import ErrorKind, PublishStatus


@dataclass
class PublishedItem:
    platform: Platform
    target_id: Optional[str]
    text: str
    image_path: Optional[str]
    external_id: str
    video_path: Optional[str] = None
    reply_to: Optional[str] = None
    user_id: Optional[str] = None  # who published it (tests check posts go out as the right user)


@dataclass
class MockBehaviour:
    """Configure failures per target ('default' for LinkedIn). Values: an ErrorKind."""

    failures: dict[str, ErrorKind] = field(default_factory=dict)
    transient_failures_before_success: dict[str, int] = field(default_factory=dict)
    authenticated: bool = True
    connected: bool = True  # False after "Disconnect" in the UI


class _MockBase(GroupCapableConnector):
    mode = "mock"
    supports_video = True  # real connectors get video upload later; the mocks record it for dry runs

    def __init__(self, behaviour: Optional[MockBehaviour] = None):
        self.behaviour = behaviour or MockBehaviour()
        self.published: list[PublishedItem] = []
        self.attempts: dict[str, int] = {}
        self.disconnected_users: set[str] = set()  # "Disconnect" in the UI is per user

    def _capabilities(self) -> ConnectorCapabilities:  # pragma: no cover - overridden
        raise NotImplementedError

    async def get_capabilities(self, refresh: bool = False) -> ConnectorCapabilities:
        return self._capabilities()

    def _is_connected(self) -> bool:
        """Connected unless switched off globally (behaviour) or disconnected by this user."""
        user = current_user_or_none()
        return self.behaviour.connected and (user is None or user.composio_user_id not in self.disconnected_users)

    async def connect(self, callback_url: Optional[str] = None) -> Optional[str]:
        self.disconnected_users.discard(current_user().composio_user_id)
        self.behaviour.connected = True
        self.behaviour.authenticated = True
        return None  # nothing to approve in test mode

    async def disconnect(self) -> int:
        was_connected = self._is_connected()
        self.disconnected_users.add(current_user().composio_user_id)
        return int(was_connected)

    async def check_status(self) -> ConnectorStatus:
        if not self._is_connected():
            return ConnectorStatus(platform=self.platform, mode=self.mode, state=ConnectorState.NOT_CONNECTED,
                                   error="Mock account disconnected")
        state = ConnectorState.CONNECTED if self.behaviour.authenticated else ConnectorState.AUTH_FAILED
        return ConnectorStatus(
            platform=self.platform,
            mode=self.mode,
            state=state,
            connected_account_id="mock-account",
            capabilities=self._capabilities(),
            error=None if self.behaviour.authenticated else "Mock authentication failure",
        )

    async def publish(
        self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None, video_path: Optional[Path] = None,
        reply_to: Optional[str] = None,
    ) -> PublishOutcome:
        key = target_id or "default"
        self.attempts[key] = self.attempts.get(key, 0) + 1
        if not self._is_connected():
            return PublishOutcome(status=PublishStatus.FAILED, error="Mock account disconnected", error_kind=ErrorKind.AUTH)
        if not self.behaviour.authenticated:
            return PublishOutcome(status=PublishStatus.FAILED, error="Mock authentication failure", error_kind=ErrorKind.AUTH)
        remaining = self.behaviour.transient_failures_before_success.get(key, 0)
        if remaining > 0:
            self.behaviour.transient_failures_before_success[key] = remaining - 1
            return PublishOutcome(status=PublishStatus.FAILED, error="Mock transient error (503)", error_kind=ErrorKind.TRANSIENT)
        failure = self.behaviour.failures.get(key)
        if failure == ErrorKind.UNSUPPORTED:
            return PublishOutcome(status=PublishStatus.UNSUPPORTED, error="Mock unsupported", error_kind=failure)
        if failure is not None:
            return PublishOutcome(status=PublishStatus.FAILED, error=f"Mock {failure.value.lower()} failure", error_kind=failure)
        external_id = f"mock-{self.platform.value}-{uuid.uuid4().hex[:10]}"
        self.published.append(
            PublishedItem(
                self.platform, target_id, text, str(image_path) if image_path else None, external_id,
                str(video_path) if video_path else None, reply_to, current_user().user_id,
            )
        )
        return PublishOutcome(status=PublishStatus.PUBLISHED, external_post_id=external_id)

    async def list_groups(self) -> list[DiscoveredGroup]:
        raise UnsupportedOperationError(f"{self.platform.value} has no groups")


class MockLinkedInConnector(_MockBase):
    platform = Platform.LINKEDIN

    def _capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            platform=self.platform,
            verified=True,
            can_publish_text=True,
            can_publish_image=True,
            actions={"publish_text": "MOCK_LINKEDIN_POST", "publish_image": "MOCK_LINKEDIN_POST"},
            notes=["Mock connector: nothing is published to LinkedIn"],
        )


class MockInstagramConnector(_MockBase):
    platform = Platform.INSTAGRAM

    def _capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            platform=self.platform,
            verified=True,
            can_publish_image=True,
            actions={"create_media": "MOCK_INSTAGRAM_MEDIA", "publish_media": "MOCK_INSTAGRAM_PUBLISH"},
            notes=["Mock connector: nothing is published to Instagram", "Instagram posts always need an image"],
        )

    async def publish(
        self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None, video_path: Optional[Path] = None
    ) -> PublishOutcome:
        if image_path is None and video_path is None:
            return PublishOutcome(status=PublishStatus.FAILED, error="Instagram posts need an image or a video", error_kind=ErrorKind.PERMANENT)
        return await super().publish(text, image_path, target_id, video_path)


class MockTwitterConnector(_MockBase):
    platform = Platform.TWITTER

    def _capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            platform=self.platform,
            verified=True,
            can_publish_text=True,
            can_publish_image=True,
            actions={"publish_text": "MOCK_TWITTER_POST", "upload_media": "MOCK_TWITTER_UPLOAD"},
            notes=["Mock connector: nothing is published to X"],
        )


class MockWhatsAppConnector(_MockBase):
    platform = Platform.WHATSAPP

    def __init__(
        self,
        behaviour: Optional[MockBehaviour] = None,
        groups: Optional[list[DiscoveredGroup]] = None,
        supports_groups: bool = True,
    ):
        super().__init__(behaviour)
        self.groups = groups if groups is not None else [
            DiscoveredGroup(group_id="mock-group-1@g.us", name="Mock Group One"),
            DiscoveredGroup(group_id="mock-group-2@g.us", name="Mock Group Two"),
        ]
        self.supports_groups = supports_groups

    def _capabilities(self) -> ConnectorCapabilities:
        notes = ["Mock connector: nothing is sent to WhatsApp"]
        if not self.supports_groups:
            notes.append("Mock configured without group support")
        return ConnectorCapabilities(
            platform=self.platform,
            verified=True,
            can_publish_text=True,
            can_publish_image=self.supports_groups,
            can_discover_groups=self.supports_groups,
            can_message_groups=self.supports_groups,
            actions={"send_text": "MOCK_WHATSAPP_SEND"} if self.supports_groups else {},
            notes=notes,
        )

    async def list_groups(self) -> list[DiscoveredGroup]:
        if not self.supports_groups:
            raise UnsupportedOperationError("Group discovery is not supported by this integration")
        return list(self.groups)

    async def publish(
        self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None, video_path: Optional[Path] = None
    ) -> PublishOutcome:
        if not target_id:
            return PublishOutcome(status=PublishStatus.SKIPPED, error="No WhatsApp group selected")
        if not self.supports_groups:
            return PublishOutcome(
                status=PublishStatus.UNSUPPORTED,
                error="WhatsApp group messaging is not supported by the connected integration",
                error_kind=ErrorKind.UNSUPPORTED,
            )
        return await super().publish(text, image_path, target_id, video_path)


class _MockChannelBase(_MockBase, ChannelConnector):
    """Facebook Pages / Slack channels in test mode: a fixed list, and posts are only recorded."""

    supports_video = False
    label = ""

    def __init__(self, behaviour: Optional[MockBehaviour] = None, destinations: Optional[list[DiscoveredDestination]] = None):
        super().__init__(behaviour)
        self.destinations = destinations if destinations is not None else self._defaults()

    def _defaults(self) -> list[DiscoveredDestination]:  # pragma: no cover - overridden
        raise NotImplementedError

    def _capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            platform=self.platform, verified=True, can_publish_text=True, can_publish_image=True, can_discover_groups=True,
            actions={"list_destinations": f"MOCK_{self.platform.value.upper()}_LIST",
                     "publish_text": f"MOCK_{self.platform.value.upper()}_POST"},
            notes=[f"Mock connector: nothing is published to {self.label}"],
        )

    async def list_destinations(self) -> list[DiscoveredDestination]:
        if not self._is_connected():
            raise UnsupportedOperationError(f"{self.label} is not connected")
        return list(self.destinations)

    async def publish(self, text: str, image_path: Optional[Path] = None, target_id: Optional[str] = None) -> PublishOutcome:
        if not target_id:
            return PublishOutcome(status=PublishStatus.SKIPPED, error=f"No {self.label} destination selected")
        return await super().publish(text, image_path, target_id)


class MockFacebookConnector(_MockChannelBase):
    platform = Platform.FACEBOOK
    label = "Facebook"

    def _defaults(self) -> list[DiscoveredDestination]:
        return [
            DiscoveredDestination(destination_id="100000000000001", name="Mock Bakery Page", kind="page"),
            DiscoveredDestination(destination_id="100000000000002", name="Mock Events Page", kind="page"),
        ]


class MockSlackConnector(_MockChannelBase):
    platform = Platform.SLACK
    label = "Slack"

    def _defaults(self) -> list[DiscoveredDestination]:
        return [
            DiscoveredDestination(destination_id="C0MOCKGEN01", name="#general"),
            DiscoveredDestination(destination_id="C0MOCKANN02", name="#announcements"),
            DiscoveredDestination(destination_id="G0MOCKTEAM3", name="#team-private", kind="private_channel"),
        ]
