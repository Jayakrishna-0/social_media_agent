"""Mode B schedule management: creation from a Mode A execution, CRUD, and job registration."""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Callable, Optional
from zoneinfo import ZoneInfo

from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.auth.context import stamp, visible
from app.config import Settings
from app.scheduler.scheduler import SchedulerService
from app.schemas.input_schema import PostRequest
from app.schemas.post_schema import ExecutionRecord, ExecutionStatus, ExecutionType, RecurringDecision, utcnow
from app.schemas.schedule_schema import (
    INTERVAL_HOURS,
    WEEKDAY_ORDER,
    Frequency,
    LastExecution,
    ScheduleConfigInput,
    ScheduleRecord,
    ScheduleStatus,
    ScheduleUpdateRequest,
    ScheduleView,
    TimeSlot,
)
from app.storage.base_storage import BaseStorage, Collection, Items
from app.storage.history_manager import HistoryManager
from app.storage.json_storage import to_record
from app.utils.duplicate_checker import normalize_topic_key
from app.utils.logger import get_logger

if TYPE_CHECKING:
    from app.integrations.destination_manager import DestinationManager
    from app.integrations.whatsapp_group_manager import WhatsAppGroupManager
    from app.scheduler.jobs import ScheduledJobRunner

log = get_logger(__name__)


class ScheduleNotFoundError(KeyError):
    pass


class ScheduleValidationError(ValueError):
    pass


def job_id(schedule_id: str, slot_id: str) -> str:
    return f"social_post_{schedule_id}_{slot_id}"


def job_prefix(schedule_id: str) -> str:
    return f"social_post_{schedule_id}_"


def _localize(moment: datetime, tz: ZoneInfo) -> datetime:
    """A naive date-time is wall-clock time in ``tz`` (Asia/Kolkata by default)."""
    return moment.replace(tzinfo=tz) if moment.tzinfo is None else moment.astimezone(tz)


