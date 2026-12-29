"""Composition root: builds every service once and exposes FastAPI dependencies."""
from __future__ import annotations

import asyncio
import hmac
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader

from app.agents.base import LLMRunner, build_model
from app.agents.brand_analyzer import BrandAnalyzerAgent
from app.agents.caption_generator import CaptionGeneratorAgent
from app.agents.content_writer import ContentWriterAgent
from app.agents.image_generator import ImageGeneratorAgent
from app.agents.orchestrator import OrchestratorAgent
from app.agents.post_formatter import PostFormatterAgent
from app.agents.poster_agent import PosterAgent
from app.agents.topic_selector import TopicSelectorAgent
from app.agents.video_generator import VideoGeneratorAgent
from app.agents.video_script_writer import VideoScriptWriterAgent
from app.agents.web_search_agent import WebSearchAgent
from app.auth.context import OWNER_USER_ID, UserContext, current_user_or_none, set_current_user
from app.auth.mailer import Mailer, SmtpMailer
from app.auth.users import SessionSigner, UserStore, load_session_secret
from app.config import Settings
from app.integrations.base_connector import BaseConnector, GroupCapableConnector
from app.integrations.composio_client import ComposioClient
from app.integrations.destination_manager import DestinationManager
from app.integrations.facebook_connector import FacebookConnector
from app.integrations.instagram_connector import InstagramConnector
from app.integrations.linkedin_connector import LinkedInConnector
from app.integrations.mock_connector import (
    MockFacebookConnector,
    MockInstagramConnector,
    MockLinkedInConnector,
    MockSlackConnector,
    MockTwitterConnector,
    MockWhatsAppConnector,
)
from app.integrations.slack_connector import SlackConnector
from app.integrations.twitter_connector import TwitterConnector
from app.integrations.whatsapp_connector import WhatsAppConnector
from app.integrations.whatsapp_group_manager import WhatsAppGroupManager
from app.scheduler.jobs import ScheduledJobRunner
from app.scheduler.posting_agent import PostingAgent
from app.scheduler.schedule_manager import ScheduleManager
from app.scheduler.scheduler import SchedulerService
from app.schemas.input_schema import Platform
from app.schemas.post_schema import ExecutionRecord, WorkflowTrigger
from app.storage.base_storage import BaseStorage
from app.storage.brand_store import BrandStore
from app.storage.history_manager import HistoryManager, TopicStore
from app.storage.json_storage import JsonStorage
from app.agents.idea_suggester import IdeaSuggesterAgent
from app.tools.image_tools import ImageProvider, build_image_provider
from app.tools.poster_tools import PublishingService
from app.tools.web_search_tools import SearchProvider, build_search_provider
from app.utils.logger import get_logger
from app.utils.retry_handler import RetryPolicy

log = get_logger(__name__)
_UNSET: Any = object()
HTTP_422 = 422  # Unprocessable Content (Starlette renamed the constant; the code is stable)


