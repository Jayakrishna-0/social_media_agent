"""Thin async wrapper around the Composio SDK (verified against composio==0.21.1).

Responsibilities: lazy initialization, tool-schema inspection, tool execution with error
classification and connected-account lookup. Connecting accounts is done by ``connect_apps.py``.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import copy
from dataclasses import dataclass, field
from typing import Any, Optional

from app.auth.context import PerUser, current_user
from app.config import Settings
from app.utils.logger import get_logger
from app.utils.retry_handler import AmbiguousError, AuthError, PermanentError, TransientError

log = get_logger(__name__)


class ComposioNotConfiguredError(PermanentError):
    pass


class ToolNotAvailableError(PermanentError):
    pass


@dataclass
class ToolSpec:
    slug: str
    toolkit: str
    description: str
    input_schema: dict[str, Any]
    version: Optional[str] = None
    raw_description_lower: str = field(init=False)

    def __post_init__(self) -> None:
        self.raw_description_lower = (self.description or "").lower()

    @property
    def properties(self) -> dict[str, Any]:
        return self.input_schema.get("properties", {}) or {}

    @property
    def required(self) -> list[str]:
        return list(self.input_schema.get("required", []) or [])


@dataclass
class AccountLookup:
    state: str  # CONNECTED | NOT_CONNECTED | AUTH_FAILED | ERROR | NOT_CONFIGURED
    account_id: Optional[str] = None
    error: Optional[str] = None
    # Whitelisted, non-secret identifiers found on the connected account (e.g. phone_number_id).
    fields: dict[str, str] = field(default_factory=dict)


# Only these keys are ever read from a connected account; tokens/credentials are never copied.
ACCOUNT_FIELD_KEYS = ("phone_number_id", "waba_id", "whatsapp_business_account_id", "business_account_id")


def safe_account_fields(account: Any) -> dict[str, str]:
    try:
        raw = account.model_dump() if hasattr(account, "model_dump") else dict(getattr(account, "__dict__", {}))
    except Exception:
        return {}
    found: dict[str, str] = {}
    for key in ACCOUNT_FIELD_KEYS:
        value = extract_first(raw, (key,))
        if value:
            found[key] = value
    return found


_AUTH_MARKERS = ("401", "403", "unauthorized", "forbidden", "invalid token", "expired", "revoked", "permission", "scope", "not authorized")
_RATE_MARKERS = ("429", "rate limit", "too many requests", "503", "service unavailable")
_AMBIGUOUS_MARKERS = ("timeout", "timed out", "500", "502", "504", "internal server error", "bad gateway", "gateway")


def classify_error_message(message: str, mutating: bool) -> type[Exception]:
    text = (message or "").lower()
    if any(m in text for m in _AUTH_MARKERS):
        return AuthError
    if any(m in text for m in _RATE_MARKERS):
        return TransientError
    if any(m in text for m in _AMBIGUOUS_MARKERS):
        return AmbiguousError if mutating else TransientError
    return PermanentError


def classify_exception(exc: BaseException, mutating: bool) -> Exception:
    """Map SDK / HTTP exceptions to retry semantics."""
    name = exc.__class__.__name__
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    msg = f"{name}: {exc}"
    if name == "ErrorUploadingFile":
        # Composio failed to stage our media in its own storage before calling the platform, so
        # nothing was posted and a retry is safe (its message mentions "permission", which is
        # not an account problem).
        return TransientError(msg)
    if name in {"AuthenticationError", "PermissionDeniedError", "ApiKeyError", "ApiKeyNotProvidedError"} or status in (401, 403):
        return AuthError(msg)
    if name == "RateLimitError" or status == 429:
        return TransientError(msg)
    if name == "APIConnectionError" and "timeout" not in str(exc).lower():
        return TransientError(msg)  # connection never established: safe to retry
    if name in {"APITimeoutError", "ComposioSDKTimeoutError", "TimeoutError", "ReadTimeout"} or isinstance(exc, asyncio.TimeoutError):
        return AmbiguousError(msg) if mutating else TransientError(msg)
    if isinstance(status, int) and status >= 500:
        return AmbiguousError(msg) if mutating else TransientError(msg)
    if isinstance(status, int) and 400 <= status < 500:
        return PermanentError(msg)
    return classify_error_message(msg, mutating)(msg)


MAX_RATE_LIMIT_RETRIES = 2
MAX_RETRY_AFTER_SECONDS = 10.0


def _retry_after(exc: BaseException) -> Optional[float]:
    """Seconds to wait when Composio answered 429 Too Many Requests, else None."""
    response = getattr(exc, "response", None)
    status = getattr(exc, "status_code", None) or getattr(response, "status_code", None)
    if status != 429 and exc.__class__.__name__ != "RateLimitError":
        return None
    try:
        value = float((getattr(response, "headers", None) or {}).get("Retry-After", 2))
    except (TypeError, ValueError):
        value = 2.0
    return max(0.5, min(value, MAX_RETRY_AFTER_SECONDS))


class ComposioClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._sdk: Any = None
        self._tool_cache: dict[str, ToolSpec] = {}
        self._auto_versions: dict[str, str] = {}  # toolkit -> version discovered from its schemas
        self._lock = asyncio.Lock()
        # One cap for every user: Composio's rate limit is per organization, not per user.
        self._limit = asyncio.Semaphore(max(1, settings.composio_max_concurrency))

    @property
    def configured(self) -> bool:
        key = self.settings.composio_api_key
        return key is not None and bool(key.get_secret_value().strip())

    @property
    def user_id(self) -> str:
        """Composio user id of the logged-in user. Raises when no user is set: never guess an account."""
        return current_user().composio_user_id

    async def _call(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Run a blocking SDK call in a thread, at most ``composio_max_concurrency`` at once.

        A 429 means Composio refused the request before doing anything, so it is retried after
        Retry-After (outside the concurrency slot, so waiting does not block other users).
        """
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            async with self._limit:
                try:
                    return await asyncio.to_thread(fn, *args, **kwargs)
                except Exception as exc:
                    wait = _retry_after(exc)
                    if wait is None or attempt == MAX_RATE_LIMIT_RETRIES:
                        raise
            log.warning("Composio rate limit hit; retrying in %.1fs", wait)
            await asyncio.sleep(wait)
        raise AssertionError("unreachable")

    def _get_sdk(self) -> Any:
        if not self.configured:
            raise ComposioNotConfiguredError("COMPOSIO_API_KEY is not set")
        if self._sdk is None:
            from composio import Composio

            kwargs: dict[str, Any] = {
                "api_key": self.settings.composio_api_key.get_secret_value(),
                "timeout": int(self.settings.composio_timeout_seconds),
                "allow_tracking": False,
                # Let Composio upload our local images for file_uploadable fields, but only from
                # the two media directories this app controls.
                "dangerously_allow_auto_upload_download_files": True,
                "file_upload_dirs": self._upload_dirs(),
                "file_download_dir": str((self.settings.data_dir / "composio_downloads").resolve()),
            }
            if self.settings.toolkit_versions:
                kwargs["toolkit_versions"] = self.settings.toolkit_versions
            self._sdk = Composio(**kwargs)
        return self._sdk

    def _upload_dirs(self) -> list[str]:
        # the only folders whose files may be uploaded: images, user uploads and rendered videos
        return [str(d.resolve()) for d in (self.settings.generated_images_dir, self.settings.upload_dir,
                                            self.settings.generated_videos_dir)]

    async def upload_file(self, path: Path, tool: str, toolkit: str) -> dict[str, str]:
        """Upload a local file to Composio's file store; returns the {name, mimetype, s3key} file object.

        Needed for file fields that take that object but are not flagged file_uploadable (so the SDK
        does not upload them itself), e.g. LINKEDIN_UPLOAD_VIDEO.file.
        """
        from composio.core.models._files import FileUploadable

        sdk = self._get_sdk()
        try:
            uploaded = await asyncio.wait_for(self._call(
                FileUploadable.from_path, client=sdk._client, file=str(path.resolve()), tool=tool, toolkit=toolkit,
                file_upload_allowlist=[Path(d) for d in self._upload_dirs()],
            ), timeout=self.settings.composio_timeout_seconds * 4)
        except Exception as exc:
            raise classify_exception(exc, mutating=False) from exc
        return {"name": uploaded.name, "mimetype": uploaded.mimetype, "s3key": uploaded.s3key}

    async def file_value(self, schema: dict[str, Any], path: Path, tool: str, toolkit: str) -> Optional[Any]:
        """Value for a file field: the local path where the SDK uploads it itself, else an uploaded
        {name, mimetype, s3key} object when the field takes one. None when the shape is unknown."""
        value = build_file_value(schema, str(path.resolve()))
        if value is not None:
            return value
        if "s3key" in (schema.get("properties") or {}):
            return await self.upload_file(path, tool, toolkit)
        return None

    def reset(self) -> None:
        self._sdk = None
        self._tool_cache.clear()
        self._auto_versions.clear()

    async def _version_kwargs(self, slug: str, toolkit: str) -> dict[str, Any]:
        """Which toolkit version to execute.

        A pin in COMPOSIO_TOOLKIT_VERSIONS wins (the SDK applies it). Otherwise the concrete version
        of the schema we inspected (e.g. ``20261101_00``) is used, and kept for the whole toolkit,
        so validated arguments always match the executed version and nothing has to be configured.
        """
        toolkit = toolkit.lower()
        if toolkit in self.settings.toolkit_versions:
            return {}
        version = self._auto_versions.get(toolkit)
        if version is None:
            spec = await self.get_tool(slug)
            if spec.version and spec.version.lower() != "latest":
                version = self._auto_versions[toolkit] = spec.version
                log.info("Using %s toolkit version %s (discovered from Composio)", toolkit, version)
        if version:
            return {"version": version}
        if self.settings.composio_allow_latest_toolkits:
            return {"dangerously_skip_version_check": True}
        raise PermanentError(
            f"Composio reported no concrete version for '{toolkit}'. Set COMPOSIO_TOOLKIT_VERSIONS "
            f"(e.g. {toolkit}:<version>) or COMPOSIO_ALLOW_LATEST_TOOLKITS=true."
        )

    # -- tool inspection -------------------------------------------------------
    async def get_tool(self, slug: str) -> ToolSpec:
        if slug in self._tool_cache:
            return self._tool_cache[slug]
        sdk = self._get_sdk()
        try:
            tool = await self._call(sdk.tools.get_raw_composio_tool_by_slug, slug)
        except Exception as exc:
            mapped = classify_exception(exc, mutating=False)
            if isinstance(mapped, (PermanentError,)) and not isinstance(mapped, AuthError):
                raise ToolNotAvailableError(f"Composio tool {slug} is not available: {exc}") from exc
            raise mapped from exc
        toolkit = getattr(getattr(tool, "toolkit", None), "slug", None) or slug.split("_", 1)[0].lower()
        spec = ToolSpec(
            slug=tool.slug,
            toolkit=str(toolkit).lower(),
            description=tool.description or "",
            input_schema=copy.deepcopy(tool.input_parameters or {}),
            version=getattr(tool, "version", None),
        )
        self._tool_cache[slug] = spec
        return spec

    async def list_toolkit_tools(self, toolkit: str, limit: int = 200) -> list[ToolSpec]:
        sdk = self._get_sdk()
        try:
            tools = await self._call(sdk.tools.get_raw_composio_tools, toolkits=[toolkit], limit=limit)
        except Exception as exc:
            raise classify_exception(exc, mutating=False) from exc
        specs = []
        for tool in tools:
            spec = ToolSpec(
                slug=tool.slug,
                toolkit=toolkit.lower(),
                description=tool.description or "",
                input_schema=copy.deepcopy(tool.input_parameters or {}),
                version=getattr(tool, "version", None),
            )
            self._tool_cache.setdefault(spec.slug, spec)
            specs.append(spec)
        return specs

    # -- execution ---------------------------------------------------------------
    async def execute(
        self,
        slug: str,
        arguments: dict[str, Any],
        *,
        toolkit: str,
        connected_account_id: Optional[str] = None,
        mutating: bool,
    ) -> dict[str, Any]:
        """Execute a tool. Returns ``data`` on confirmed success, raises a classified error otherwise."""
        sdk = self._get_sdk()
        kwargs: dict[str, Any] = {"arguments": arguments, "user_id": self.user_id}
        if connected_account_id:
            kwargs["connected_account_id"] = connected_account_id
        kwargs.update(await self._version_kwargs(slug, toolkit))
        try:
            response = await asyncio.wait_for(
                self._call(sdk.tools.execute, slug, **kwargs),
                timeout=self.settings.composio_timeout_seconds + 5,
            )
        except (TransientError, PermanentError, AmbiguousError):
            raise
        except Exception as exc:
            raise classify_exception(exc, mutating) from exc
        if not isinstance(response, dict):
            raise PermanentError(f"Unexpected response type from {slug}")
        if not response.get("successful"):
            message = str(response.get("error") or "Composio reported an unsuccessful execution")
            raise classify_error_message(message, mutating)(f"{slug}: {message}")
        data = response.get("data")
        return data if isinstance(data, dict) else {"value": data}

    # -- accounts ----------------------------------------------------------------
    async def lookup_account(self, toolkit: str, preferred_id: Optional[str] = None) -> AccountLookup:
        """Find the user's active connected account for a toolkit (newest wins) automatically.

        ``preferred_id`` is an optional pin (e.g. LINKEDIN_CONNECTED_ACCOUNT_ID); normally empty.
        """
        if not self.configured:
            return AccountLookup("NOT_CONFIGURED", error="COMPOSIO_API_KEY is not set")
        sdk = self._get_sdk()
        user_id = self.user_id  # outside the try: a missing user is a bug, not an "ERROR" state
        try:
            page = await self._call(
                sdk.connected_accounts.list, user_ids=[user_id], toolkit_slugs=[toolkit.lower()]
            )
        except Exception as exc:
            mapped = classify_exception(exc, mutating=False)
            state = "AUTH_FAILED" if isinstance(mapped, AuthError) else "ERROR"
            return AccountLookup(state, error=str(mapped))
        items = list(getattr(page, "items", []) or [])
        if preferred_id:
            items = [i for i in items if getattr(i, "id", None) == preferred_id]
            if not items:
                return AccountLookup("NOT_CONNECTED", error=f"Connected account {preferred_id} not found for {toolkit}")
        items.sort(key=lambda i: str(getattr(i, "created_at", "")), reverse=True)
        active = [i for i in items if str(getattr(i, "status", "")).upper() == "ACTIVE" and not getattr(i, "is_disabled", False)]
        if active:
            return AccountLookup("CONNECTED", account_id=active[0].id, fields=safe_account_fields(active[0]))
        if items:
            status = str(getattr(items[0], "status", "UNKNOWN"))
            reason = getattr(items[0], "status_reason", None)
            return AccountLookup("AUTH_FAILED", account_id=items[0].id, error=f"Account status {status}: {reason or ''}".strip())
        return AccountLookup("NOT_CONNECTED", error=f"No connected {toolkit} account for this user")

    # -- connecting / disconnecting (used by the web UI; connect_apps.py is the CLI equivalent) ----
    async def resolve_auth_config(self, toolkit: str, configured: Optional[str] = None) -> str:
        """Configured auth config id, else the newest existing one for the toolkit, else a new
        Composio-managed one. X has no managed login, so it needs an auth config made beforehand."""
        if configured:
            return configured
        sdk = self._get_sdk()
        toolkit = toolkit.lower()
        try:
            page = await self._call(sdk.auth_configs.list, toolkit_slug=toolkit)
            existing = list(getattr(page, "items", []) or [])
            if existing:
                return sorted(existing, key=lambda c: str(getattr(c, "created_at", "")), reverse=True)[0].id
            if toolkit in NO_MANAGED_AUTH:
                raise PermanentError(
                    f"{toolkit} has no Composio-managed login. Create its auth config with your own developer "
                    "app credentials in the Composio dashboard first, then connect again."
                )
            created = await self._call(sdk.auth_configs.create, toolkit, {"type": "use_composio_managed_auth"})
        except PermanentError:
            raise
        except Exception as exc:
            raise classify_exception(exc, mutating=False) from exc
        log.info("Created Composio-managed auth config %s for %s", created.id, toolkit)
        return created.id

    async def create_connect_link(self, toolkit: str, auth_config_id: Optional[str] = None,
                                  callback_url: Optional[str] = None) -> str:
        """Start a connection and return the authorization link the user must open."""
        sdk = self._get_sdk()
        user_id = self.user_id
        auth_config = await self.resolve_auth_config(toolkit, auth_config_id)
        try:
            request = await self._call(
                sdk.connected_accounts.link, user_id, auth_config,
                callback_url=callback_url, allow_multiple=True,  # also lets an expired account be replaced
            )
        except Exception as exc:
            raise classify_exception(exc, mutating=False) from exc
        redirect_url = getattr(request, "redirect_url", None)
        if not redirect_url:
            raise PermanentError(f"Composio returned no authorization link for {toolkit}")
        return redirect_url

    async def disconnect(self, toolkit: str) -> int:
        """Delete (and revoke) every connected account the user has for a toolkit. Returns how many."""
        sdk = self._get_sdk()
        user_id = self.user_id
        try:
            page = await self._call(
                sdk.connected_accounts.list, user_ids=[user_id], toolkit_slugs=[toolkit.lower()]
            )
            accounts = list(getattr(page, "items", []) or [])
            removed = 0
            for account in accounts:
                try:
                    await self._call(sdk.connected_accounts.delete, account.id, revoke_on_delete=True)
                    removed += 1
                except Exception as exc:
                    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
                    if status != 404 and exc.__class__.__name__ != "NotFoundError":
                        raise
                    # already gone (e.g. a second click while the first was running): that is the goal
        except Exception as exc:
            raise classify_exception(exc, mutating=True) from exc
        log.info("Disconnected %d %s account(s)", removed, toolkit)
        return removed


