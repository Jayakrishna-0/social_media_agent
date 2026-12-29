"""Scheduled job body: every trigger runs the complete Orchestrator workflow."""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Optional

from app.auth.context import OWNER_USER_ID, as_user
from app.config import Settings
from app.schemas.input_schema import ContentPreferences, ImageMode, PostRequest
from app.schemas.post_schema import ExecutionRecord, ExecutionType, WorkflowTrigger
from app.schemas.schedule_schema import ScheduleStatus
from app.storage.history_manager import new_execution_id
from app.utils.logger import get_logger

if TYPE_CHECKING:
    from app.agents.orchestrator import OrchestratorAgent
    from app.auth.users import UserStore
    from app.storage.brand_store import BrandStore
    from app.scheduler.schedule_manager import ScheduleManager

log = get_logger(__name__)


def alternate_run(prefs: ContentPreferences, run_index: int) -> ContentPreferences:
    """media_mix "alternate": scheduled runs take turns, the video on even runs and the image on odd ones.
    Only the medium that goes out is made, so a turn never pays for the other one."""
    if prefs.media_mix != "alternate" or prefs.video_mode != "generate" or prefs.image_mode == ImageMode.NONE:
        return prefs
    if run_index % 2 == 0:
        return prefs.model_copy(update={"media_mix": "video_only", "image_mode": ImageMode.NONE})
    return prefs.model_copy(update={"media_mix": "image_only", "video_mode": "none"})


class ScheduledJobRunner:
    def __init__(self, settings: Settings, orchestrator: "OrchestratorAgent", manager: "ScheduleManager",
                 users: Optional["UserStore"] = None, brands: Optional["BrandStore"] = None):
        self.settings = settings
        self.orchestrator = orchestrator
        self.manager = manager
        self.users = users
        self.brands = brands
        self._locks: dict[str, asyncio.Lock] = {}

    async def run(self, schedule_id: str, slot_id: str) -> Optional[ExecutionRecord]:
        # Slots of the same schedule run one at a time, so an evening run always sees the
        # morning run's angle/content. A stuck run makes later slots skip instead of piling up.
        lock = self._locks.setdefault(schedule_id, asyncio.Lock())
        try:
            await asyncio.wait_for(lock.acquire(), timeout=self.settings.scheduler_overlap_wait_seconds)
        except asyncio.TimeoutError:
            log.warning("Skipping %s/%s: previous execution of this schedule still running", schedule_id, slot_id)
            return None
        try:
            return await self._run_locked(schedule_id, slot_id)
        finally:
            lock.release()

    async def _run_locked(self, schedule_id: str, slot_id: str) -> Optional[ExecutionRecord]:
        schedule = await self.manager.get(schedule_id)
        if schedule is None or schedule.status != ScheduleStatus.ACTIVE:
            log.info("Schedule %s is not active; removing its jobs", schedule_id)
            self.manager.unregister(schedule_id)
            return None
        if self.manager.has_ended(schedule):
            await self.manager.mark_completed(schedule_id)
            return None
        # Run as the schedule's owner: their Composio accounts, groups, history and topics.
        owner_id = schedule.user_id or OWNER_USER_ID
        owner = await self.users.get(owner_id) if self.users is not None else None
        if owner is None:
            log.warning("Schedule %s belongs to unknown user %s; pausing it", schedule_id, owner_id)
            await self.manager.pause(schedule_id)
            return None
        ctx = owner.context()
        if schedule.brand_id:  # post as the schedule's brand: its own accounts and groups
            brand = await self.brands.get(schedule.brand_id, user_id=owner.user_id) if self.brands else None
            if brand is None:
                log.warning("Schedule %s belongs to deleted brand %s; pausing it", schedule_id, schedule.brand_id)
                await self.manager.pause(schedule_id)
                return None
            from app.storage.brand_store import BrandStore
            ctx = BrandStore.context(ctx, brand)
        with as_user(ctx):
            return await self._run_as_owner(schedule, schedule_id, slot_id)

    async def _run_as_owner(self, schedule, schedule_id: str, slot_id: str) -> Optional[ExecutionRecord]:
        prefs = alternate_run(schedule.preferences, schedule.execution_count)
        reuse_upload = prefs.image_mode in (ImageMode.AUTO, ImageMode.REUSE_UPLOADED)
        request = PostRequest(
            topic=schedule.original_topic,
            website=schedule.website_url,
            uploaded_image=schedule.uploaded_image if reuse_upload else None,
            platforms=schedule.platforms,
            whatsapp_group_ids=schedule.whatsapp_group_ids,
            channel_ids=schedule.channel_ids,
            preferences=prefs,
        )
        trigger = WorkflowTrigger(
            execution_id=new_execution_id(),
            execution_type=ExecutionType.SCHEDULED,
            request=request,
            schedule_id=schedule_id,
            slot_id=slot_id,
            source_execution_id=schedule.source_execution_id,
            original_topic=schedule.original_topic,  # always the Mode A topic
            scheduled_time=datetime.now(self.manager.tz(schedule)),
        )
        log.info("Schedule %s slot %s triggering execution %s", schedule_id, slot_id, trigger.execution_id)
        record = await self.orchestrator.execute(trigger)
        await self.manager.record_execution(schedule_id, slot_id, record)
        return record
