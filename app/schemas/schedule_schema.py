"""Mode B (recurring schedule) models."""
from __future__ import annotations

import re
from datetime import date, datetime
from enum import Enum
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.input_schema import ContentPreferences, InputType, Platform, clean_channel_ids
from app.schemas.post_schema import ExecutionStatus, utcnow

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class Frequency(str, Enum):
    HOURLY = "hourly"
    EVERY_6_HOURS = "every_6_hours"
    EVERY_12_HOURS = "every_12_hours"
    DAILY = "daily"
    WEEKLY = "weekly"
    CUSTOM = "custom"  # custom weekdays


# Interval frequencies repeat every N hours from the schedule's start moment.
INTERVAL_HOURS = {Frequency.HOURLY: 1, Frequency.EVERY_6_HOURS: 6, Frequency.EVERY_12_HOURS: 12}


class Recurrence(str, Enum):
    """The repeat choice offered by POST /api/posts/create."""

    NONE = "none"  # one post, published now
    HOURLY = Frequency.HOURLY.value
    EVERY_6_HOURS = Frequency.EVERY_6_HOURS.value
    EVERY_12_HOURS = Frequency.EVERY_12_HOURS.value
    DAILY = Frequency.DAILY.value


def parse_date_or_datetime(value):
    """'2026-11-05' -> date, '2026-11-05T09:30' / '2026-11-05 09:30' -> datetime; other types pass through."""
    if not isinstance(value, str):
        return value
    value = value.strip()
    if not value:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Invalid date '{value}', expected YYYY-MM-DD or YYYY-MM-DDTHH:MM") from exc


class Weekday(str, Enum):
    MON = "mon"
    TUE = "tue"
    WED = "wed"
    THU = "thu"
    FRI = "fri"
    SAT = "sat"
    SUN = "sun"


WEEKDAY_ORDER = [w for w in Weekday]