@dataclass
class AppContainer:
    settings: Settings
    storage: BaseStorage
    history: HistoryManager
    topics: TopicStore
    composio: ComposioClient
    connectors: dict[Platform, BaseConnector]
    group_manager: WhatsAppGroupManager
    destinations: DestinationManager  # Facebook Pages and Slack channels
    publishing: PublishingService
    orchestrator: OrchestratorAgent
    scheduler: SchedulerService
    schedules: ScheduleManager
    job_runner: ScheduledJobRunner
    users: UserStore
    sessions: SessionSigner
    mailer: Mailer
    brands: BrandStore
    brand_analyzer: BrandAnalyzerAgent
    posting_agent: Optional[PostingAgent] = None
    model: Any = None
    semantic: Any = None  # app/embeddings/semantic.SemanticIndex (PostgreSQL only)
    log_handler: Any = None  # app_logs writer (PostgreSQL only)
    background_tasks: set[asyncio.Task] = field(default_factory=set)

    async def startup(self, start_scheduler: bool) -> None:
        await self.storage.initialize()
        pool = getattr(self.storage, "pool", None)
        if pool is not None and self.log_handler is None:
            from app.utils.logger import attach_database_logging

            self.log_handler = attach_database_logging(pool)  # warnings and errors -> app_logs
        await self.users.ensure_owner()
        await self.history.mark_interrupted()
        if self.settings.uses_database:
            await self.clean_work_files()  # leftovers of runs cut off by the last shutdown
        if self.semantic is not None and self.semantic.enabled:
            # load the embedding model now, in the background: otherwise the first post after a start
            # waits for it (15 s to 2 min: PyTorch + the model) in its angle step
            self.run_task(asyncio.to_thread(self.semantic.embedder.encode, ["warm up"]), "embedding-model-warmup")
        # Connected accounts are discovered from Composio on demand; nothing to load here.
        if start_scheduler and self.scheduler.start():
            if self.settings.uses_database:
                self.scheduler.add_interval_job("system_work_files_cleanup", self.clean_work_files, 3600, "work files cleanup")
                await self.apply_retention()  # once now (catches up after downtime), then daily
                self.scheduler.add_interval_job("system_media_retention", self.apply_retention, 86_400, "media retention")
            await self.schedules.reconcile()  # restore saved schedules after restart
            self.scheduler.add_reconcile_job(self.schedules.reconcile)
            if self.posting_agent is not None:  # make tomorrow's posts each evening; publish kept posts on time
                self.scheduler.add_interval_job("system_posting_agent", self.posting_agent.tick, 60, "posting agent")
            if self.semantic is not None:  # embed anything the after-save refresh missed
                self.scheduler.add_interval_job("system_embedding_backfill", self.semantic.backfill, 300, "embedding backfill")

    async def clean_work_files(self) -> None:
        """Delete video work folders and media copies (outside the project) unused for a day."""
        from app.storage.work_files import prune_work_files

        try:
            await asyncio.to_thread(prune_work_files, self.settings, self.settings.work_files_max_age_hours)
        except Exception:
            log.exception("Work files cleanup failed")

    async def apply_retention(self) -> None:
        """Expire media unused for MEDIA_RETENTION_DAYS (the post stays) and prune old app_logs."""
        from app.storage.media_retention import expire_media, files_still_needed, prune_logs

        pool = getattr(self.storage, "pool", None)
        if pool is None:
            return
        try:
            needed = await files_still_needed(self.storage)
            s = self.settings
            await asyncio.to_thread(expire_media, pool, s, needed,
                                    [s.upload_dir, s.generated_images_dir, s.generated_videos_dir])
            await asyncio.to_thread(prune_logs, pool, s.app_logs_retention_days)
        except Exception:
            log.exception("Media retention failed")

    async def shutdown(self) -> None:
        await self.scheduler.shutdown(wait=False)
        for task in list(self.background_tasks):
            task.cancel()
        if self.background_tasks:
            await asyncio.gather(*self.background_tasks, return_exceptions=True)
        if self.semantic is not None:
            await self.semantic.close()  # let background embedding finish before the pool closes
        if self.log_handler is not None:
            from app.utils.logger import detach_database_logging

            await asyncio.to_thread(detach_database_logging, self.log_handler)
            self.log_handler = None
        close = getattr(self.storage, "close", None)
        if close is not None:
            await close()

    def run_task(self, coro: Awaitable[Any], name: str) -> asyncio.Task:
        """Run any long job (e.g. a video) without blocking the request; cancelled on shutdown."""

        async def run() -> Any:
            try:
                return await coro
            except Exception:
                log.exception("Background task %s failed", name)

        task = asyncio.create_task(run(), name=name)
        self.background_tasks.add(task)
        task.add_done_callback(self.background_tasks.discard)
        return task

    def run_in_background(
        self, trigger: WorkflowTrigger, then: Optional[Callable[[ExecutionRecord], Awaitable[Any]]] = None
    ) -> asyncio.Task:
        """Run a workflow without blocking the request; ``then`` is awaited with the finished record."""

        async def run() -> ExecutionRecord:
            record = await self.orchestrator.execute(trigger)
            if then is not None:
                try:
                    await then(record)
                except Exception:
                    log.exception("Follow-up for execution %s failed", trigger.execution_id)
            return record

        task = asyncio.create_task(run(), name=f"execution-{trigger.execution_id}")
        self.background_tasks.add(task)
        task.add_done_callback(self.background_tasks.discard)
        return task


def build_connectors(settings: Settings, composio: ComposioClient) -> dict[Platform, BaseConnector]:
    if settings.connector_mode == "mock":
        return {
            Platform.LINKEDIN: MockLinkedInConnector(),
            Platform.WHATSAPP: MockWhatsAppConnector(),
            Platform.INSTAGRAM: MockInstagramConnector(),
            Platform.TWITTER: MockTwitterConnector(),
            Platform.FACEBOOK: MockFacebookConnector(),
            Platform.SLACK: MockSlackConnector(),
        }
    return {
        Platform.LINKEDIN: LinkedInConnector(settings, composio),
        Platform.WHATSAPP: WhatsAppConnector(settings, composio),
        Platform.INSTAGRAM: InstagramConnector(settings, composio),
        Platform.TWITTER: TwitterConnector(settings, composio),
        Platform.FACEBOOK: FacebookConnector(settings, composio),
        Platform.SLACK: SlackConnector(settings, composio),
    }


