"""Post APIs: one-time posts (Mode A) and recurring posts (Mode B) created from one endpoint."""
from __future__ import annotations

import asyncio
import json
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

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
from app.tools.website_tools import WebsiteError, fetch_website, find_url, is_blocked, locate_website, read_from_search
from app.utils.retry_handler import PermanentError
from app.utils.aspects import DEFAULT_FORMAT, PLATFORM_IMAGE_CONFIG, UnknownImageFormatError, resolve_format
from app.agents.idea_suggester import IdeaRequest
from app.utils.image_models import REMOVED_PROVIDERS, ImageChoiceError, normalize_selection
from app.utils.logger import get_logger
from app.utils.file_handler import media_key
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
    await asyncio.to_thread(media_key, path)  # keep the upload in the media store (the database with DATABASE_URL)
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
        description="One or more of linkedin, whatsapp, instagram, twitter, facebook, slack (repeat the field or comma-separate)",
        json_schema_extra=_PLATFORM_ITEMS,
    ),
    whatsapp_group_ids: list[str] = Form([], description="Repeat the field or comma-separate"),
    channel_ids: list[str] = Form(
        [], description="Facebook Pages / Slack channels as <platform>:<id>, e.g. slack:C0123 (repeat the field or "
        "comma-separate). None for a platform = every Page/channel selected in Connections"),
    preferences: Optional[str] = Form(None, description="JSON object of ContentPreferences"),
    image: Optional[UploadFile] = File(None),
    website_source: Literal["website", "search"] = Form(
        "website",
        description="search = the website blocks automated reading (see POST /api/posts/check-website) and the user "
        "chose to write the post from web search results about it",
    ),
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
        raw_prefs = json.loads(preferences) if preferences else None
        if isinstance(raw_prefs, dict) and str(raw_prefs.get("image_provider") or "").lower() in REMOVED_PROVIDERS:
            raise HTTPException(HTTP_422, f"Image provider '{raw_prefs['image_provider']}' is no longer available. Choose OpenAI or Google Gemini.")
        prefs = ContentPreferences.model_validate(raw_prefs) if raw_prefs is not None else ContentPreferences()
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
            website_from_search=website_source == "search",
            uploaded_image=uploaded,
            platforms=_split_commas(platforms),
            whatsapp_group_ids=_split_commas(whatsapp_group_ids),
            channel_ids=_split_commas(channel_ids),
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
            provider = container.orchestrator.web_search.provider
            try:
                url = find_url(request.website) or await locate_website(request.website, provider)
                page = await (read_from_search(url, provider) if request.website_from_search else fetch_website(url))
            except Exception as exc:
                if is_blocked(exc):
                    raise HTTPException(HTTP_422, {"code": "website_blocked", "website": request.website, "message": (
                        f"{request.website} blocks automated reading. Use web search results about it, or write the post yourself.")}) from exc
                if isinstance(exc, (WebsiteError, PermanentError)):
                    raise HTTPException(HTTP_422, f"Could not read that website: {exc}") from exc
                raise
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
            pending = container.schedules.pending(config, window)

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


class WebsiteCheck(BaseModel):
    website: str = Field(min_length=3, max_length=500)


@router.post("/check-website", dependencies=[Depends(rate_limit)])
async def check_website(body: WebsiteCheck, container: AppContainer = Depends(get_container)):
    """Before a post about a website starts: can the site be read? (A few seconds; nothing is written or spent.)

    * ``readable: true``  -> create the post as usual;
    * ``blocked: true``   -> the site refuses automated reading: the browser asks the user to use web search
      results (``website_source=search`` on /create) or to write the post from their own text;
    * 422                 -> not a usable website at all (not found, not allowed, not a web page).
    """
    provider = container.orchestrator.web_search.provider
    try:
        url = find_url(body.website) or await locate_website(body.website, provider)
    except (WebsiteError, PermanentError) as exc:
        raise HTTPException(HTTP_422, f"Could not find that website: {exc}") from exc
    try:
        page = await fetch_website(url, timeout=12.0)
    except Exception as exc:
        if is_blocked(exc):
            log.info("Website %s blocked automated reading: %s", url, exc)
            return {"readable": False, "blocked": True, "url": url, "search_available": provider is not None,
                    "message": f"{url} blocks automated reading."}
        if isinstance(exc, (WebsiteError, PermanentError)):
            raise HTTPException(HTTP_422, f"Could not read that website: {exc}") from exc
        raise
    return {"readable": True, "blocked": False, "url": page.url, "name": page.name, "search_available": provider is not None}


