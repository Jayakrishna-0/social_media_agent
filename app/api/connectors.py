"""Connector status / connect / disconnect API for the logged-in user. Never returns tokens or secrets.

Each user connects their own accounts: ``POST /{platform}/connect`` returns an authorization link
for the user's own Composio user id, and every status check, post and disconnect uses that id.
"""
from __future__ import annotations

import asyncio
import re
import shutil
import time
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth.context import UserContext
from app.config import PROJECT_ROOT
from app.dependencies import AppContainer, connect_rate_limit, get_container, get_current_user
from app.integrations.base_connector import BaseConnector
from app.schemas.connector_schema import ConnectorState, ConnectorStatus
from app.schemas.input_schema import CHANNEL_PLATFORMS, Platform
from app.storage.base_storage import Collection
from app.storage.json_storage import to_record
from app.utils.logger import get_logger

router = APIRouter(prefix="/api/connectors", tags=["connectors"])
log = get_logger(__name__)
ENV_PATH = PROJECT_ROOT / ".env"

# Per connected-account owner (user, or brand): (time checked, statuses). Each check costs one Composio request per app, so the
# Connections page and the "waiting for approval" polling are served from here for a short while.
_status_cache: dict[str, tuple[float, list[ConnectorStatus]]] = {}
# One connect/disconnect per user and app at a time (a double click must not run twice).
_action_locks: dict[tuple[str, Platform], asyncio.Lock] = {}
_env_lock = asyncio.Lock()


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    callback_url: Optional[str] = Field(default=None, max_length=2000)  # page to return to after approval

    @field_validator("callback_url")
    @classmethod
    def _http_only(cls, value: Optional[str]) -> Optional[str]:
        if value and urlparse(value).scheme not in ("http", "https"):
            raise ValueError("callback_url must be an http(s) URL")
        return value or None


class ConnectResponse(BaseModel):
    platform: Platform
    redirect_url: Optional[str] = None  # open this to approve access; None when already connected (mock)
    status: Optional[ConnectorStatus] = None


def forget_cached_status(user_id: str) -> None:
    _status_cache.pop(user_id, None)


async def _check(platform: Platform, connector: BaseConnector) -> ConnectorStatus:
    try:
        return await connector.check_status()
    except Exception as exc:
        log.warning("Status check failed for %s: %s", platform.value, exc)
        return ConnectorStatus(platform=platform, mode=connector.mode, state=ConnectorState.ERROR, error=str(exc))


async def _statuses(container: AppContainer, user: UserContext, refresh: bool) -> list[ConnectorStatus]:
    cached = _status_cache.get(user.composio_user_id)
    ttl = container.settings.connector_status_cache_seconds
    if cached and not refresh and time.monotonic() - cached[0] < ttl:
        return cached[1]
    # every app at once: one slow platform does not hold up the others
    results = list(await asyncio.gather(*(_check(p, c) for p, c in container.connectors.items())))
    _status_cache[user.composio_user_id] = (time.monotonic(), results)
    return results


async def _save_status(container: AppContainer, user: UserContext, result: ConnectorStatus) -> None:
    """Keep the latest state after a connect/disconnect (not on every read, which would mean a disk write per view)."""
    record = to_record(result) | {"user_id": user.user_id, "brand_id": user.brand_id}
    await container.storage.upsert(Collection.CONNECTOR_STATUS, f"status:{user.scope_id}:{result.platform.value}", record)


def _connector(container: AppContainer, platform: Platform) -> BaseConnector:
    connector = container.connectors.get(platform)
    if connector is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No connector for {platform.value}")
    return connector


def _action_lock(user: UserContext, platform: Platform) -> asyncio.Lock:
    lock = _action_locks.setdefault((user.composio_user_id, platform), asyncio.Lock())
    if lock.locked():
        raise HTTPException(status.HTTP_409_CONFLICT, f"{platform.value} is already being connected or disconnected")
    return lock