# Toolkits Composio has no managed OAuth for (the auth config must hold your own app credentials).
NO_MANAGED_AUTH = {"twitter"}


class AccountResolver:
    """Discovers and caches the active connected account for one toolkit, separately per user.

    Nothing has to be configured: the account the user connected (web UI, ``connect_apps.py`` or
    the Composio dashboard) is found automatically. Call ``reset`` after an auth failure so a
    re-connected account is picked up on the next attempt.

    ``pinned_id`` (<APP>_CONNECTED_ACCOUNT_ID in .env) applies to the owner account only.
    """

    def __init__(self, client: ComposioClient, toolkit: str, pinned_id: Optional[str] = None):
        self.client = client
        self.toolkit = toolkit
        self.pinned_id = pinned_id
        self._cached: PerUser[AccountLookup] = PerUser()
        self._locks: dict[str, asyncio.Lock] = {}

    async def get(self, refresh: bool = False) -> AccountLookup:
        user = current_user()
        async with self._locks.setdefault(user.composio_user_id, asyncio.Lock()):
            cached = self._cached.get()
            if cached is not None and not refresh:
                return cached
            pinned = self.pinned_id if user.uses_env_pins else None
            lookup = await self.client.lookup_account(self.toolkit, pinned)
            self._cached.set(lookup if lookup.state == "CONNECTED" else None)
            if lookup.state == "CONNECTED" and (cached is None or cached.account_id != lookup.account_id):
                log.info("Using %s connected account %s for %s", self.toolkit, lookup.account_id, user.scope_id)
            return lookup

    def reset(self) -> None:
        """Forget the current user's account (next use looks it up again)."""
        self._cached.reset()

    def unpin(self) -> None:
        """Stop using the .env pin (it only ever applies to the owner)."""
        if current_user().uses_env_pins:
            self.pinned_id = None


