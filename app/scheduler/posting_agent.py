"""The posting agent behind the Feed.

The user picks a brand, the media (image, video, both or text), the platforms and when each post
should go out; the agent makes one draft per time, rotating through the brand's content themes. Each
draft waits in the Feed (status AWAITING_APPROVAL, feed_state "new") where the user can edit its
text, regenerate the text or the image (with suggestions), then:

* Schedule -> feed_state "kept" with a time: published automatically at that time;
* Post now -> published at once;
* Skip     -> discarded, nothing is published.

``tick()`` runs every minute in the process that owns the scheduler and publishes scheduled drafts
whose time has come, as their own user and brand.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Awaitable, Callable, Optional

from app.auth.context import UserContext, as_user, owner_of
from app.schemas.brand_schema import BrandProfile, GenerateRequest
from app.schemas.input_schema import ContentPreferences, ImageMode, Platform, PostRequest
from app.schemas.post_schema import ExecutionRecord, ExecutionStatus, ExecutionType, FeedState, WorkflowTrigger, utcnow
from app.storage.base_storage import Collection
from app.storage.brand_store import BrandStore
from app.storage.history_manager import new_execution_id
from app.utils.logger import get_logger

if TYPE_CHECKING:
    from app.agents.orchestrator import OrchestratorAgent
    from app.auth.users import UserStore
    from app.storage.history_manager import HistoryManager

log = get_logger(__name__)

DEFAULT_PILLAR = "why customers choose us"
_WAITING = (ExecutionStatus.PENDING, ExecutionStatus.RUNNING, ExecutionStatus.AWAITING_APPROVAL)
MEDIA_LABELS = {"image": "an image", "video": "a video", "image_video": "an image and a video", "text": "text only"}


class AgentError(ValueError):
    pass


def keep_media(r: ExecutionRecord, media: Optional[str]) -> None:
    """Send only the part of a draft the Feed's "Make" choice shows: "image" (the post with its picture), "video",
    "text", or "image_video" / None (everything that was made). Repeats of a schedule make the same kind of post.
    The picture and video files stay on the post; only what is published changes."""
    p = r.pending_payloads
    if not media or media == "image_video" or p is None:
        return
    keep_image, keep_video = media == "image", media == "video"
    channels = [getattr(p, name) for name in ("linkedin", "whatsapp", "instagram", "twitter") if getattr(p, name, None)]
    if keep_image and not any(c.image_path for c in channels):
        raise AgentError("This draft has no picture to post. Choose Video or Text only above.")
    if keep_video and not any(c.video_path for c in channels):
        raise AgentError("This draft has no video to post. Choose Post or Text only above.")
    if media == "text" and p.instagram and Platform.INSTAGRAM.value not in p.rejected:
        raise AgentError("Instagram needs a picture or a video. Choose Post or Video above, or untick Instagram.")
    for c in channels:
        if not keep_image:
            c.image_path = None
        if not keep_video:
            c.video_path = None
    p.media_mix = "both"  # one kind of media is left, so nothing is split
    r.preferences = r.preferences.model_copy(update={
        "image_mode": r.preferences.image_mode if keep_image else ImageMode.NONE,
        "video_mode": "generate" if keep_video else "none",
        "media_mix": "both",
    })


def media_preferences(media: str, audience: Optional[str], video_seconds: int = 5, video_style: Optional[str] = None,
                      video_voice: Optional[str] = None, video_sfx: bool = False) -> ContentPreferences:
    """What to make for each draft: image, video (length, style, voice-over, sound effects), both, or text only."""
    base = dict(post_style="promotional", audience=(audience or "")[:200] or None, video_max_seconds=video_seconds,
                video_style=video_style, video_voice=video_voice, video_sfx=video_sfx)
    if media == "video":
        return ContentPreferences(**base, image_mode=ImageMode.NONE, video_mode="generate")
    if media == "image_video":
        return ContentPreferences(**base, image_mode=ImageMode.AUTO, video_mode="generate", media_mix="both")
    if media == "text":
        return ContentPreferences(**base, image_mode=ImageMode.NONE)
    return ContentPreferences(**base, image_mode=ImageMode.AUTO)


class PostingAgent:
    def __init__(
        self,
        orchestrator: "OrchestratorAgent",
        history: "HistoryManager",
        brands: BrandStore,
        users: "UserStore",
        run_task: Callable[[Awaitable, str], asyncio.Task],
        video_available: Callable[[], bool] = lambda: True,
        after_publish: Optional[Callable[[ExecutionRecord], Awaitable[object]]] = None,
    ):
        self.orchestrator = orchestrator
        self.history = history
        self.brands = brands
        self.users = users
        self.run_task = run_task
        self.video_available = video_available
        # Starts the repeating schedule a draft was waiting on (Feed "Repeat on a schedule").
        self.after_publish = after_publish
        self._making: set[str] = set()  # "<user>:<brand>" whose drafts are being made right now

    # ------------------------------------------------------------------ contexts
    async def _base(self, user_id: str) -> Optional[UserContext]:
        user = await self.users.get(user_id)
        return user.context() if user else None

    async def brand_context(self, user_id: str, brand_id: Optional[str]) -> Optional[UserContext]:
        """Act as this user's brand: its own Composio id and data (None when either is gone)."""
        base = await self._base(user_id)
        if base is None:
            return None
        if not brand_id:
            return base
        brand = await self.brands.get(brand_id, user_id=user_id)
        return BrandStore.context(base, brand) if brand else None

    @staticmethod
    def _key(ctx: UserContext) -> str:
        return f"{ctx.user_id}:{ctx.brand_id or ''}"

    def is_making(self, ctx: UserContext) -> bool:
        return self._key(ctx) in self._making

    # ------------------------------------------------------------------ making drafts
    async def generate(self, user: UserContext, body: GenerateRequest) -> tuple[UserContext, list[ExecutionRecord]]:
        """Register one draft per posting time (the Feed shows them at once) and make them in the background."""
        brand = await self.brands.get(body.brand_id, user_id=user.user_id)
        if brand is None:
            raise AgentError("Brand not found")
        if body.media == "text" and Platform.INSTAGRAM in body.platforms:
            raise AgentError("Instagram posts need an image or a video")
        if body.media in ("video", "image_video") and not self.video_available():
            raise AgentError("Video is turned off on this server (VIDEO_ENABLED=false)")
        now = utcnow()
        times = sorted({t if t.tzinfo else t.replace(tzinfo=timezone.utc) for t in body.post_times})
        if any(t < now + timedelta(minutes=1) for t in times):
            raise AgentError("Every posting time must be in the future")
        ctx = await self.brand_context(user.user_id, brand.brand_id)
        if ctx is None:
            raise AgentError("Brand not found")
        if self.is_making(ctx):
            raise AgentError("Posts are already being made for this brand; they will appear in your feed shortly")

        pillars = brand.content_pillars or [DEFAULT_PILLAR]
        prefs = media_preferences(body.media, brand.audience, body.video_seconds, body.video_style,
                                  body.video_voice, body.video_sfx)
        triggers = []
        for i, when in enumerate(times):
            pillar = pillars[(brand.pillar_cursor + i) % len(pillars)]
            request = PostRequest(topic=f"{brand.name}: {pillar}"[:300], platforms=list(body.platforms),
                                  preferences=prefs, require_approval=True)
            triggers.append(WorkflowTrigger(execution_id=new_execution_id(), execution_type=ExecutionType.AGENT,
                                            request=request, planned_for=when))
        with as_user(ctx):
            records = [await self.orchestrator.register(t) for t in triggers]
        await self.brands.advance_pillars(brand.brand_id, len(triggers))
        self._making.add(self._key(ctx))
        self.run_task(self._make_all(ctx, triggers), f"drafts-{ctx.user_id}-{brand.brand_id}")
        log.info("Making %d draft(s) with %s for brand %s", len(triggers), MEDIA_LABELS[body.media], brand.brand_id)
        return ctx, records

    async def _make_all(self, ctx: UserContext, triggers: list[WorkflowTrigger]) -> None:
        # A few at a time (FEED_PARALLEL_DRAFTS, default 2): most of a draft is waiting on the LLM and the image model,
        # so two together take little longer than one. Each draft reserves its own angle atomically.
        limit = asyncio.Semaphore(max(1, self.orchestrator.settings.feed_parallel_drafts))

        async def one(trigger: WorkflowTrigger) -> None:
            async with limit:
                await self.orchestrator.execute(trigger)

        try:
            with as_user(ctx):
                results = await asyncio.gather(*(one(t) for t in triggers), return_exceptions=True)
            for trigger, result in zip(triggers, results):
                if isinstance(result, BaseException):
                    log.error("Draft %s failed: %s", trigger.execution_id, result)
        finally:
            self._making.discard(self._key(ctx))

    # ------------------------------------------------------------------ feed actions (as the user)
    async def _agent_post(self, execution_id: str) -> ExecutionRecord:
        record = await self.history.require(execution_id)
        if record.execution_type != ExecutionType.AGENT:
            raise AgentError("This post is not from the Feed")
        return record

    async def schedule(self, execution_id: str, when: datetime, repeat: Optional[dict] = None,
                       media: Optional[str] = None) -> ExecutionRecord:
        """Approve the draft and publish it automatically at ``when``.

        ``repeat`` (from ``ScheduleManager.pending``) makes this draft the first post of a repeating
        schedule, started once the draft goes out; without it the draft is posted once.
        """
        await self._agent_post(execution_id)
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        if when < utcnow() + timedelta(minutes=1):
            raise AgentError("Pick a time in the future, or use Post now")

        def apply(r: ExecutionRecord) -> None:
            if r.status != ExecutionStatus.AWAITING_APPROVAL:
                raise AgentError("This post is not ready yet" if r.status in (ExecutionStatus.PENDING, ExecutionStatus.RUNNING)
                                 else f"This post is {r.status.value.lower().replace('_', ' ')}")
            keep_media(r, media)
            r.feed_state = FeedState.KEPT
            r.planned_for = when
            r.pending_schedule = repeat

        return await self.history.update(execution_id, apply)

    async def post_now(self, execution_id: str, repeat: Optional[dict] = None, media: Optional[str] = None) -> ExecutionRecord:
        """Publish the draft now. ``repeat`` starts a repeating schedule after it (see ``schedule``);
        without it, a repeat chosen earlier (e.g. a queued post sent out early) is kept."""
        await self._agent_post(execution_id)

        def apply(r: ExecutionRecord) -> None:
            if r.status != ExecutionStatus.AWAITING_APPROVAL:
                raise AgentError(f"This post is {r.status.value.lower().replace('_', ' ')}")
            keep_media(r, media)
            r.feed_state = FeedState.KEPT
            if repeat is not None:
                r.pending_schedule = repeat

        await self.history.update(execution_id, apply)
        return await self._published(await self.orchestrator.publish_approved(execution_id))

    async def _published(self, record: ExecutionRecord) -> ExecutionRecord:
        """After a draft goes out: start the repeating schedule it was waiting on, if any."""
        if record.pending_schedule and self.after_publish is not None:
            try:
                await self.after_publish(record)
            except Exception:  # the post is out; a schedule problem must not hide that
                log.exception("Post %s was published but its repeating schedule could not be started", record.execution_id)
            return await self.history.require(record.execution_id)
        return record

    async def skip(self, execution_id: str) -> ExecutionRecord:
        await self._agent_post(execution_id)
        await self.orchestrator.discard(execution_id)

        def apply(r: ExecutionRecord) -> None:
            r.feed_state = FeedState.SKIPPED

        return await self.history.update(execution_id, apply)

    async def unqueue(self, execution_id: str) -> ExecutionRecord:
        """Take a scheduled draft back into the Feed (it will not go out until scheduled again)."""
        await self._agent_post(execution_id)

        def apply(r: ExecutionRecord) -> None:
            if r.feed_state != FeedState.KEPT or r.status != ExecutionStatus.AWAITING_APPROVAL:
                raise AgentError("Only scheduled posts that have not gone out yet can be moved back")
            r.feed_state = FeedState.NEW
            r.pending_schedule = None  # choose once / repeat again when it is scheduled again

        return await self.history.update(execution_id, apply)

    async def feed(self) -> list[ExecutionRecord]:
        items = await self.history.agent_posts(FeedState.NEW.value, [s.value for s in _WAITING])
        return sorted(items, key=lambda r: r.planned_for or r.created_at)

    async def queued(self) -> list[ExecutionRecord]:
        items = await self.history.agent_posts(FeedState.KEPT.value, [s.value for s in _WAITING])
        return sorted(items, key=lambda r: r.planned_for or r.created_at)

    # ------------------------------------------------------------------ every minute (system task)
    async def tick(self, now: Optional[datetime] = None) -> None:
        try:
            await self._publish_due(now or datetime.now(timezone.utc))
        except Exception:
            log.exception("Publishing scheduled feed posts failed")

    async def _publish_due(self, now: datetime) -> None:
        # only the queued posts whose time has come (this runs every minute: never read every post)
        due = [(owner_of(raw), raw.get("brand_id"), raw["execution_id"])
               for raw in await self.history.storage.find(Collection.HISTORY, where={
                   "execution_type": ExecutionType.AGENT.value, "feed_state": FeedState.KEPT.value,
                   "status": ExecutionStatus.AWAITING_APPROVAL.value, "planned_for": ("<=", now)})]
        for user_id, brand_id, execution_id in due:
            ctx = await self.brand_context(user_id, brand_id)
            if ctx is None:
                log.warning("Scheduled post %s: its user or brand no longer exists", execution_id)
                continue
            with as_user(ctx):
                try:
                    log.info("Publishing scheduled feed post %s", execution_id)
                    await self._published(await self.orchestrator.publish_approved(execution_id))
                except Exception as exc:  # e.g. posted by a click a moment ago
                    log.warning("Scheduled post %s not published: %s", execution_id, exc)
