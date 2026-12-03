"""The daily posting agent.

Each evening (AgentSettings.generate_at, in the user's timezone) it makes the next day's posts from
the brand profile, one per posting time, rotating through the brand's content pillars. They wait in
the user's Feed (status AWAITING_APPROVAL, feed_state "new"):

* Keep  -> feed_state "kept": published automatically at its planned time (at once if that has passed).
* Skip  -> discarded; nothing is published.
* auto_post -> made posts are kept straight away.

``tick()`` runs every minute in the process that owns the scheduler: it plans each user's next day
when due and publishes kept posts whose time has come.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, Awaitable, Callable, Optional
from zoneinfo import ZoneInfo

from app.auth.context import UserContext, as_user, owner_of
from app.schemas.brand_schema import BrandProfile
from app.schemas.input_schema import ContentPreferences, PostRequest
from app.schemas.post_schema import ExecutionRecord, ExecutionStatus, ExecutionType, FeedState, WorkflowTrigger, utcnow
from app.storage.base_storage import Collection
from app.storage.history_manager import new_execution_id
from app.utils.logger import get_logger

if TYPE_CHECKING:
    from app.agents.orchestrator import OrchestratorAgent
    from app.auth.users import UserStore
    from app.storage.brand_store import BrandStore
    from app.storage.history_manager import HistoryManager

log = get_logger(__name__)

DEFAULT_PILLAR = "why customers choose us"
_WAITING = (ExecutionStatus.PENDING, ExecutionStatus.RUNNING, ExecutionStatus.AWAITING_APPROVAL)


class AgentError(ValueError):
    pass


def slot_times(profile: BrandProfile, day: date) -> list[datetime]:
    """The posting times of ``day`` in the user's timezone (as aware datetimes)."""
    tz = ZoneInfo(profile.agent.timezone)
    times = profile.agent.post_times[: profile.agent.posts_per_day]
    return [datetime.combine(day, time.fromisoformat(t), tz) for t in times]


def next_slots(profile: BrandProfile, now: Optional[datetime] = None) -> list[datetime]:
    """The next occurrence of each posting time (later today, else tomorrow)."""
    tz = ZoneInfo(profile.agent.timezone)
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    slots = []
    for slot in slot_times(profile, now.date()):
        slots.append(slot if slot > now + timedelta(minutes=5) else slot + timedelta(days=1))
    return sorted(slots)


