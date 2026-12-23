"""The Feed: make drafts for a brand, edit / regenerate them, then schedule or post. Plus the queue."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from app.agents.orchestrator import ApprovalError
from app.auth.context import UserContext
from app.dependencies import HTTP_422, AppContainer, get_container, get_current_user, rate_limit
from app.scheduler.schedule_manager import ScheduleValidationError
from app.schemas.schedule_schema import Frequency, ScheduleConfigInput
from app.schemas.brand_schema import DraftTextEdit, GenerateRequest, PostNowRequest, RegenerateRequest, ScheduleDraftRequest
from app.schemas.input_schema import Platform
from app.schemas.post_schema import ExecutionRecord
from app.scheduler.posting_agent import AgentError, PostingAgent

router = APIRouter(prefix="/api/agent", tags=["feed"])


class AgentStatus(BaseModel):
    brand_count: int
    making_posts: bool  # drafts for the selected brand are being made right now
    feed_count: int
    queued_count: int
    video_available: bool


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


def _conflict(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, str(exc))


@router.get("/status", response_model=AgentStatus)
async def agent_status(user: UserContext = Depends(get_current_user), container: AppContainer = Depends(get_container)):
    agent = _agent(container)
    return AgentStatus(
        brand_count=len(await container.brands.list()),
        making_posts=agent.is_making(user),
        feed_count=len(await agent.feed()),
        queued_count=len(await agent.queued()),
        video_available=agent.video_available(),
    )


@router.get("/feed", response_model=list[ExecutionRecord])
async def get_feed(container: AppContainer = Depends(get_container)):
    """The selected brand's drafts that wait for review (including ones still being made)."""
    return await _agent(container).feed()


@router.post("/generate", response_model=list[ExecutionRecord], status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(rate_limit)])
async def generate(body: GenerateRequest, user: UserContext = Depends(get_current_user),
                   container: AppContainer = Depends(get_container)):
    """Make one draft per posting time for a brand, with an image, a video, both, or text only."""
    try:
        _, records = await _agent(container).generate(user, body)
    except AgentError as exc:
        raise _conflict(exc) from exc
    return records


@router.put("/feed/{execution_id}/text", response_model=ExecutionRecord)
async def edit_text(execution_id: str, body: DraftTextEdit, container: AppContainer = Depends(get_container)):
    """Save the user's own wording for one platform."""
    await _agent(container)._agent_post(execution_id)
    try:
        return await container.orchestrator.edit_draft_text(execution_id, body.platform, body.text)
    except ApprovalError as exc:
        raise _conflict(exc) from exc


@router.post("/feed/{execution_id}/regenerate-text", response_model=ExecutionRecord, dependencies=[Depends(rate_limit)])
async def regenerate_text(execution_id: str, body: RegenerateRequest = RegenerateRequest(),
                          container: AppContainer = Depends(get_container)):
    await _agent(container)._agent_post(execution_id)
    try:
        return await container.orchestrator.regenerate_text(execution_id, body.suggestion)
    except ApprovalError as exc:
        raise _conflict(exc) from exc


@router.post("/feed/{execution_id}/regenerate-image", response_model=ExecutionRecord, dependencies=[Depends(rate_limit)])
async def regenerate_image(execution_id: str, body: RegenerateRequest = RegenerateRequest(),
                           container: AppContainer = Depends(get_container)):
    await _agent(container)._agent_post(execution_id)
    try:
        return await container.orchestrator.regenerate_draft_image(execution_id, body.suggestion)
    except ApprovalError as exc:
        raise _conflict(exc) from exc


@router.post("/feed/{execution_id}/schedule", response_model=ExecutionRecord)
async def schedule(execution_id: str, body: ScheduleDraftRequest, container: AppContainer = Depends(get_container)):
    """Approve the draft and post it once at the chosen time, or make it the first post of a repeating schedule.

    Times without an offset are India time, as on the Create page.
    """
    agent = _agent(container)
    try:
        if body.repeat is None:
            if body.when is None:
                raise AgentError("Pick a time in the future, or use Post now")
            when = body.when if body.when.tzinfo else body.when.replace(tzinfo=ZoneInfo(container.settings.default_timezone))
            return await agent.schedule(execution_id, when, media=body.media)

        config = ScheduleConfigInput(frequency=Frequency(body.repeat), start_date=body.when, end_date=body.end)
        try:
            window = container.schedules.resolve_window(config)  # checks start/end before anything is posted
        except ScheduleValidationError as exc:
            raise HTTPException(HTTP_422, str(exc).replace("start_date", "Start").replace("end_date", "End")) from exc
        repeat = container.schedules.pending(config, window)
        if container.schedules.starts_now(window[0]):
            return await agent.post_now(execution_id, repeat=repeat, media=body.media)
        return await agent.schedule(execution_id, window[0], repeat=repeat, media=body.media)
    except (AgentError, ApprovalError) as exc:
        raise _conflict(exc) from exc


@router.post("/feed/{execution_id}/post-now", response_model=ExecutionRecord)
async def post_now(execution_id: str, body: Optional[PostNowRequest] = None, container: AppContainer = Depends(get_container)):
    try:
        return await _agent(container).post_now(execution_id, media=body.media if body else None)
    except (AgentError, ApprovalError) as exc:
        raise _conflict(exc) from exc


@router.post("/feed/{execution_id}/skip", response_model=ExecutionRecord)
async def skip(execution_id: str, container: AppContainer = Depends(get_container)):
    try:
        return await _agent(container).skip(execution_id)
    except (AgentError, ApprovalError) as exc:
        raise _conflict(exc) from exc


@router.post("/queue/{execution_id}/unqueue", response_model=ExecutionRecord)
async def unqueue(execution_id: str, container: AppContainer = Depends(get_container)):
    try:
        return await _agent(container).unqueue(execution_id)
    except AgentError as exc:
        raise _conflict(exc) from exc


@router.post("/queue/{execution_id}/post-now", response_model=ExecutionRecord)
async def queue_post_now(execution_id: str, container: AppContainer = Depends(get_container)):
    try:
        return await _agent(container).post_now(execution_id)
    except (AgentError, ApprovalError) as exc:
        raise _conflict(exc) from exc


@router.get("/queue", response_model=list[QueueItem])
async def queue(days: int = Query(7, ge=1, le=31), container: AppContainer = Depends(get_container)):
    """What the selected brand has going out in the next ``days``: scheduled drafts and repeating schedules."""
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