def build_storage(settings: Settings) -> BaseStorage:
    """PostgreSQL when DATABASE_URL is set, else the JSON files in data/."""
    url = settings.database_url.get_secret_value().strip() if settings.database_url else ""
    if url:
        from app.storage.postgres_storage import PostgresStorage

        return PostgresStorage(url, pool_size=settings.database_pool_size)
    return JsonStorage(settings.data_dir)


def build_semantic(settings: Settings, storage: BaseStorage, embedder: Any = _UNSET):
    """Meaning-based checks and search: PostgreSQL only (pgvector). None: word matching only."""
    pool = getattr(storage, "pool", None)
    if pool is None:
        return None
    from app.embeddings.embedder import build_embedder
    from app.embeddings.semantic import SemanticIndex

    if embedder is _UNSET:
        token = settings.hf_token.get_secret_value().strip() if settings.hf_token else None
        embedder = build_embedder(settings.embedding_model, settings.embeddings_enabled, token)
    if embedder is None:
        return None
    return SemanticIndex(pool, embedder, angle_threshold=settings.embedding_angle_threshold,
                         content_threshold=settings.embedding_content_threshold,
                         idea_threshold=settings.embedding_idea_threshold)


def configure_media(settings: Settings, storage: BaseStorage) -> None:
    """Pick the media store. With PostgreSQL the files live in media_files and the media folders
    become a cache outside the project (see app/storage/media_store.py)."""
    from app.storage.media_store import LocalMediaStore, PostgresMediaStore, default_cache_dir, set_media_store

    pool = getattr(storage, "pool", None)
    if pool is None:
        set_media_store(LocalMediaStore())
        return
    cache = settings.media_cache_dir or default_cache_dir()
    settings.upload_dir = cache / "uploads"
    settings.generated_images_dir = cache / "generated_images"
    settings.generated_videos_dir = cache / "generated_videos"
    settings.video_runs_dir = cache / "video_runs"
    set_media_store(PostgresMediaStore(pool))


def build_container(
    settings: Settings,
    *,
    runner: Optional[LLMRunner] = None,
    connectors: Optional[dict[Platform, BaseConnector]] = None,
    search_provider: Optional[SearchProvider] = _UNSET,
    image_provider: Optional[ImageProvider] = _UNSET,
    video_generator: Optional[VideoGeneratorAgent] = _UNSET,
    mailer: Optional[Mailer] = None,
    embedder: Any = _UNSET,
) -> AppContainer:
    storage = build_storage(settings)
    configure_media(settings, storage)
    settings.ensure_directories()
    semantic = build_semantic(settings, storage, embedder)
    history = HistoryManager(storage, semantic)
    topics = TopicStore(storage)
    brands = BrandStore(storage)
    composio = ComposioClient(settings)
    connectors = connectors or build_connectors(settings, composio)
    whatsapp = connectors.get(Platform.WHATSAPP)
    if not isinstance(whatsapp, GroupCapableConnector):
        raise RuntimeError("WhatsApp connector must support the group interface")
    group_manager = WhatsAppGroupManager(storage, whatsapp)
    destinations = DestinationManager(storage, connectors)
    policy = RetryPolicy(settings.retry_max_attempts, settings.retry_base_delay_seconds, settings.retry_max_delay_seconds)
    publishing = PublishingService(
        connectors, history, group_manager, policy,
        [settings.generated_images_dir, settings.upload_dir, settings.generated_videos_dir],
        destinations=destinations,
    )

    model = None if runner is not None else build_model(settings)
    common = {"model": model, "runner": runner}
    search = build_search_provider(settings) if search_provider is _UNSET else search_provider
    images = build_image_provider(settings) if image_provider is _UNSET else image_provider

    orchestrator = OrchestratorAgent(
        settings,
        **common,
        history=history,
        topics=topics,
        group_manager=group_manager,
        destinations=destinations,
        topic_selector=TopicSelectorAgent(settings, **common),
        web_search=WebSearchAgent(settings, provider=search, **common),
        content_writer=ContentWriterAgent(settings, **common),
        image_generator=ImageGeneratorAgent(settings, provider=images, **common),
        caption_generator=CaptionGeneratorAgent(settings, **common),
        post_formatter=PostFormatterAgent(settings, **common),
        poster=PosterAgent(settings, publishing=publishing, **common),
        video_generator=(VideoGeneratorAgent(settings, script_writer=VideoScriptWriterAgent(settings, **common))
                         if video_generator is _UNSET else video_generator),
        brands=brands,
        idea_suggester=IdeaSuggesterAgent(settings, **common),
    )
    scheduler = SchedulerService(settings)
    schedules = ScheduleManager(settings, storage, history, scheduler, group_manager, destinations)
    session_secret = load_session_secret(settings)
    users = UserStore(storage, settings, session_secret)
    job_runner = ScheduledJobRunner(settings, orchestrator, schedules, users, brands)
    schedules.runner = job_runner
    container = AppContainer(
        settings=settings,
        storage=storage,
        history=history,
        topics=topics,
        composio=composio,
        connectors=connectors,
        group_manager=group_manager,
        destinations=destinations,
        publishing=publishing,
        orchestrator=orchestrator,
        scheduler=scheduler,
        schedules=schedules,
        job_runner=job_runner,
        users=users,
        sessions=SessionSigner(session_secret, settings.session_ttl_hours * 3600),
        mailer=mailer or SmtpMailer(settings),
        brands=brands,
        brand_analyzer=BrandAnalyzerAgent(settings, **common),
        model=model,
        semantic=semantic,
    )
    orchestrator.semantic = semantic
    container.posting_agent = PostingAgent(
        orchestrator, history, brands, users, container.run_task,
        video_available=lambda: orchestrator.video_generator is not None and settings.video_enabled,
        after_publish=schedules.start_pending,
    )
    return container


