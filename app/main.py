"""FastAPI application factory.

Run (development, scheduler in-process):
    uvicorn app.main:app --host 127.0.0.1 --port 8000

Production: SCHEDULER_ENABLED=false for the API workers, plus one `python -m app.scheduler.scheduler`.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.agents.orchestrator import ApprovalError
from app.api import agent, auth, brand, channels, connectors, health, media, posts, schedules, topics, whatsapp
from app.auth.context import NoUserContextError
from app.config import Settings, get_settings
from app.dependencies import BRAND_HEADER, CSRF_HEADER, HTTP_422, AppContainer, build_container, get_current_user
from app.integrations.base_connector import UnsupportedOperationError
from app.integrations.whatsapp_group_manager import UnknownGroupError
from app.scheduler.schedule_manager import ScheduleNotFoundError, ScheduleValidationError
from app.storage.history_manager import ExecutionNotFoundError, TopicNotFoundError
from app.utils.logger import get_logger, setup_logging
from app.utils.retry_handler import AuthError, PermanentError, TransientError

log = get_logger(__name__)


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": message})


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ExecutionNotFoundError)
    async def _exec_nf(_: Request, exc: ExecutionNotFoundError):
        return _error(status.HTTP_404_NOT_FOUND, f"Execution {exc.args[0]} not found")

    @app.exception_handler(ScheduleNotFoundError)
    async def _sched_nf(_: Request, exc: ScheduleNotFoundError):
        return _error(status.HTTP_404_NOT_FOUND, str(exc.args[0]) if exc.args else "Schedule not found")

    @app.exception_handler(TopicNotFoundError)
    async def _topic_nf(_: Request, exc: TopicNotFoundError):
        return _error(status.HTTP_404_NOT_FOUND, f"Topic {exc.args[0]} not found")

    @app.exception_handler(UnknownGroupError)
    async def _group_nf(_: Request, exc: UnknownGroupError):
        return _error(status.HTTP_404_NOT_FOUND, str(exc.args[0]) if exc.args else "Unknown group")

    @app.exception_handler(ApprovalError)
    async def _approval(_: Request, exc: ApprovalError):
        return _error(status.HTTP_409_CONFLICT, str(exc))

    @app.exception_handler(ScheduleValidationError)
    async def _sched_invalid(_: Request, exc: ScheduleValidationError):
        return _error(HTTP_422, str(exc))

    @app.exception_handler(UnsupportedOperationError)
    async def _unsupported(_: Request, exc: UnsupportedOperationError):
        return _error(status.HTTP_501_NOT_IMPLEMENTED, str(exc))

    @app.exception_handler(AuthError)
    async def _auth(_: Request, exc: AuthError):
        log.warning("Upstream authentication error: %s", exc)
        return _error(status.HTTP_502_BAD_GATEWAY, "Upstream integration rejected the credentials")

    @app.exception_handler(PermanentError)
    async def _permanent(_: Request, exc: PermanentError):
        return _error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(TransientError)
    async def _transient(_: Request, exc: TransientError):
        log.warning("Upstream transient error: %s", exc)
        return _error(status.HTTP_503_SERVICE_UNAVAILABLE, "Upstream service temporarily unavailable")

    @app.exception_handler(NoUserContextError)
    async def _no_user(_: Request, exc: NoUserContextError):
        log.error("Operation ran without a user: %s", exc)
        return _error(status.HTTP_401_UNAUTHORIZED, "Please log in")

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        log.exception("Unhandled error")
        return _error(status.HTTP_500_INTERNAL_SERVER_ERROR, "Internal server error")


def create_app(settings: Optional[Settings] = None, container: Optional[AppContainer] = None) -> FastAPI:
    settings = settings or (container.settings if container else get_settings())
    settings.ensure_directories()
    # with PostgreSQL, warnings and errors go to the app_logs table (attached at startup), not to logs/
    setup_logging(settings.log_level, None if settings.uses_database else settings.log_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.container = container or build_container(settings)
        await app.state.container.startup(start_scheduler=settings.scheduler_enabled)
        log.info("Application started (connectors=%s, scheduler_enabled=%s)", settings.connector_mode, settings.scheduler_enabled)
        try:
            yield
        finally:
            await app.state.container.shutdown()

    app = FastAPI(
        title="AI Social Media Automation",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.environment != "production" else None,
        redoc_url=None,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["X-API-Key", "Content-Type", CSRF_HEADER, BRAND_HEADER],
            allow_credentials=True,
        )
    register_exception_handlers(app)
    secured = [Depends(get_current_user)]
    app.include_router(health.router)
    app.include_router(auth.router)
    for module in (posts, schedules, topics, whatsapp, channels, connectors, media, brand, agent):
        app.include_router(module.router, dependencies=secured)
    mount_ui(app)
    return app


# The front end is the React app in frontend/ (`npm run build` makes frontend/dist, which FastAPI serves).
UI_DIR = Path(__file__).resolve().parent.parent / "frontend" / "dist"
# The UI only loads its own files; images are shown from blob: URLs fetched with the API key.
_UI_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; "
        "media-src 'self' blob:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    # Always revalidate, so the browser never shows an old copy of the UI after an update.
    "Cache-Control": "no-cache",
}


class _NoCacheStaticFiles(StaticFiles):
    """Static files (app.js, styles.css) that the browser re-checks on every load."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def mount_ui(app: FastAPI) -> None:
    """Serve the React single-page app at / (built files; the login cookie or API key is used by the browser)."""
    index = UI_DIR / "index.html"
    if not index.is_file():
        return

    @app.get("/", include_in_schema=False)
    async def web_ui() -> FileResponse:
        return FileResponse(index, headers=_UI_HEADERS)

    # mounted last, so every /api route and /docs keep priority; serves /assets/..., /fonts, /theme-init.js
    app.mount("/", _NoCacheStaticFiles(directory=UI_DIR), name="ui")


def __getattr__(name: str):
    # Lazily build the module-level ASGI app so importing app.main in tests has no side effects.
    if name == "app":
        return create_app()
    raise AttributeError(name)