class PostingAgent:
    def __init__(
        self,
        orchestrator: "OrchestratorAgent",
        history: "HistoryManager",
        brands: "BrandStore",
        users: "UserStore",
        run_task: Callable[[Awaitable, str], asyncio.Task],
    ):
        self.orchestrator = orchestrator
        self.history = history
        self.brands = brands
        self.users = users
        self.run_task = run_task
        self._planning: set[str] = set()  # users whose posts are being made right now

    # ------------------------------------------------------------------ making posts
    def is_planning(self, user_id: str) -> bool:
        return user_id in self._planning

    def _request(self, profile: BrandProfile, pillar: str) -> PostRequest:
        prefs = ContentPreferences(
            post_style="promotional",
            image_mode=profile.agent.image_mode,
            audience=profile.audience[:200] or None,
        )
        # the pillar is the topic: each one keeps its own history, so its angles never repeat
        return PostRequest(topic=f"{profile.name}: {pillar}"[:300], platforms=list(profile.agent.platforms),
                           preferences=prefs, require_approval=True)

    async def start_planning(self, user: UserContext, profile: BrandProfile, slots: list[datetime]) -> list[ExecutionRecord]:
        """Register one draft per slot now (so the Feed shows them at once) and make them in the background."""
        if not profile.agent.platforms:
            raise AgentError("Choose at least one platform for the agent")
        if user.user_id in self._planning:
            raise AgentError("Posts are already being made; they will appear in your feed shortly")
        pillars = profile.content_pillars or [DEFAULT_PILLAR]
        triggers = []
        for i, slot in enumerate(slots):
            pillar = pillars[(profile.pillar_cursor + i) % len(pillars)]
            triggers.append(WorkflowTrigger(
                execution_id=new_execution_id(), execution_type=ExecutionType.AGENT,
                request=self._request(profile, pillar), planned_for=slot,
            ))
        with as_user(user):
            records = [await self.orchestrator.register(t) for t in triggers]
            await self.brands.mark_planned(user.user_id, max(s.date() for s in slots), len(slots))
        self._planning.add(user.user_id)
        self.run_task(self._make_all(user, triggers, profile.agent.auto_post), f"agent-{user.user_id}")
        log.info("Agent making %d post(s) for %s", len(triggers), user.user_id)
        return records

    async def _make_all(self, user: UserContext, triggers: list[WorkflowTrigger], auto_post: bool) -> None:
        try:
            with as_user(user):
                for trigger in triggers:  # one at a time: kind to the LLM, image and Composio limits
                    record = await self.orchestrator.execute(trigger)
                    if auto_post and record.status == ExecutionStatus.AWAITING_APPROVAL:
                        await self.keep(record.execution_id, publish_if_due=False)
        finally:
            self._planning.discard(user.user_id)

    async def plan_now(self, user: UserContext) -> list[ExecutionRecord]:
        """"Make posts now": drafts for the next occurrence of each posting time."""
        with as_user(user):
            profile = await self.brands.get(user.user_id)
        if profile is None:
            raise AgentError("Set up your brand first")
        return await self.start_planning(user, profile, next_slots(profile))

    # ------------------------------------------------------------------ feed actions (as the user)
    async def _require_agent_post(self, execution_id: str) -> ExecutionRecord:
        record = await self.history.require(execution_id)
        if record.execution_type != ExecutionType.AGENT:
            raise AgentError("This post is not from the posting agent")
        return record

    async def keep(self, execution_id: str, publish_if_due: bool = True) -> ExecutionRecord:
        await self._require_agent_post(execution_id)

        def apply(r: ExecutionRecord) -> None:
            if r.status != ExecutionStatus.AWAITING_APPROVAL:
                raise AgentError("This post is not ready yet" if r.status in (ExecutionStatus.PENDING, ExecutionStatus.RUNNING)
                                 else f"This post is {r.status.value.lower().replace('_', ' ')}")
            r.feed_state = FeedState.KEPT

        record = await self.history.update(execution_id, apply)
        if publish_if_due and (record.planned_for is None or record.planned_for <= utcnow()):
            return await self.orchestrator.publish_approved(execution_id)  # its time has passed: post now
        return record

    async def skip(self, execution_id: str) -> ExecutionRecord:
        await self._require_agent_post(execution_id)
        await self.orchestrator.discard(execution_id)

        def apply(r: ExecutionRecord) -> None:
            r.feed_state = FeedState.SKIPPED

        return await self.history.update(execution_id, apply)

    async def unqueue(self, execution_id: str) -> ExecutionRecord:
        """Take a kept post out of the queue, back into the feed."""
        await self._require_agent_post(execution_id)

        def apply(r: ExecutionRecord) -> None:
            if r.feed_state != FeedState.KEPT or r.status != ExecutionStatus.AWAITING_APPROVAL:
                raise AgentError("Only queued posts that have not gone out yet can be moved back")
            r.feed_state = FeedState.NEW

        return await self.history.update(execution_id, apply)

    async def post_now(self, execution_id: str) -> ExecutionRecord:
        await self.keep(execution_id, publish_if_due=False)
        return await self.orchestrator.publish_approved(execution_id)

    async def feed(self) -> list[ExecutionRecord]:
        records = await self.history.list(limit=1_000_000)
        items = [r for r in records if r.execution_type == ExecutionType.AGENT
                 and r.feed_state == FeedState.NEW and r.status in _WAITING]
        return sorted(items, key=lambda r: r.planned_for or r.created_at)

    async def queued(self) -> list[ExecutionRecord]:
        records = await self.history.list(limit=1_000_000)
        items = [r for r in records if r.execution_type == ExecutionType.AGENT
                 and r.feed_state == FeedState.KEPT and r.status in _WAITING]
        return sorted(items, key=lambda r: r.planned_for or r.created_at)

    # ------------------------------------------------------------------ every minute (system task)
    async def tick(self, now: Optional[datetime] = None) -> None:
        now = now or datetime.now(timezone.utc)
        try:
            await self._plan_due(now)
        except Exception:
            log.exception("Agent planning failed")
        try:
            await self._publish_due(now)
        except Exception:
            log.exception("Publishing queued agent posts failed")

    async def _user(self, user_id: str) -> Optional[UserContext]:
        user = await self.users.get(user_id)
        return user.context() if user else None

    async def _plan_due(self, now: datetime) -> None:
        for profile in await self.brands.with_agent_enabled():
            tz = ZoneInfo(profile.agent.timezone)
            local = now.astimezone(tz)
            if local.time() < time.fromisoformat(profile.agent.generate_at):
                continue
            tomorrow = local.date() + timedelta(days=1)
            if profile.last_planned_for is not None and profile.last_planned_for >= tomorrow:
                continue
            user = await self._user(profile.user_id)
            if user is None or self.is_planning(user.user_id):
                continue
            try:
                await self.start_planning(user, profile, slot_times(profile, tomorrow))
            except AgentError as exc:
                log.warning("Agent for %s not run: %s", profile.user_id, exc)

    async def _publish_due(self, now: datetime) -> None:
        due = []
        for raw in await self.history.storage.list(Collection.HISTORY):
            if (raw.get("execution_type") == ExecutionType.AGENT.value and raw.get("feed_state") == FeedState.KEPT.value
                    and raw.get("status") == ExecutionStatus.AWAITING_APPROVAL.value and raw.get("planned_for")):
                if datetime.fromisoformat(raw["planned_for"]) <= now:
                    due.append((owner_of(raw), raw["execution_id"]))
        for user_id, execution_id in due:
            user = await self._user(user_id)
            if user is None:
                continue
            with as_user(user):
                try:
                    log.info("Publishing queued agent post %s", execution_id)
                    await self.orchestrator.publish_approved(execution_id)
                except Exception as exc:  # e.g. published by a click a moment ago
                    log.warning("Queued post %s not published: %s", execution_id, exc)