class ScheduleManager:
    def __init__(
        self,
        settings: Settings,
        storage: BaseStorage,
        history: HistoryManager,
        scheduler: SchedulerService,
        group_manager: "WhatsAppGroupManager",
        destinations: Optional["DestinationManager"] = None,
    ):
        self.settings = settings
        self.storage = storage
        self.history = history
        self.scheduler = scheduler
        self.group_manager = group_manager
        self.destinations = destinations  # Facebook Pages and Slack channels
        self.runner: Optional["ScheduledJobRunner"] = None

    # -- helpers --------------------------------------------------------------
    def tz(self, schedule: ScheduleRecord) -> ZoneInfo:
        return ZoneInfo(schedule.timezone)

    def end_bound(self, schedule: ScheduleRecord) -> Optional[datetime]:
        tz = self.tz(schedule)
        if schedule.end_at:
            return schedule.end_at.astimezone(tz)
        if schedule.end_date:
            return datetime.combine(schedule.end_date, time(23, 59, 59), tz)
        return None

    def has_ended(self, schedule: ScheduleRecord, now: Optional[datetime] = None) -> bool:
        end = self.end_bound(schedule)
        if end is None:
            return False
        now = now or datetime.now(self.tz(schedule))
        return now > end

    def build_trigger(self, schedule: ScheduleRecord, slot: TimeSlot) -> BaseTrigger:
        tz = self.tz(schedule)
        start = schedule.start_at.astimezone(tz) if schedule.start_at else datetime.combine(schedule.start_date, time.min, tz)
        end = self.end_bound(schedule)
        hours = INTERVAL_HOURS.get(schedule.frequency)
        if hours:
            return IntervalTrigger(hours=hours, start_date=start, end_date=end, timezone=tz)
        if schedule.frequency == Frequency.DAILY:
            day_of_week = "*"
        else:
            day_of_week = ",".join(w.value for w in schedule.weekdays)
        return CronTrigger(
            day_of_week=day_of_week,
            hour=slot.hour,
            minute=slot.minute,
            start_date=start,
            end_date=end,
            timezone=tz,
        )

    def resolve_window(self, config: ScheduleConfigInput) -> tuple[datetime, Optional[datetime]]:
        """Turn the user's start/end (dates, or date-times in the schedule timezone) into aware datetimes.

        No start means "now". A date-only end means the end of that day.
        """
        tz = ZoneInfo(config.timezone or self.settings.default_timezone)
        now = datetime.now(tz).replace(second=0, microsecond=0)
        start = config.start_date
        if start is None:
            start_at = now
        elif isinstance(start, datetime):
            start_at = _localize(start, tz)
            if start_at < now:
                raise ScheduleValidationError("start_date cannot be in the past")
        else:
            if start < now.date():
                raise ScheduleValidationError("start_date cannot be in the past")
            start_at = now if start == now.date() else datetime.combine(start, time.min, tz)

        end = config.end_date
        if end is None:
            end_at = None
        elif isinstance(end, datetime):
            end_at = _localize(end, tz)
        else:
            end_at = datetime.combine(end, time(23, 59, 59), tz)
        if end_at is not None and end_at <= start_at:
            raise ScheduleValidationError("end_date must be after start_date")
        return start_at, end_at

    def starts_now(self, start_at: datetime) -> bool:
        """True when the first post is due now (within a minute) rather than later."""
        return start_at <= datetime.now(start_at.tzinfo) + timedelta(minutes=1)

    def _slots(self, config: ScheduleConfigInput, start_at: datetime) -> list[TimeSlot]:
        hours = INTERVAL_HOURS.get(config.frequency)
        if hours:
            return [TimeSlot(slot_id=f"every_{hours}h", time=start_at.strftime("%H:%M"))]
        # no explicit times: post at the start time on every scheduled day
        return [TimeSlot.from_time(t) for t in (config.times or [start_at.strftime("%H:%M")])]

    def upcoming_runs(self, schedule: ScheduleRecord, count: int = 5, now: Optional[datetime] = None) -> list[datetime]:
        if schedule.status != ScheduleStatus.ACTIVE:
            return []
        now = now or datetime.now(self.tz(schedule))
        runs: list[datetime] = []
        for slot in schedule.slots:
            trigger = self.build_trigger(schedule, slot)
            previous, cursor = None, now
            for _ in range(count):
                nxt = trigger.get_next_fire_time(previous, cursor)
                if nxt is None:
                    break
                runs.append(nxt)
                previous, cursor = nxt, nxt + timedelta(seconds=1)
        return sorted(runs)[:count]

    def _view(self, schedule: ScheduleRecord) -> ScheduleView:
        upcoming = self.upcoming_runs(schedule)
        view = ScheduleView(**schedule.model_dump(), upcoming_runs=upcoming)
        view.next_execution = upcoming[0] if upcoming else None
        return view

    # -- Mode A -> Mode B ------------------------------------------------------
    async def source_execution(self, source_execution_id: str) -> ExecutionRecord:
        record = await self.history.get(source_execution_id)
        if record is None:
            raise ScheduleNotFoundError(f"Mode A execution {source_execution_id} not found")
        if record.execution_type not in (ExecutionType.ONE_TIME, ExecutionType.AGENT):
            raise ScheduleValidationError("Recurring schedules can only be created from a one-time post or a Feed post")
        if record.status not in (ExecutionStatus.COMPLETED, ExecutionStatus.PARTIALLY_COMPLETED):
            raise ScheduleValidationError(
                f"Mode A execution is {record.status.value}; only a published post's topic can be scheduled"
            )
        if not record.original_topic:
            raise ScheduleValidationError("Mode A execution has no recorded topic")
        return record

    async def create(
        self,
        source_execution_id: str,
        config: ScheduleConfigInput,
        window: Optional[tuple[datetime, Optional[datetime]]] = None,
    ) -> ScheduleView:
        """Recurring schedule for the topic of a published Mode A post.

        ``window`` is an already resolved (start_at, end_at), used when the Mode A post itself
        was the first post of the schedule.
        """
        source = await self.source_execution(source_execution_id)
        start_at, end_at = window or self.resolve_window(config)
        group_ids = config.whatsapp_group_ids if config.whatsapp_group_ids is not None else list(source.whatsapp_group_ids)
        channel_ids = config.channel_ids if config.channel_ids is not None else list(source.channel_ids)
        schedule = await self._save_new(
            config,
            start_at,
            end_at,
            group_ids,
            channel_ids=channel_ids,
            source_execution_id=source.execution_id,
            topic_id=source.topic_id,
            original_topic=source.original_topic,
            topic_key=source.topic_key or normalize_topic_key(source.original_topic),
            input_type=source.input_type,
            source_content_fingerprint=source.content_fingerprint,
            uploaded_image=source.uploaded_image,
            website_url=source.website_url,
            platforms=config.platforms or list(source.platforms),
            preferences=config.preferences or source.preferences,
        )
        await self.history.set_recurring_decision(source.execution_id, RecurringDecision.YES)
        return self._view(schedule)

    @staticmethod
    def pending(config: ScheduleConfigInput, window: tuple[datetime, Optional[datetime]]) -> dict:
        """What to keep on a post whose repeating schedule starts once the post itself is published."""
        return {
            "config": config.model_dump(mode="json"),
            "start_at": window[0].isoformat(),
            "end_at": window[1].isoformat() if window[1] else None,
        }

    async def start_pending(self, record: ExecutionRecord) -> Optional[ScheduleView]:
        """Start the repeating schedule a post was waiting on, now that the post has gone out.

        Returns None when the post had none, or when it was not published (the schedule is dropped).
        """
        pending = record.pending_schedule
        if not pending:
            return None

        def clear(r: ExecutionRecord) -> None:
            r.pending_schedule = None

        await self.history.update(record.execution_id, clear)
        if record.status not in (ExecutionStatus.COMPLETED, ExecutionStatus.PARTIALLY_COMPLETED):
            log.warning("Post %s is %s; its repeating schedule was not started", record.execution_id, record.status.value)
            return None
        window = (
            datetime.fromisoformat(pending["start_at"]),
            datetime.fromisoformat(pending["end_at"]) if pending.get("end_at") else None,
        )
        return await self.create(record.execution_id, ScheduleConfigInput.model_validate(pending["config"]), window)

    async def create_from_request(
        self, request: PostRequest, config: ScheduleConfigInput, window: tuple[datetime, Optional[datetime]]
    ) -> ScheduleView:
        """Recurring schedule whose first post is still in the future (nothing is published now)."""
        if not request.topic:
            raise ScheduleValidationError("A topic or website is required when the first post is scheduled for later")
        schedule = await self._save_new(
            config,
            *window,
            request.whatsapp_group_ids,
            channel_ids=list(request.channel_ids),
            original_topic=request.topic,
            topic_key=normalize_topic_key(request.topic),
            input_type=request.input_type,
            uploaded_image=request.uploaded_image,
            website_url=request.website,
            platforms=list(request.platforms),
            preferences=request.preferences,
        )
        return self._view(schedule)

    async def _save_new(
        self,
        config: ScheduleConfigInput,
        start_at: datetime,
        end_at: Optional[datetime],
        group_ids: list[str],
        **fields,
    ) -> ScheduleRecord:
        await self._validate_groups(group_ids)
        await self._validate_channels(fields.get("channel_ids") or [])
        # Times may arrive with a bare UTC offset (e.g. restored from JSON); express them in the
        # schedule's named timezone so wall-clock slots and DST rules are right.
        tz_name = config.timezone or self.settings.default_timezone
        start_at = _localize(start_at, ZoneInfo(tz_name))
        end_at = _localize(end_at, ZoneInfo(tz_name)) if end_at else None
        weekdays = list(config.weekdays)
        if config.frequency == Frequency.WEEKLY and not weekdays:
            weekdays = [WEEKDAY_ORDER[start_at.weekday()]]
        schedule = ScheduleRecord(
            schedule_id=f"sch_{uuid.uuid4().hex[:12]}",
            frequency=config.frequency,
            weekdays=weekdays,
            slots=self._slots(config, start_at),
            timezone=tz_name,
            start_date=start_at.date(),
            end_date=end_at.date() if end_at else None,
            start_at=start_at,
            end_at=end_at,
            whatsapp_group_ids=group_ids,
            **fields,
        )
        stamp(schedule)  # scheduled runs post as this user and brand
        await self.storage.upsert(Collection.SCHEDULES, schedule.schedule_id, to_record(schedule))
        self.register(schedule)
        log.info(
            "Created %s schedule %s for topic '%s' starting %s (%d slot(s))",
            schedule.frequency.value,
            schedule.schedule_id,
            schedule.original_topic,
            start_at.isoformat(),
            len(schedule.slots),
        )
        return schedule

    async def _validate_groups(self, group_ids: list[str]) -> None:
        if not group_ids:
            return
        _, rejected = await self.group_manager.resolve_targets(group_ids)
        if rejected:
            raise ScheduleValidationError(f"WhatsApp groups not selectable: {rejected}")

    async def _validate_channels(self, channel_ids: list[str]) -> None:
        """Facebook Pages / Slack channels must be ones found for the account and turned on in Connections."""
        if not channel_ids or self.destinations is None:
            return
        problems = await self.destinations.validate_keys(channel_ids)
        if problems:
            raise ScheduleValidationError("These Pages/channels can't receive posts: " + "; ".join(problems.values()))

    # -- CRUD --------------------------------------------------------------------
    async def get(self, schedule_id: str) -> Optional[ScheduleRecord]:
        raw = await self.storage.get(Collection.SCHEDULES, schedule_id)
        return ScheduleRecord.model_validate(raw) if raw and visible(raw) else None

    async def require(self, schedule_id: str) -> ScheduleRecord:
        schedule = await self.get(schedule_id)
        if schedule is None or schedule.status == ScheduleStatus.DELETED:
            raise ScheduleNotFoundError(schedule_id)
        return schedule

    async def view(self, schedule_id: str) -> ScheduleView:
        return self._view(await self.require(schedule_id))

    async def list(self, include_deleted: bool = False) -> list[ScheduleView]:
        schedules = [ScheduleRecord.model_validate(r) for r in await self.storage.list(Collection.SCHEDULES) if visible(r)]
        if not include_deleted:
            schedules = [s for s in schedules if s.status != ScheduleStatus.DELETED]
        schedules.sort(key=lambda s: s.created_at, reverse=True)
        return [self._view(s) for s in schedules]

    async def _mutate(self, schedule_id: str, fn: Callable[[ScheduleRecord], None]) -> ScheduleRecord:
        def op(items: Items) -> ScheduleRecord:
            raw = items.get(schedule_id)
            if raw is None or raw.get("status") == ScheduleStatus.DELETED.value or not visible(raw):
                raise ScheduleNotFoundError(schedule_id)
            schedule = ScheduleRecord.model_validate(raw)
            fn(schedule)
            schedule.updated_at = utcnow()
            items[schedule_id] = to_record(schedule)
            return schedule

        return await self.storage.mutate(Collection.SCHEDULES, op)

    async def update(self, schedule_id: str, changes: ScheduleUpdateRequest) -> ScheduleView:
        current = await self.require(schedule_id)
        groups = list(current.whatsapp_group_ids if changes.whatsapp_group_ids is None else changes.whatsapp_group_ids)
        groups = [g for g in groups if g not in changes.remove_whatsapp_group_ids]
        groups += [g for g in changes.add_whatsapp_group_ids if g not in groups]
        await self._validate_groups([g for g in groups if g not in current.whatsapp_group_ids])
        channels = list(current.channel_ids) if changes.channel_ids is None else list(changes.channel_ids)
        await self._validate_channels([c for c in channels if c not in current.channel_ids])

        frequency = changes.frequency or current.frequency
        interval = frequency in INTERVAL_HOURS
        if interval != (current.frequency in INTERVAL_HOURS):
            raise ScheduleValidationError(
                "Cannot switch between hourly/6h/12h and fixed-time frequencies; create a new schedule instead"
            )
        if interval and (changes.times is not None or changes.weekdays):
            raise ScheduleValidationError(f"{frequency.value} repeats from the start time; times/weekdays are not used")
        weekdays = list(changes.weekdays) if changes.weekdays is not None else list(current.weekdays)
        if frequency == Frequency.DAILY or interval:
            weekdays = []
        elif frequency == Frequency.WEEKLY:
            if len(weekdays) > 1:
                raise ScheduleValidationError("weekly frequency takes a single weekday; use 'custom' for several days")
            weekdays = weekdays or [WEEKDAY_ORDER[current.start_date.weekday()]]
        elif not weekdays:
            raise ScheduleValidationError("custom frequency requires at least one weekday")
        tz = ZoneInfo(changes.timezone or current.timezone)
        if changes.clear_end_date:
            end_at = None
        elif isinstance(changes.end_date, datetime):
            end_at = _localize(changes.end_date, tz)
        elif changes.end_date:
            end_at = datetime.combine(changes.end_date, time(23, 59, 59), tz)
        else:
            end_at = self.end_bound(current)
        start_at = current.start_at or datetime.combine(current.start_date, time.min, tz)
        if end_at and end_at <= start_at:
            raise ScheduleValidationError("end_date must be after start_date")
        if changes.platforms is not None and not changes.platforms:
            raise ScheduleValidationError("At least one platform is required")

        def apply(s: ScheduleRecord) -> None:
            s.frequency = frequency
            s.weekdays = sorted(set(weekdays), key=WEEKDAY_ORDER.index)
            if interval:
                hours = INTERVAL_HOURS[frequency]
                s.slots = [TimeSlot(slot_id=f"every_{hours}h", time=s.slots[0].time)]
            elif changes.times is not None:
                s.slots = [TimeSlot.from_time(t) for t in changes.times]
            if changes.timezone:
                s.timezone = changes.timezone
            if changes.platforms is not None:
                s.platforms = list(dict.fromkeys(changes.platforms))
            if changes.preferences is not None:
                s.preferences = changes.preferences
            s.whatsapp_group_ids = groups
            s.channel_ids = channels
            s.end_at = end_at
            s.end_date = end_at.date() if end_at else None

        schedule = await self._mutate(schedule_id, apply)
        self.register(schedule)
        return self._view(schedule)

    async def pause(self, schedule_id: str) -> ScheduleView:
        def apply(s: ScheduleRecord) -> None:
            if s.status != ScheduleStatus.ACTIVE:
                raise ScheduleValidationError(f"Schedule is {s.status.value}")
            s.status = ScheduleStatus.PAUSED

        schedule = await self._mutate(schedule_id, apply)
        self.unregister(schedule_id)
        return self._view(schedule)

    async def resume(self, schedule_id: str) -> ScheduleView:
        def apply(s: ScheduleRecord) -> None:
            if s.status != ScheduleStatus.PAUSED:
                raise ScheduleValidationError(f"Schedule is {s.status.value}")
            if self.has_ended(s):
                raise ScheduleValidationError("Schedule end_date has passed")
            s.status = ScheduleStatus.ACTIVE

        schedule = await self._mutate(schedule_id, apply)
        self.register(schedule)
        return self._view(schedule)

    async def delete(self, schedule_id: str) -> None:
        def apply(s: ScheduleRecord) -> None:
            s.status = ScheduleStatus.DELETED

        await self._mutate(schedule_id, apply)
        self.unregister(schedule_id)  # jobs removed; record kept for audit/history

    async def mark_completed(self, schedule_id: str) -> None:
        def apply(s: ScheduleRecord) -> None:
            s.status = ScheduleStatus.COMPLETED

        await self._mutate(schedule_id, apply)
        self.unregister(schedule_id)

    async def record_execution(self, schedule_id: str, slot_id: str, record: ExecutionRecord) -> None:
        def apply(s: ScheduleRecord) -> None:
            s.last_execution = LastExecution(
                execution_id=record.execution_id, slot_id=slot_id, status=record.status, at=record.finished_at or utcnow()
            )
            s.execution_count += 1

        try:
            schedule = await self._mutate(schedule_id, apply)
        except ScheduleNotFoundError:
            return
        if self.has_ended(schedule) or not self.upcoming_runs(schedule, 1):
            if schedule.status == ScheduleStatus.ACTIVE and schedule.end_date:
                await self.mark_completed(schedule_id)

    async def executions(self, schedule_id: str, limit: int = 50) -> list[ExecutionRecord]:
        await self.require(schedule_id)
        return await self.history.list(schedule_id=schedule_id, limit=limit)

    # -- APScheduler registration ------------------------------------------------
    def _job_name(self, schedule: ScheduleRecord) -> str:
        return f"{schedule.schedule_id}@{schedule.updated_at.isoformat()}"

    def register(self, schedule: ScheduleRecord) -> None:
        """(Re)register jobs for a schedule in this process, if it owns the scheduler."""
        if not self.scheduler.running or self.runner is None:
            return  # the owning scheduler process picks the change up on reconcile
        self.unregister(schedule.schedule_id)
        if schedule.status != ScheduleStatus.ACTIVE or self.has_ended(schedule):
            return
        for slot in schedule.slots:
            self.scheduler.add_job(
                job_id(schedule.schedule_id, slot.slot_id),
                self.runner.run,
                self.build_trigger(schedule, slot),
                kwargs={"schedule_id": schedule.schedule_id, "slot_id": slot.slot_id},
                name=self._job_name(schedule),
            )

    def unregister(self, schedule_id: str) -> None:
        if not self.scheduler.running:
            return
        for job in self.scheduler.jobs_with_prefix(job_prefix(schedule_id)):
            self.scheduler.remove_job(job.id)

    async def reconcile(self) -> int:
        """Bring registered jobs in line with schedules.json (restart recovery + cross-process edits)."""
        if not self.scheduler.running or self.runner is None:
            return 0
        schedules = [ScheduleRecord.model_validate(r) for r in await self.storage.list(Collection.SCHEDULES)]
        changed = 0
        wanted_prefixes = set()
        for schedule in schedules:
            if schedule.status == ScheduleStatus.ACTIVE and self.has_ended(schedule):
                await self.mark_completed(schedule.schedule_id)
                continue
            jobs = self.scheduler.jobs_with_prefix(job_prefix(schedule.schedule_id))
            if schedule.status != ScheduleStatus.ACTIVE:
                if jobs:
                    self.unregister(schedule.schedule_id)
                    changed += 1
                continue
            wanted_prefixes.add(job_prefix(schedule.schedule_id))
            expected_ids = {job_id(schedule.schedule_id, s.slot_id) for s in schedule.slots}
            current_ok = {j.id for j in jobs} == expected_ids and all(j.name == self._job_name(schedule) for j in jobs)
            if not current_ok:
                self.register(schedule)
                changed += 1
        for job in self.scheduler.jobs_with_prefix("social_post_"):
            if not any(job.id.startswith(p) for p in wanted_prefixes):
                self.scheduler.remove_job(job.id)
                changed += 1
        if changed:
            log.info("Reconciled scheduler jobs (%d change(s))", changed)
        return changed