@router.post("/{execution_id}/approve")
async def approve_post(execution_id: str, container: AppContainer = Depends(get_container)):
    """Publish a post that is waiting for approval, exactly as it was previewed."""
    record = await container.orchestrator.publish_approved(execution_id)
    body = ExecutionResponse.from_record(record).model_dump(mode="json")
    body["schedule"] = None
    if record.pending_schedule:
        view = await container.schedules.start_pending(record)
        if view is not None:
            body["schedule"] = view.model_dump(mode="json")
            body["next_action"] = None
        else:
            body["warnings"].append("The recurring schedule was not started because the post was not published.")
    return body


@router.post("/{execution_id}/discard", response_model=ExecutionResponse)
async def discard_post(execution_id: str, container: AppContainer = Depends(get_container)):
    """Reject a post that is waiting for approval: nothing is published."""
    return ExecutionResponse.from_record(await container.orchestrator.discard(execution_id))


class TextEdit(BaseModel):
    platform: Platform
    text: str = Field(min_length=1, max_length=6000)


class Suggestion(BaseModel):
    """What the user wants different (optional): their own ideas and wording come first."""

    suggestion: Optional[str] = Field(default=None, max_length=1500)


class ImageModelChoice(BaseModel):
    """The image model to use for this try (see GET /api/posts/image-providers); empty = the one saved with the post."""

    provider: Optional[str] = Field(default=None, max_length=40)
    model: Optional[str] = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def _known(self):
        try:
            normalize_selection(self.provider, self.model)
        except ImageChoiceError as exc:
            raise ValueError(str(exc)) from exc
        return self


class ImageRegeneration(Suggestion, ImageModelChoice):
    # {"instagram": "story"}: make the picture in another format (see GET /api/posts/image-formats)
    formats: dict[str, str] = Field(default_factory=dict)
    # Step 5B: what to make (ad creative, illustration, infographic or carousel) and the user's visual direction
    creative_type: Optional[Literal["ad", "illustration", "infographic", "carousel"]] = None
    direction: Optional[str] = Field(default=None, max_length=1200)

    @field_validator("formats")
    @classmethod
    def _valid_formats(cls, value: dict[str, str]) -> dict[str, str]:
        try:
            return {resolve_format(platform, name)["platform"]: name for platform, name in value.items()}
        except UnknownImageFormatError as exc:
            raise ValueError(str(exc)) from exc


class Instruction(BaseModel):
    instruction: str = Field(min_length=3, max_length=1500)


class ImageInstruction(Instruction, ImageModelChoice):
    pass


class ContentEdit(BaseModel):
    """The user's own edit of one platform's post."""

    platform: Platform
    caption: str = Field(min_length=1, max_length=6000)
    hashtags: list[str] = Field(default_factory=list, max_length=30)
    title: Optional[str] = Field(default=None, max_length=200)
    call_to_action: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = Field(default=None, max_length=400)


@router.get("/image-formats")
async def image_formats(container: AppContainer = Depends(get_container)):
    """The picture size of every platform and the alternative formats, plus whether the image model can edit pictures."""
    provider = container.orchestrator.image_generator.provider
    return {
        "platforms": PLATFORM_IMAGE_CONFIG,
        "default_format": DEFAULT_FORMAT,
        "edit_supported": bool(provider is not None and provider.supports_edit),
        "generate_supported": provider is not None,
    }


