"""The daily posting agent: feed (keep / skip), queue and calendar, "make posts now"."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from app.auth.context import UserContext
from app.dependencies import AppContainer, get_container, get_current_user, rate_limit
from app.schemas.input_schema import Platform
from app.schemas.post_schema import ExecutionRecord
from app.scheduler.posting_agent import AgentError, PostingAgent

router = APIRouter(prefix="/api/agent", tags=["agent"])


class AgentStatus(BaseModel):
    has_brand: bool
    enabled: bool
    auto_post: bool
    making_posts: bool  # drafts are being made right now
    next_run: Optional[datetime] = None  # when tomorrow's posts will be made
    feed_count: int
    queued_count: int


class QueueItem(BaseModel):
    kind: Literal["agent", "schedule"]
    when: datetime
    title: str
    platforms: list[Platform]
    execution_id: Optional[str] = None
    schedule_id: Optional[str] = None
    image_path: Optional[str] = None


def _agent(container: AppContainer) -> PostingAgent:
    if container.posting_agent is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The posting agent is not available")
    return container.posting_agent


def _bad(exc: AgentError) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, str(exc))


@router.get("/status", response_model=AgentStatus)
async def agent_status(user: UserContext = Depends(get_current_user), container: AppContainer = Depends(get_container)):
    agent = _agent(container)
    profile = await container.brands.get()
    next_run = None
    if profile and profile.agent.enabled:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(profile.agent.timezone)
        now = datetime.now(tz)
        hh, mm = map(int, profile.agent.generate_at.split(":"))
        run = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if run <= now or (profile.last_planned_for and profile.last_planned_for >= (now + timedelta(days=1)).date()):
            run += timedelta(days=1)
        next_run = run
    return AgentStatus(
        has_brand=profile is not None,
        enabled=bool(profile and profile.agent.enabled),
        auto_post=bool(profile and profile.agent.auto_post),
        making_posts=agent.is_planning(user.user_id),
        next_run=next_run,
        feed_count=len(await agent.feed()),
        queued_count=len(await agent.queued()),
    )


@router.get("/feed", response_model=list[ExecutionRecord])
async def get_feed(container: AppContainer = Depends(get_container)):
    """Posts the agent made that wait for Keep or Skip (including ones still being made)."""
    return await _agent(container).feed()


@router.post("/plan-now", response_model=list[ExecutionRecord], status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(rate_limit)])
async def plan_now(user: UserContext = Depends(get_current_user), container: AppContainer = Depends(get_container)):
    """Make the next posts right away instead of waiting for the evening run."""
    try:
        return await _agent(container).plan_now(user)
    except AgentError as exc:
        raise _bad(exc) from exc


@router.post("/feed/{execution_id}/keep", response_model=ExecutionRecord)
async def keep(execution_id: str, container: AppContainer = Depends(get_container)):
    try:
        return await _agent(container).keep(execution_id)
    except AgentError as exc:
        raise _bad(exc) from exc


@router.post("/feed/{execution_id}/skip", response_model=ExecutionRecord)
async def skip(execution_id: str, container: AppContainer = Depends(get_container)):
    try:
        return await _agent(container).skip(execution_id)
    except AgentError as exc:
        raise _bad(exc) from exc


@router.post("/queue/{execution_id}/unqueue", response_model=ExecutionRecord)
async def unqueue(execution_id: str, container: AppContainer = Depends(get_container)):
    try:
        return await _agent(container).unqueue(execution_id)
    except AgentError as exc:
        raise _bad(exc) from exc


@router.post("/queue/{execution_id}/post-now", response_model=ExecutionRecord)
async def post_now(execution_id: str, container: AppContainer = Depends(get_container)):
    try:
        return await _agent(container).post_now(execution_id)
    except AgentError as exc:
        raise _bad(exc) from exc


@router.get("/queue", response_model=list[QueueItem])
async def queue(days: int = Query(7, ge=1, le=31), container: AppContainer = Depends(get_container)):
    """Everything going out in the next ``days``: kept agent posts and upcoming schedule runs."""
    until = datetime.now(timezone.utc) + timedelta(days=days)
    items: list[QueueItem] = []
    for r in await _agent(container).queued():
        when = r.planned_for or r.created_at
        if when <= until:
            items.append(QueueItem(kind="agent", when=when, title=r.content_headline or r.original_topic or "Post",
                                   platforms=r.platforms, execution_id=r.execution_id, image_path=r.image_path))
    for s in await container.schedules.list():
        for run in container.schedules.upcoming_runs(await container.schedules.require(s.schedule_id), 50):
            if run <= until:
                items.append(QueueItem(kind="schedule", when=run, title=s.original_topic or "Scheduled post",
                                       platforms=s.platforms, schedule_id=s.schedule_id))
    return sorted(items, key=lambda i: i.when)
