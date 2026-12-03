"""APScheduler service (a normal Python service, not an AI agent). Verified against APScheduler 3.11.

Exactly one process may own the jobs: ownership is a non-blocking file lock in the data
directory. Run it inside the API process for development (SCHEDULER_ENABLED=true) or as a
dedicated process in production:

    python -m app.scheduler.scheduler
"""
from __future__ import annotations

import asyncio
import signal
from datetime import datetime
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_MAX_INSTANCES, EVENT_JOB_MISSED, JobEvent
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.interval import IntervalTrigger
from filelock import FileLock, Timeout

from app.config import Settings
from app.utils.logger import get_logger

log = get_logger(__name__)

RECONCILE_JOB_ID = "system_reconcile_schedules"


class SchedulerService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.timezone = ZoneInfo(settings.default_timezone)
        self.scheduler = AsyncIOScheduler(
            timezone=self.timezone,
            job_defaults={
                "coalesce": True,  # collapse a backlog of missed runs into one
                "max_instances": 1,  # a slot never overlaps itself
                "misfire_grace_time": settings.scheduler_misfire_grace_seconds,
            },
        )
        self._owner_lock = FileLock(str(settings.data_dir / "scheduler.owner.lock"))
        self.is_owner = False
        self.job_status: dict[str, dict[str, Any]] = {}
        self.scheduler.add_listener(
            self._on_event, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR | EVENT_JOB_MISSED | EVENT_JOB_MAX_INSTANCES
        )

    @property
    def running(self) -> bool:
        return self.scheduler.running

    def start(self) -> bool:
        """Start if this process can own the jobs. Returns False when another instance owns them."""
        if self.running:
            return True
        try:
            self._owner_lock.acquire(timeout=0)
        except Timeout:
            log.warning("Another scheduler instance owns the jobs; this process will not run schedules")
            return False
        self.is_owner = True
        self.scheduler.start()
        log.info("Scheduler started (timezone=%s)", self.timezone)
        return True

    async def shutdown(self, wait: bool = True) -> None:
        if self.running:
            # AsyncIOScheduler.shutdown is dispatched onto the event loop (run_in_event_loop),
            # so yield until it has actually stopped before releasing ownership.
            self.scheduler.shutdown(wait=wait)
            for _ in range(100):
                if not self.scheduler.running:
                    break
                await asyncio.sleep(0.01)
            log.info("Scheduler stopped")
        if self.is_owner:
            self._owner_lock.release()
            self.is_owner = False

    def _on_event(self, event: JobEvent) -> None:
        status = {
            EVENT_JOB_EXECUTED: "EXECUTED",
            EVENT_JOB_ERROR: "ERROR",
            EVENT_JOB_MISSED: "MISSED",
            EVENT_JOB_MAX_INSTANCES: "SKIPPED_OVERLAP",
        }.get(event.code, str(event.code))
        self.job_status[event.job_id] = {"status": status, "at": datetime.now(self.timezone).isoformat()}
        if event.code == EVENT_JOB_ERROR:
            log.error("Job %s raised: %r", event.job_id, getattr(event, "exception", None))
        elif event.code in (EVENT_JOB_MISSED, EVENT_JOB_MAX_INSTANCES):
            log.warning("Job %s %s", event.job_id, status)

    # -- job management -------------------------------------------------------
    def add_job(self, job_id: str, func: Callable, trigger: BaseTrigger, kwargs: dict, name: str) -> None:
        # replace_existing prevents duplicate registration of the same job id
        self.scheduler.add_job(func, trigger=trigger, id=job_id, name=name, kwargs=kwargs, replace_existing=True)

    def remove_job(self, job_id: str) -> None:
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)

    def jobs_with_prefix(self, prefix: str) -> list:
        return [j for j in self.scheduler.get_jobs() if j.id.startswith(prefix)]

    def next_run_time(self, job_id: str) -> Optional[datetime]:
        job = self.scheduler.get_job(job_id)
        return job.next_run_time if job else None

    def add_interval_job(self, job_id: str, func: Callable, seconds: int, name: str) -> None:
        """A system job that runs every ``seconds`` (e.g. the posting agent's minute tick)."""
        self.scheduler.add_job(func, IntervalTrigger(seconds=seconds), id=job_id, name=name, replace_existing=True)

    def add_reconcile_job(self, func: Callable, seconds: int = 30) -> None:
        self.scheduler.add_job(
            func, IntervalTrigger(seconds=seconds), id=RECONCILE_JOB_ID, name="reconcile schedules", replace_existing=True
        )


async def run_standalone() -> None:
    """Dedicated scheduler process: restores schedules and runs until SIGINT/SIGTERM."""
    from app.config import get_settings
    from app.dependencies import build_container
    from app.utils.logger import setup_logging

    settings = get_settings()
    settings.ensure_directories()
    setup_logging(settings.log_level, settings.log_dir)
    container = build_container(settings)
    await container.startup(start_scheduler=True)
    if not container.scheduler.is_owner:
        await container.shutdown()
        raise SystemExit("Scheduler lock held by another process")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows: rely on KeyboardInterrupt
            pass
    try:
        await stop.wait()
    finally:
        await container.shutdown()


if __name__ == "__main__":
    try:
        asyncio.run(run_standalone())
    except KeyboardInterrupt:
        pass