class IdeasRequest(BaseModel):
    """Step 3: the campaign context the ideas are based on (the saved brand profile is added by the server)."""

    platforms: list[Platform] = Field(min_length=1, max_length=4)
    product: Optional[str] = Field(default=None, max_length=300)
    objective: Optional[str] = Field(default=None, max_length=300)
    audience: Optional[str] = Field(default=None, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=1000)
    website: Optional[str] = Field(default=None, max_length=500)  # the product's link or name: read first
    text: Optional[str] = Field(default=None, max_length=6000)  # the user's own notes: read first
    tone: str = Field(default="professional", max_length=40)
    language: str = Field(default="English", max_length=40)
    avoid: list[str] = Field(default_factory=list, max_length=60)  # titles already suggested
    own_topic: Optional[str] = Field(default=None, max_length=300)  # the user's own topic, made into one idea
    count: int = Field(default=4, ge=3, le=5)

    @field_validator("own_topic")
    @classmethod
    def _own_topic_not_empty(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not value.strip():
            raise ValueError("Enter your topic or campaign idea")
        return value.strip() if value else value

    @field_validator("avoid")
    @classmethod
    def _short_titles(cls, value: list[str]) -> list[str]:
        return [v.strip()[:200] for v in value if v and v.strip()]


@router.post("/ideas", dependencies=[Depends(rate_limit)])
async def suggest_ideas(body: IdeasRequest, container: AppContainer = Depends(get_container)):
    """Step 3: 3 to 5 different post ideas (or the user's own topic as one structured idea). Nothing is posted or saved."""
    ideas = await container.orchestrator.suggest_ideas(IdeaRequest(**body.model_dump()))
    return {"ideas": [i.model_dump() for i in ideas]}


@router.get("/image-providers")
async def image_providers(container: AppContainer = Depends(get_container)):
    """The image providers and models, what each can do (edit, aspect ratios) and whether this server has its key.

    Never contains an API key. ``default`` is what a post uses when it chose no model.
    """
    return container.orchestrator.image_generator.providers.describe()


@router.put("/{execution_id}/text", response_model=ExecutionRecord)
async def edit_post_text(execution_id: str, body: TextEdit, container: AppContainer = Depends(get_container)):
    """Replace the text one platform will post (only while the post waits for approval)."""
    return await container.orchestrator.edit_text(execution_id, body.platform, body.text)


@router.post("/{execution_id}/regenerate-content", response_model=ExecutionRecord, dependencies=[Depends(rate_limit)])
async def regenerate_post_content(
    execution_id: str, body: Suggestion = Suggestion(), container: AppContainer = Depends(get_container)
):
    """Write the post again from the same research, following the user's suggestion. The picture is kept."""
    return await container.orchestrator.regenerate_content(execution_id, body.suggestion)


@router.post("/{execution_id}/regenerate-image", response_model=ExecutionRecord, dependencies=[Depends(rate_limit)])
async def regenerate_post_image(
    execution_id: str, body: ImageRegeneration = ImageRegeneration(), container: AppContainer = Depends(get_container)
):
    """Design a new picture in every platform's format, following the user's suggestion. The text is kept."""
    return await container.orchestrator.regenerate_image(
        execution_id, body.suggestion, body.formats, body.provider, body.model, body.creative_type, body.direction
    )


@router.post("/{execution_id}/edit-image", response_model=ExecutionRecord, dependencies=[Depends(rate_limit)])
async def edit_post_image(execution_id: str, body: ImageInstruction, container: AppContainer = Depends(get_container)):
    """Change the current picture as instructed with the provider's own edit endpoint.

    501 (with the reason) when the chosen image model cannot edit; the picture is never redrawn instead.
    """
    return await container.orchestrator.edit_image(execution_id, body.instruction, body.provider, body.model)


class DirectionRequest(BaseModel):
    creative_type: Literal["ad", "illustration", "infographic", "carousel"]


@router.post("/{execution_id}/approve-content", response_model=ExecutionRecord)
async def approve_post_content(execution_id: str, container: AppContainer = Depends(get_container)):
    """Step 5A: the user approved the written content; the image is made from it next."""
    return await container.orchestrator.approve_content(execution_id)


@router.post("/{execution_id}/creative-direction", dependencies=[Depends(rate_limit)])
async def suggest_creative_direction(execution_id: str, body: DirectionRequest, container: AppContainer = Depends(get_container)):
    """Step 5B: an editable visual direction for the chosen creative type, written from the post."""
    return {"direction": await container.orchestrator.suggest_direction(execution_id, body.creative_type)}


@router.post("/{execution_id}/remove-image", response_model=ExecutionRecord)
async def remove_post_image(execution_id: str, container: AppContainer = Depends(get_container)):
    """"No image": the post goes out without a picture. Earlier pictures stay in the image versions."""
    return await container.orchestrator.remove_image(execution_id)


@router.post("/{execution_id}/edit-content", response_model=ExecutionRecord, dependencies=[Depends(rate_limit)])
async def edit_post_content(execution_id: str, body: Instruction, container: AppContainer = Depends(get_container)):
    """Have the writer change the current post as instructed; everything else in it stays."""
    return await container.orchestrator.edit_content(execution_id, body.instruction)


@router.put("/{execution_id}/content", response_model=ExecutionRecord)
async def save_post_content(execution_id: str, body: ContentEdit, container: AppContainer = Depends(get_container)):
    """Save the user's own edit of one platform's post: caption, hashtags, title and call to action."""
    return await container.orchestrator.save_content(
        execution_id, body.platform, body.caption, body.hashtags, body.title, body.call_to_action, body.description
    )


@router.post("/{execution_id}/image-versions/{version_id}/restore", response_model=ExecutionRecord)
async def restore_post_image(execution_id: str, version_id: str, container: AppContainer = Depends(get_container)):
    """Go back to an earlier picture of this post."""
    return await container.orchestrator.restore_image(execution_id, version_id)


@router.post("/{execution_id}/content-versions/{version_id}/restore", response_model=ExecutionRecord)
async def restore_post_content(execution_id: str, version_id: str, container: AppContainer = Depends(get_container)):
    """Go back to an earlier text of this post."""
    return await container.orchestrator.restore_content(execution_id, version_id)


@router.post("/{execution_id}/image", response_model=ExecutionRecord, dependencies=[Depends(rate_limit)])
async def replace_post_image(
    execution_id: str, image: UploadFile = File(...), container: AppContainer = Depends(get_container)
):
    """Use the user's own picture instead (cropped to each platform's shape)."""
    filename = await _store_upload(image, container)
    return await container.orchestrator.replace_image(execution_id, filename)


class VideoRequest(BaseModel):
    aspect: Literal["16x9", "9x16", "1x1"] = "16x9"
    max_seconds: int = Field(default=5, ge=5, le=60)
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
    if not platform and not published_only:  # the common case: one page straight from the storage
        total = await container.history.count(schedule_id=schedule_id, status=status_filter)
        page = await container.history.list(schedule_id=schedule_id, status=status_filter, limit=limit, offset=offset)
        return PostListResponse(total=total, limit=limit, offset=offset, items=[PostSummary.from_record(r) for r in page])
    # filters on the publish results (per platform, published only) still need every post's results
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


@router.get("/search", response_model=list[PostSummary])
async def search_posts(
    q: str = Query(..., min_length=2, max_length=300, description="What to look for, in your own words"),
    limit: int = Query(20, ge=1, le=100),
    container: AppContainer = Depends(get_container),
):
    """Your posts that match ``q``, best first.

    With PostgreSQL: keyword search and meaning search (embeddings) together, so "time-saving tips"
    also finds a post about "working faster". Otherwise: posts whose topic, angle or text contain the words.
    """
    if container.semantic is not None:
        found = await container.semantic.search_posts(q, limit)
        records = [await container.history.get(eid) for eid, _ in found]
        return [PostSummary.from_record(r) for r in records if r is not None]
    words = [w for w in q.lower().split() if len(w) > 1]
    matches = []
    for record in await container.history.list(limit=10_000):
        text = " ".join(filter(None, (record.original_topic, record.content_angle, record.content_headline,
                                      record.generated_content))).lower()
        hits = sum(w in text for w in words)
        if hits:
            matches.append((hits, record))
    matches.sort(key=lambda m: (-m[0], -m[1].created_at.timestamp()))
    return [PostSummary.from_record(r) for _, r in matches[:limit]]


@router.get("/{post_id}", response_model=ExecutionRecord)
async def get_post(post_id: str, container: AppContainer = Depends(get_container)):
    return await container.history.require(post_id)