async def _forget_env_pin(container: AppContainer, platform: Platform) -> None:
    """Owner only: blank <APP>_CONNECTED_ACCOUNT_ID in .env so a restart does not pin a removed account."""
    attr = f"{platform.value}_connected_account_id"
    if hasattr(container.settings, attr):
        try:
            setattr(container.settings, attr, None)
        except Exception:
            pass  # frozen settings: the connector already stopped using the pin
    async with _env_lock:  # two requests must not both rewrite .env
        if not ENV_PATH.exists():
            return
        key = attr.upper()
        pattern = re.compile(rf"^\s*(?:export\s+)?{key}\s*=\s*(\S.*)$")
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
        if not any(pattern.match(line) for line in lines):
            return
        shutil.copy2(ENV_PATH, ENV_PATH.with_name(".env.bak"))
        ENV_PATH.write_text("\n".join(f"{key}=" if pattern.match(line) else line for line in lines) + "\n", encoding="utf-8")
        log.info("Cleared %s in .env", key)


def _upstream_error(action: str, platform: Platform, exc: Exception) -> HTTPException:
    log.warning("%s failed for %s: %s", action, platform.value, exc)
    return HTTPException(status.HTTP_502_BAD_GATEWAY, f"Could not {action} {platform.value}: {exc}")


@router.get("/status", response_model=list[ConnectorStatus])
async def connector_status(refresh: bool = False, platform: Optional[Platform] = None,
                           user: UserContext = Depends(get_current_user),
                           container: AppContainer = Depends(get_container)):
    """The current user's connections. Cached briefly; ``refresh=true`` checks again now.

    ``platform`` checks only that app (one Composio request), e.g. while waiting for an approval.
    """
    if platform is None:
        return await _statuses(container, user, refresh)
    cached = _status_cache.get(user.composio_user_id)
    if cached and not refresh:
        hit = [s for s in cached[1] if s.platform == platform]
        if hit and time.monotonic() - cached[0] < container.settings.connector_status_cache_seconds:
            return hit
    result = await _check(platform, _connector(container, platform))
    if cached:  # keep the rest of the cached page, with this app up to date
        _status_cache[user.composio_user_id] = (cached[0], [result if s.platform == platform else s for s in cached[1]])
    return [result]


@router.post("/{platform}/connect", response_model=ConnectResponse, dependencies=[Depends(connect_rate_limit)])
async def connect_platform(platform: Platform, body: Optional[ConnectRequest] = None,
                           user: UserContext = Depends(get_current_user),
                           container: AppContainer = Depends(get_container)):
    connector = _connector(container, platform)
    async with _action_lock(user, platform):
        try:
            redirect_url = await connector.connect(body.callback_url if body else None)
        except Exception as exc:
            raise _upstream_error("connect", platform, exc) from exc
        if connector.mode != "mock" and user.uses_env_pins:
            await _forget_env_pin(container, platform)
        forget_cached_status(user.composio_user_id)
        current = None
        if not redirect_url:
            current = await _check(platform, connector)
            await _save_status(container, user, current)
    return ConnectResponse(platform=platform, redirect_url=redirect_url, status=current)


@router.post("/{platform}/disconnect", response_model=ConnectorStatus, dependencies=[Depends(connect_rate_limit)])
async def disconnect_platform(platform: Platform, user: UserContext = Depends(get_current_user),
                              container: AppContainer = Depends(get_container)):
    connector = _connector(container, platform)
    async with _action_lock(user, platform):
        try:
            await connector.disconnect()
        except Exception as exc:
            raise _upstream_error("disconnect", platform, exc) from exc
        if platform == Platform.WHATSAPP:
            # The saved groups belong to the old account; the next account's groups are found afresh.
            cleared = await container.group_manager.clear()
            log.info("Cleared %d saved WhatsApp group(s) of %s after disconnect", cleared, user.scope_id)
        elif platform in CHANNEL_PLATFORMS:
            # Same for Facebook Pages / Slack channels: they belong to the account that was removed.
            cleared = await container.destinations.clear(platform)
            log.info("Cleared %d saved %s place(s) of %s after disconnect", cleared, platform.value, user.scope_id)
        if connector.mode != "mock" and user.uses_env_pins:
            await _forget_env_pin(container, platform)
        forget_cached_status(user.composio_user_id)
        result = await _check(platform, connector)
        await _save_status(container, user, result)
    return result
