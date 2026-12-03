"""Post APIs: one-time posts (Mode A) and recurring posts (Mode B) created from one endpoint."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from app.dependencies import HTTP_422, AppContainer, get_container, rate_limit
from app.schemas.input_schema import ContentPreferences, Platform, PostRequest, VideoStyle, VideoVoice
from app.schemas.post_schema import (
    ExecutionRecord,
    ExecutionResponse,
    ExecutionStatus,
    ExecutionType,
    PostListResponse,
    PostSummary,
    PublishStatus,
    WorkflowTrigger,
)
from app.schemas.schedule_schema import Frequency, Recurrence, ScheduleConfigInput, ScheduleView
from app.storage.history_manager import ExecutionNotFoundError, new_execution_id
from app.utils.duplicate_checker import normalize_topic_key
from app.tools.website_tools import fetch_website, find_url, locate_website
from app.utils.logger import get_logger
from app.utils.media_handler import InvalidImageError, save_image_bytes

router = APIRouter(prefix="/api/posts", tags=["posts"])
log = get_logger(__name__)


def _split_commas(values: list[str]) -> list[str]:
    """Swagger UI sends a multi-select as one comma-joined value ('linkedin,instagram'); accept both forms."""
    return [part.strip() for v in values for part in v.split(",") if part.strip()]


# Plain strings so comma-joined values get through form parsing; the enum keeps the Swagger dropdown.
_PLATFORM_ITEMS = {"items": {"type": "string", "enum": [p.value for p in Platform]}}


async def _store_upload(image: UploadFile, container: AppContainer) -> str:
    max_bytes = container.settings.max_upload_bytes
    data = await image.read(max_bytes + 1)
    try:
        path, _ = save_image_bytes(data, container.settings.upload_dir, max_bytes, prefix="up_")
    except InvalidImageError as exc:
        raise HTTPException(HTTP_422, str(exc)) from exc
    return path.name


@router.post("/create", dependencies=[Depends(rate_limit)])
async def create_post(
    topic: Optional[str] = Form(None),
    script: Optional[str] = Form(None),
    text: Optional[str] = Form(None),
    website: Optional[str] = Form(
        None,
        description="Write the post about a website: a link, a domain (example.com) or a name (looked up with web search). "
        "Links pasted into topic or text are detected automatically.",
    ),
    platforms: list[str] = Form(
        [Platform.LINKEDIN.value],
        description="One or more of linkedin, whatsapp, instagram, twitter (repeat the field or comma-separate)",
        json_schema_extra=_PLATFORM_ITEMS,
    ),
    whatsapp_group_ids: list[str] = Form([], description="Repeat the field or comma-separate"),
    preferences: Optional[str] = Form(None, description="JSON object of ContentPreferences"),
    image: Optional[UploadFile] = File(None),
    recurrence: Recurrence = Form(
        Recurrence.NONE, description="none = post once now; hourly, every_6_hours, every_12_hours or daily = keep posting"
    ),
    start_date: Optional[str] = Form(
        None, description="Indian time (Asia/Kolkata): YYYY-MM-DD or YYYY-MM-DDTHH:MM. Default: now"
    ),
    end_date: Optional[str] = Form(
        None, description="Indian time: last day (YYYY-MM-DD) or last moment (YYYY-MM-DDTHH:MM) to post. Default: no end"
    ),
    review: bool = Form(
        False,
        description="Stop when the post and image are ready and wait for POST /api/posts/{id}/approve (or /discard). "
        "For a recurring post this applies to the first post; the schedule starts once it is approved.",
    ),
    wait: bool = Query(True, description="Wait for the workflow to finish (false = run in background)"),
    container: AppContainer = Depends(get_container),
):
    """Create a post, optionally repeating it on a schedule.

    * ``recurrence=none``: Mode A, one post published now.
    * a recurrence starting now (no ``start_date``, or a start within the next minute): the first
      post is published now and the topic then repeats every hour / 6 h / 12 h / day until ``end_date``.
    * a recurrence starting later: nothing is published now; the first post goes out at ``start_date``.

    Every scheduled run is a full workflow with fresh research and new content.
    """
    try:
        prefs = ContentPreferences.model_validate(json.loads(preferences)) if preferences else ContentPreferences()
        config = None
        if recurrence != Recurrence.NONE:
            config = ScheduleConfigInput(frequency=Frequency(recurrence.value), start_date=start_date, end_date=end_date)
        elif start_date or end_date:
            raise HTTPException(HTTP_422, "start_date/end_date need a recurrence: hourly, every_6_hours, every_12_hours or daily")
        uploaded = await _store_upload(image, container) if image is not None and image.filename else None
        request = PostRequest(
            topic=topic,
            script=script,
            text=text,
            website=website,
            uploaded_image=uploaded,
            platforms=_split_commas(platforms),
            whatsapp_group_ids=_split_commas(whatsapp_group_ids),
            preferences=prefs,
            require_approval=review,
        )
    except json.JSONDecodeError as exc:
        raise HTTPException(HTTP_422, "preferences must be valid JSON") from exc
    except ValidationError as exc:
        raise HTTPException(HTTP_422, exc.errors(include_url=False, include_context=False, include_input=False)) from exc

    trigger = WorkflowTrigger(execution_id=new_execution_id(), execution_type=ExecutionType.ONE_TIME, request=request)
    if config is None:
        if wait:
            record = await container.orchestrator.execute(trigger)
            return ExecutionResponse.from_record(record)
        record = await container.orchestrator.register(trigger)
        container.run_in_background(trigger)
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=ExecutionResponse.from_record(record).model_dump(mode="json"))

    # Validate the window before anything is published.
    window = container.schedules.resolve_window(config)
    if not container.schedules.starts_now(window[0]):
        if request.website and not request.topic:
            # No post exists yet to take the topic from: name it after the website (each run re-reads the site).
            url = find_url(request.website) or await locate_website(request.website, container.orchestrator.web_search.provider)
            page = await fetch_website(url)
            request = request.model_copy(update={"topic": page.name, "website": page.url})
        view = await container.schedules.create_from_request(request, config, window)
        first = view.next_execution or window[0]
        return JSONResponse(
            status_code=status.HTTP_201_CREATED,
            content={
                "status": "SCHEDULED",
                "message": f"Nothing was published now. The first post goes out at {first.isoformat()} ({view.timezone}).",
                "schedule": view.model_dump(mode="json"),
            },
        )

    async def start_schedule(record: ExecutionRecord) -> Optional[ScheduleView]:
        if record.status == ExecutionStatus.AWAITING_APPROVAL:
            # Start the schedule only after the user approves (and we publish) this first post.
            pending = {
                "config": config.model_dump(mode="json"),
                "start_at": window[0].isoformat(),
                "end_at": window[1].isoformat() if window[1] else None,
            }

            def remember(r: ExecutionRecord) -> None:
                r.pending_schedule = pending

            await container.history.update(record.execution_id, remember)
            return None
        if record.status not in (ExecutionStatus.COMPLETED, ExecutionStatus.PARTIALLY_COMPLETED):
            log.warning("First post %s is %s; recurring schedule not created", record.execution_id, record.status.value)
            return None
        return await container.schedules.create(record.execution_id, config, window)

    if not wait:
        record = await container.orchestrator.register(trigger)
        container.run_in_background(trigger, then=start_schedule)
        body = ExecutionResponse.from_record(record).model_dump(mode="json")
        body["next_action"] = None
        body["schedule"] = None
        body["message"] = "The recurring schedule is created once this first post is published (see GET /api/schedules)."
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=body)

    record = await container.orchestrator.execute(trigger)
    view = await start_schedule(record)
    body = ExecutionResponse.from_record(record).model_dump(mode="json")
    body["next_action"] = None
    body["schedule"] = view.model_dump(mode="json") if view else None
    if record.status == ExecutionStatus.AWAITING_APPROVAL:
        body["message"] = "Review the post, then approve it to publish and start the schedule."
    elif view is None:
        body["warnings"].append("The recurring schedule was not created because the first post was not published.")
    return body


@router.post("/{execution_id}/approve")
async def approve_post(execution_id: str, container: AppContainer = Depends(get_container)):
    """Publish a post that is waiting for approval, exactly as it was previewed."""
    record = await container.orchestrator.publish_approved(execution_id)
    body = ExecutionResponse.from_record(record).model_dump(mode="json")
    body["schedule"] = None
    if record.pending_schedule:
        pending = record.pending_schedule

        def clear(r: ExecutionRecord) -> None:
            r.pending_schedule = None

        await container.history.update(execution_id, clear)
        if record.status in (ExecutionStatus.COMPLETED, ExecutionStatus.PARTIALLY_COMPLETED):
            window = (
                datetime.fromisoformat(pending["start_at"]),
                datetime.fromisoformat(pending["end_at"]) if pending.get("end_at") else None,
            )
            view = await container.schedules.create(execution_id, ScheduleConfigInput.model_validate(pending["config"]), window)
            body["schedule"] = view.model_dump(mode="json")
            body["next_action"] = None
        else:
            body["warnings"].append("The recurring schedule was not started because the post was not published.")
    return body


@router.post("/{execution_id}/discard", response_model=ExecutionResponse)
async def discard_post(execution_id: str, container: AppContainer = Depends(get_container)):
    """Reject a post that is waiting for approval: nothing is published."""
    return ExecutionResponse.from_record(await container.orchestrator.discard(execution_id))


class VideoRequest(BaseModel):
    aspect: Literal["16x9", "9x16", "1x1"] = "16x9"
    max_seconds: int = Field(default=30, ge=10, le=60)
    voice: Optional[VideoVoice] = None  # None = the server default; "none" = no voice-over
    style: Optional[VideoStyle] = None  # None = the server default (VIDEO_STYLE)
    sfx: Optional[bool] = None  # sound effects; None = the server default (VIDEO_SFX)


@router.post(
    "/{execution_id}/video",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ExecutionResponse,
    dependencies=[Depends(rate_limit)],
)
async def generate_video(
    execution_id: str, body: VideoRequest = VideoRequest(), container: AppContainer = Depends(get_container)
):
    """Make a motion-graphics video for an existing post with the local Claude Code (takes several minutes).

    Text and images stay with the configured providers; only this button uses Claude Code. Poll
    GET /api/posts/{id} until ``video_status`` is no longer RUNNING. A post waiting for approval gets
    the video attached and publishes it on approval; an already published post just keeps it.
    """
    record = await container.orchestrator.start_post_video(execution_id)
    container.run_task(
        container.orchestrator.finish_post_video(execution_id, body.aspect, body.max_seconds, body.voice, body.style, body.sfx),
        name=f"video-{execution_id}",
    )
    return ExecutionResponse.from_record(record)


@router.get("", response_model=PostListResponse)
async def list_posts(
    platform: Optional[Platform] = None,
    status_filter: Optional[ExecutionStatus] = Query(None, alias="status"),
    published_only: bool = Query(False, description="Only executions with at least one published post"),
    schedule_id: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    container: AppContainer = Depends(get_container),
):
    """Every post created by this app, newest first: execution id plus each platform's post id."""
    records = await container.history.list(schedule_id=schedule_id, status=status_filter, limit=1_000_000)
    items = [PostSummary.from_record(r) for r in records]
    if platform:
        for item in items:
            item.posts = [p for p in item.posts if p.platform == platform]
        items = [i for i in items if i.posts]
    if published_only:
        items = [i for i in items if any(p.status == PublishStatus.PUBLISHED for p in i.posts)]
    return PostListResponse(total=len(items), limit=limit, offset=offset, items=items[offset : offset + limit])


@router.get("/status/{execution_id}")
async def execution_status(execution_id: str, container: AppContainer = Depends(get_container)):
    record = await container.history.get(execution_id)
    if record is None:
        raise ExecutionNotFoundError(execution_id)
    response = ExecutionResponse.from_record(record).model_dump(mode="json")
    response["steps"] = {k: v.value for k, v in record.steps.items()}
    return response


@router.get("/history", response_model=list[ExecutionRecord])
async def posting_history(
    schedule_id: Optional[str] = None,
    topic: Optional[str] = None,
    status_filter: Optional[ExecutionStatus] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    container: AppContainer = Depends(get_container),
):
    return await container.history.list(
        schedule_id=schedule_id,
        topic_key=normalize_topic_key(topic) if topic else None,
        status=status_filter,
        limit=limit,
        offset=offset,
    )


@router.get("/{post_id}", response_model=ExecutionRecord)
async def get_post(post_id: str, container: AppContainer = Depends(get_container)):
    return await container.history.require(post_id)