class ScheduleStatus(str, Enum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    DELETED = "DELETED"


def _validate_times(times: list[str]) -> list[str]:
    cleaned = []
    for t in times:
        t = t.strip()
        if not _TIME_RE.match(t):
            raise ValueError(f"Invalid time '{t}', expected HH:MM (24h)")
        cleaned.append(t)
    if len(set(cleaned)) != len(cleaned):
        raise ValueError("Posting times must be unique")
    return sorted(cleaned)


def _validate_tz(tz: str) -> str:
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Unknown timezone: {tz}") from exc
    return tz


class TimeSlot(BaseModel):
    slot_id: str  # e.g. "1000" for 10:00
    time: str  # HH:MM

    @classmethod
    def from_time(cls, t: str) -> "TimeSlot":
        return cls(slot_id=t.replace(":", ""), time=t)

    @property
    def hour(self) -> int:
        return int(self.time.split(":")[0])

    @property
    def minute(self) -> int:
        return int(self.time.split(":")[1])


class ScheduleConfigInput(BaseModel):
    """Scheduling configuration collected from the user. The topic is never part of it."""

    model_config = ConfigDict(extra="forbid")

    frequency: Frequency = Frequency.DAILY
    times: list[str] = Field(
        default_factory=list,
        max_length=12,
        description="Posting times HH:MM, e.g. ['10:00','18:00']. Not used by hourly/every_6_hours/every_12_hours.",
    )
    posts_per_day: Optional[int] = Field(default=None, ge=1, le=12)
    weekdays: list[Weekday] = Field(default_factory=list)
    # A date, or a date and time (interpreted in the schedule timezone, Asia/Kolkata by default).
    start_date: Optional[datetime | date] = None
    end_date: Optional[datetime | date] = None
    timezone: Optional[str] = None
    platforms: Optional[list[Platform]] = None
    whatsapp_group_ids: Optional[list[str]] = None
    channel_ids: Optional[list[str]] = None  # Facebook Pages / Slack channels, "<platform>:<id>"
    preferences: Optional[ContentPreferences] = None

    @field_validator("channel_ids")
    @classmethod
    def _channels(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return None if v is None else clean_channel_ids(v)

    @field_validator("times")
    @classmethod
    def _times(cls, v: list[str]) -> list[str]:
        return _validate_times(v)

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def _moment(cls, v):
        return parse_date_or_datetime(v)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: Optional[str]) -> Optional[str]:
        return _validate_tz(v) if v else v

    @property
    def is_interval(self) -> bool:
        return self.frequency in INTERVAL_HOURS

    @field_validator("platforms")
    @classmethod
    def _platforms(cls, v: Optional[list[Platform]]) -> Optional[list[Platform]]:
        if v is not None and not v:
            raise ValueError("At least one platform is required")
        return list(dict.fromkeys(v)) if v else v

    @model_validator(mode="after")
    def _consistency(self) -> "ScheduleConfigInput":
        if self.is_interval:
            if self.times or self.weekdays or self.posts_per_day:
                raise ValueError(f"{self.frequency.value} repeats from start_date; times/weekdays/posts_per_day are not used")
        # without times, fixed-time frequencies post at the start time on each scheduled day
        if self.posts_per_day is not None and self.posts_per_day != len(self.times):
            raise ValueError(f"posts_per_day={self.posts_per_day} but {len(self.times)} posting time(s) were given")
        if self.frequency in (Frequency.DAILY, *INTERVAL_HOURS) and self.weekdays:
            raise ValueError("weekdays are only used with weekly or custom frequency")
        if self.frequency == Frequency.WEEKLY and len(self.weekdays) > 1:
            raise ValueError("weekly frequency takes a single weekday; use 'custom' for several days")
        if self.frequency == Frequency.CUSTOM and not self.weekdays:
            raise ValueError("custom frequency requires at least one weekday")
        # start/end ordering is checked by the ScheduleManager once both are resolved in the timezone
        self.weekdays = sorted(set(self.weekdays), key=WEEKDAY_ORDER.index)
        return self


class ScheduleCreateRequest(BaseModel):
    """POST /api/schedules: a schedule for a published Mode A execution. Deliberately has no
    topic field: the topic comes from Mode A."""

    model_config = ConfigDict(extra="forbid")

    source_execution_id: str = Field(min_length=1, max_length=64)
    confirm: bool
    schedule: ScheduleConfigInput


class ScheduleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frequency: Optional[Frequency] = None
    times: Optional[list[str]] = None
    weekdays: Optional[list[Weekday]] = None
    end_date: Optional[datetime | date] = None
    clear_end_date: bool = False
    timezone: Optional[str] = None
    platforms: Optional[list[Platform]] = None
    whatsapp_group_ids: Optional[list[str]] = None
    add_whatsapp_group_ids: list[str] = Field(default_factory=list)
    remove_whatsapp_group_ids: list[str] = Field(default_factory=list)
    channel_ids: Optional[list[str]] = None  # replaces the schedule's Facebook Pages / Slack channels
    preferences: Optional[ContentPreferences] = None

    @field_validator("channel_ids")
    @classmethod
    def _channels(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return None if v is None else clean_channel_ids(v)

    @field_validator("times")
    @classmethod
    def _times(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        if v is None:
            return v
        if not v:
            raise ValueError("At least one posting time is required")
        return _validate_times(v)

    @field_validator("end_date", mode="before")
    @classmethod
    def _moment(cls, v):
        return parse_date_or_datetime(v)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: Optional[str]) -> Optional[str]:
        return _validate_tz(v) if v else v


class LastExecution(BaseModel):
    execution_id: str
    slot_id: Optional[str] = None
    status: ExecutionStatus
    at: datetime


class ScheduleRecord(BaseModel):
    schedule_id: str
    user_id: Optional[str] = None  # owner; scheduled runs post as this user
    brand_id: Optional[str] = None  # ...and as this brand (None = the default brand)
    # None when the schedule was created with a future start from POST /api/posts/create.
    source_execution_id: Optional[str] = None
    topic_id: Optional[str] = None
    original_topic: str
    topic_key: str
    input_type: InputType
    source_content_fingerprint: Optional[str] = None
    uploaded_image: Optional[str] = None
    website_url: Optional[str] = None  # re-read on every run so posts follow the site's current content
    frequency: Frequency
    weekdays: list[Weekday] = Field(default_factory=list)
    slots: list[TimeSlot]
    timezone: str
    start_date: date
    end_date: Optional[date] = None
    # Exact bounds (timezone-aware). start_at anchors interval frequencies; end_at is the last
    # moment a post may go out (end of end_date when only a date was given).
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    platforms: list[Platform]
    whatsapp_group_ids: list[str] = Field(default_factory=list)
    channel_ids: list[str] = Field(default_factory=list)  # Facebook Pages / Slack channels, "<platform>:<id>"
    preferences: ContentPreferences = Field(default_factory=ContentPreferences)
    status: ScheduleStatus = ScheduleStatus.ACTIVE
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    last_execution: Optional[LastExecution] = None
    next_execution: Optional[datetime] = None
    execution_count: int = 0


class ScheduleView(ScheduleRecord):
    upcoming_runs: list[datetime] = Field(default_factory=list)
