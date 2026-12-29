"""Connector, capability, WhatsApp group and channel (Facebook Page / Slack channel) models."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.input_schema import Platform
from app.schemas.post_schema import ErrorKind, PublishStatus, utcnow


class ConnectorState(str, Enum):
    CONNECTED = "CONNECTED"
    NOT_CONFIGURED = "NOT_CONFIGURED"
    NOT_CONNECTED = "NOT_CONNECTED"
    AUTH_FAILED = "AUTH_FAILED"
    ERROR = "ERROR"


class ConnectorCapabilities(BaseModel):
    platform: Platform
    verified: bool = False  # True only when derived from live tool schemas (or the mock)
    can_publish_text: bool = False
    can_publish_image: bool = False
    can_discover_groups: bool = False
    can_message_groups: bool = False
    actions: dict[str, str] = Field(default_factory=dict)  # capability -> action slug
    notes: list[str] = Field(default_factory=list)


class ConnectorStatus(BaseModel):
    platform: Platform
    mode: str
    state: ConnectorState
    connected_account_id: Optional[str] = None
    capabilities: Optional[ConnectorCapabilities] = None
    error: Optional[str] = None
    last_checked: datetime = Field(default_factory=utcnow)


class PublishOutcome(BaseModel):
    """What a connector reports for one publish attempt. PUBLISHED only on platform confirmation."""

    status: PublishStatus
    external_post_id: Optional[str] = None
    error: Optional[str] = None
    error_kind: Optional[ErrorKind] = None
    warnings: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)


class DiscoveredGroup(BaseModel):
    group_id: str
    name: str


class WhatsAppGroup(BaseModel):
    group_id: str
    user_id: Optional[str] = None  # owner (two users can both be in the same group)
    brand_id: Optional[str] = None  # each brand's WhatsApp account has its own groups
    name: str
    selected: bool = False
    enabled: bool = True
    discovered_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)
    available: bool = True  # False when no longer returned by discovery


class GroupDiscoveryResponse(BaseModel):
    supported: bool
    groups: list[WhatsAppGroup] = Field(default_factory=list)
    message: Optional[str] = None


class GroupSelectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_ids: list[str] = Field(min_length=1, max_length=200)
    replace: bool = False  # True: selection becomes exactly these groups


class GroupUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: Optional[bool] = None
    selected: Optional[bool] = None


# ---- Facebook Pages and Slack channels: places to post, found from the connected account (like WhatsApp groups)
class DiscoveredDestination(BaseModel):
    """One place the connected account can post to, exactly as the platform returned it (ids are never made up)."""

    destination_id: str
    name: str
    kind: str = "channel"  # "page" (Facebook) / "channel" / "private_channel" (Slack)
    can_post: bool = True
    problem: Optional[str] = None  # why posting may fail, e.g. "Add the app to #general first"


class Destination(BaseModel):
    platform: Platform
    destination_id: str
    user_id: Optional[str] = None  # owner
    brand_id: Optional[str] = None  # each brand connects its own accounts, so each has its own list
    name: str
    kind: str = "channel"
    selected: bool = False
    enabled: bool = True
    available: bool = True  # False when the last refresh no longer returned it
    can_post: bool = True
    problem: Optional[str] = None
    discovered_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)


class DestinationDiscoveryResponse(BaseModel):
    platform: Platform
    supported: bool
    destinations: list[Destination] = Field(default_factory=list)
    message: Optional[str] = None


class DestinationSelectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    destination_ids: list[str] = Field(min_length=1, max_length=200)
    replace: bool = False  # True: the selection becomes exactly these
