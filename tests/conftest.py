"""Shared fixtures: an app with mock connectors, a fake LLM and a throwaway data folder."""
from __future__ import annotations

import os
import sys
import types
import typing
import uuid
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.dependencies import build_container  # noqa: E402
from app.main import create_app  # noqa: E402

ADMIN_KEY = "admin-test-key"
CSRF = {"X-Requested-With": "fetch"}

# Set TEST_DATABASE_URL to run the whole suite on PostgreSQL (a database used only for tests: every
# table is emptied before each test). Unset: the JSON storage in a temporary folder.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip()


def reset_test_database() -> None:
    """Apply the migrations and empty every table (keeps the schema)."""
    import psycopg
    from psycopg.rows import dict_row

    from app.db.migrate import apply_migrations
    from app.db.pool import normalize_url

    with psycopg.connect(normalize_url(TEST_DATABASE_URL), row_factory=dict_row) as conn:
        apply_migrations(conn)
        tables = [r["tablename"] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'schema_migrations'")]
        if tables:
            conn.execute(f"TRUNCATE {', '.join(tables)} CASCADE")
        conn.commit()


def _fake_value(annotation: Any, name: str) -> Any:
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin in (typing.Union, types.UnionType):
        real = [a for a in args if a is not type(None)]
        return _fake_value(real[0], name) if real else None
    if origin is typing.Literal:
        return args[0]
    if origin in (list, set, tuple):
        return [_fake_value(args[0], name)] if args else []
    if origin is dict:
        return {}
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return fake_output(annotation)
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return list(annotation)[0].value
    if annotation is bool:
        return False
    if annotation is int:
        return 1
    if annotation is float:
        return 0.5
    # unique words, so freshness/duplicate checks never see two fake posts as the same
    return f"{name} {uuid.uuid4().hex[:10]} automated testing for busy teams"


def fake_output(schema: type[BaseModel]) -> dict:
    return {name: _fake_value(field.annotation, name) for name, field in schema.model_fields.items() if field.is_required()}


class FakeMailer:
    """Records the codes instead of emailing them."""

    def __init__(self):
        self.sent: list[tuple[str, str]] = []
        self.fail = False

    async def send_code(self, to: str, code: str, minutes: int, purpose: str = "verify") -> None:
        if self.fail:
            from app.auth.mailer import MailSendError
            raise MailSendError("The verification email could not be sent; try again in a moment")
        self.sent.append((to, code))

    def last_code(self, to: str) -> str:
        return next(code for addr, code in reversed(self.sent) if addr == to)


async def fake_runner(agent: str, prompt: str, schema: type[BaseModel], images) -> dict:
    return fake_output(schema)


def make_settings(tmp: Path, **overrides: Any) -> Settings:
    values = dict(
        environment="test",
        api_key=ADMIN_KEY,
        connector_mode="mock",
        composio_api_key=None,
        composio_user_id="owner-composio-id",
        scheduler_enabled=False,
        search_provider="none",
        data_dir=tmp / "data",
        upload_dir=tmp / "uploads",
        generated_images_dir=tmp / "generated_images",
        generated_videos_dir=tmp / "generated_videos",
        video_runs_dir=tmp / "video_runs",
        log_dir=tmp / "logs",
        retry_base_delay_seconds=0.0,
        retry_max_delay_seconds=0.0,
        session_secret="test-secret",
        rate_limit_per_minute=1000,
        database_url=TEST_DATABASE_URL or None,
        media_cache_dir=tmp / "media_cache",
        embeddings_enabled=False,  # no model download in tests; test_embeddings.py injects a fake embedder
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture(autouse=True)
def _fresh_module_state():
    """Rate-limit counters and the status cache live in module globals; start every test clean."""
    from app.api import connectors as connectors_api
    from app.dependencies import _rate_limiter

    _rate_limiter._hits.clear()
    connectors_api._status_cache.clear()
    connectors_api._action_locks.clear()
    if TEST_DATABASE_URL:
        reset_test_database()
    yield


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def container(settings: Settings):
    return build_container(settings, runner=fake_runner, image_provider=None, video_generator=None, mailer=FakeMailer())


@pytest.fixture
def client(settings: Settings, container):
    with TestClient(create_app(settings, container)) as c:
        yield c


def signup(client: TestClient, email: str, password: str = "password123") -> TestClient:
    """A separate browser (its own cookie jar) logged in as a new user."""
    browser = TestClient(client.app)
    # share the app's running event loop, so background work a request starts (agent posts) keeps running
    browser.portal = client.portal
    r = browser.post("/api/auth/signup", json={"email": email, "password": password}, headers=CSRF)
    assert r.status_code == 202, r.text
    code = client.app.state.container.mailer.last_code(email.strip().lower())
    r = browser.post("/api/auth/verify", json={"email": email, "code": code}, headers=CSRF)
    assert r.status_code == 200, r.text
    return browser


def create_post(browser: TestClient, topic: str = "Team productivity", platforms=("linkedin",), **form: Any) -> dict:
    data = {"topic": topic, "platforms": list(platforms),
            "preferences": '{"image_mode": "none", "include_hashtags": false}', **form}
    headers = dict(CSRF)
    r = browser.post("/api/posts/create", data=data, headers=headers)
    assert r.status_code in (200, 201, 202), r.text
    return r.json()


def stored_text(client: TestClient, container, collection) -> str:
    """Everything stored in a collection as text (works for the JSON files and PostgreSQL)."""
    import json

    return json.dumps(client.portal.call(container.storage.list, collection), default=str)


def admin_headers() -> dict:
    return {"X-API-Key": ADMIN_KEY}