# ---------------------------------------------------------------------------
# FastAPI dependencies
# ---------------------------------------------------------------------------
def get_container(request: Request) -> AppContainer:
    return request.app.state.container


_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
SESSION_COOKIE = "sps_session"
# Browsers cannot add this header to a cross-site form post without a CORS preflight, so requiring it
# on state-changing cookie requests blocks cross-site request forgery.
CSRF_HEADER = "X-Requested-With"
BRAND_HEADER = "X-Brand-Id"  # which of the user's brands this request is for (the brand switcher)
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _owner_context(container: "AppContainer") -> UserContext:
    return UserContext(user_id=OWNER_USER_ID, composio_user_id=container.settings.composio_user_id)


async def session_user(request: Request, container: "AppContainer") -> Optional[UserContext]:
    """The user of a valid login cookie, else None."""
    token = request.cookies.get(SESSION_COOKIE)
    parsed = container.sessions.read(token) if token else None
    if parsed is None:
        return None
    user = await container.users.get(parsed[0])
    if user is None or user.session_version != parsed[1] or user.email is None:
        return None
    if container.settings.require_email_verification and not user.email_verified:
        return None
    return user.context()


async def get_current_user(
    request: Request,
    api_key: Optional[str] = Depends(_api_key_header),
    container: AppContainer = Depends(get_container),
) -> UserContext:
    """Authenticate the request (login cookie, or X-API-Key as the owner) and make it the current user.

    Async on purpose: the user is stored in a context variable, which only reaches the endpoint
    (and the background work it starts) when set in the request's own task.
    """
    expected = container.settings.api_key
    if api_key:
        if expected is None or not hmac.compare_digest(api_key.encode(), expected.get_secret_value().encode()):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid API key")
        user = _owner_context(container)
    else:
        user = await session_user(request, container)
        if user is not None and request.method not in _SAFE_METHODS and not request.headers.get(CSRF_HEADER):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing {CSRF_HEADER} header")
        if user is None:
            if expected is None and container.settings.allow_insecure_no_auth:
                user = _owner_context(container)
            else:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please log in")
    brand_id = (request.headers.get(BRAND_HEADER) or "").strip()
    if brand_id:
        brand = await container.brands.get(brand_id, user_id=user.user_id)
        if brand is None:  # not this user's brand (or deleted): never fall back to another one
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Brand not found")
        user = BrandStore.context(user, brand)
    set_current_user(user)
    request.state.user = user
    return user


# Kept for imports elsewhere: authentication now means "a logged-in user (or the API key)".
require_api_key = get_current_user


class RateLimiter:
    """Sliding-window limiter per client and route (in-memory, single instance)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window: float = 60.0) -> bool:
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True


_rate_limiter = RateLimiter()


def _rate_key(request: Request) -> str:
    """Per user when logged in (users behind one office IP do not share a budget), else per IP."""
    user = current_user_or_none()
    if user is not None:
        return f"user:{user.user_id}"
    return f"ip:{request.client.host if request.client else 'unknown'}"


async def rate_limit(request: Request, container: AppContainer = Depends(get_container)) -> None:
    key = f"{_rate_key(request)}:{request.method}:{request.url.path}"
    if not _rate_limiter.check(key, container.settings.rate_limit_per_minute):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Rate limit exceeded")


async def connect_rate_limit(request: Request, container: AppContainer = Depends(get_container)) -> None:
    """Connect/disconnect: a per-user budget shared by every platform."""
    if not _rate_limiter.check(f"{_rate_key(request)}:connect", container.settings.connect_actions_per_minute):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many connect/disconnect requests; wait a minute")


async def login_rate_limit(request: Request, container: AppContainer = Depends(get_container)) -> None:
    ip = request.client.host if request.client else "unknown"
    if not _rate_limiter.check(f"ip:{ip}:login", container.settings.login_attempts_per_minute):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts; wait a minute and try again")