def not_connected_message(toolkit: str, lookup: AccountLookup) -> str:
    return f"{toolkit} is not connected in Composio ({lookup.state}: {lookup.error}). Run `python connect_apps.py {toolkit}`."


# ---------------------------------------------------------------------------
# JSON-schema helpers used by connectors to build arguments from live schemas
# ---------------------------------------------------------------------------
def is_file_uploadable(schema: dict[str, Any]) -> bool:
    return bool(schema.get("file_uploadable"))


def build_file_value(schema: dict[str, Any], local_path: str) -> Optional[Any]:
    """Build a value that places ``local_path`` at the schema's file_uploadable leaf.

    Returns None when the schema's shape cannot be satisfied with a single file, so callers
    can decide not to attach media instead of guessing a format.
    """
    if is_file_uploadable(schema):
        return local_path
    if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        inner = build_file_value(schema["items"], local_path)
        return [inner] if inner is not None else None
    if schema.get("type") == "object" or "properties" in schema:
        props = schema.get("properties", {}) or {}
        required = set(schema.get("required", []) or [])
        file_props = [name for name, sub in props.items() if build_file_value(sub, local_path) is not None]
        if len(file_props) != 1 or not required.issubset({file_props[0]}):
            return None
        return {file_props[0]: build_file_value(props[file_props[0]], local_path)}
    for key in ("anyOf", "oneOf"):
        for option in schema.get(key, []) or []:
            value = build_file_value(option, local_path)
            if value is not None:
                return value
    return None


def schema_mentions(schema: dict[str, Any], needle: str) -> bool:
    """True if a property's enum or description mentions ``needle`` (case-insensitive)."""
    needle = needle.lower()
    enum = [str(v).lower() for v in schema.get("enum", []) or []]
    return needle in enum or needle in str(schema.get("description", "")).lower()


def extract_first(data: Any, keys: tuple[str, ...]) -> Optional[str]:
    """Depth-first search for the first non-empty scalar under any of ``keys``."""
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, (str, int)) and str(value):
                return str(value)
        for value in data.values():
            found = extract_first(value, keys)
            if found:
                return found
    elif isinstance(data, list):
        for item in data:
            found = extract_first(item, keys)
            if found:
                return found
    return None
