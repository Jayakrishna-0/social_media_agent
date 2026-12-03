"""Image providers behind the common ImageProvider interface, and the registry that picks one per post.

OpenAI lives in image_tools.py. Here: Google Gemini, calling the Gemini API over HTTP. Every error names the provider, never contains an API key, and is one of:
AuthError (key rejected), TransientError (rate limit, timeout, provider outage), PermanentError (the request itself
was refused: credits, moderation, bad parameters).
"""
from __future__ import annotations

import base64
from typing import Any, Optional

import httpx

from app.config import Settings
from app.tools.image_tools import ImageProvider, OpenAIImageProvider
from app.utils.image_models import CATALOG, ImageChoiceError, closest_ratio, normalize_selection
from app.utils.logger import get_logger
from app.utils.retry_handler import AuthError, PermanentError, TransientError

log = get_logger(__name__)


# ---- shared HTTP behaviour ---------------------------------------------------
def _detail(resp: httpx.Response) -> str:
    """A short human reason from an error body (never headers, so a key cannot leak)."""
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200].strip()
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            body = error
        for key in ("message", "detail", "errors", "name"):
            value = body.get(key)
            if value:
                if isinstance(value, list):
                    value = "; ".join(str(v.get("msg", v)) if isinstance(v, dict) else str(v) for v in value)
                return str(value)[:300]
    return str(body)[:200]


class HttpImageProvider(ImageProvider):
    """Common request/response and error handling of the HTTP providers."""

    def __init__(self, api_key: str, model: str, base_url: str, timeout: float = 180.0):
        self._key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
                resp = await client.request(method, url, **kwargs)
        except httpx.TimeoutException as exc:
            raise TransientError(f"{self.display_name}: the request timed out after {self.timeout:.0f}s. Try again or choose another provider.") from exc
        except httpx.TransportError as exc:
            raise TransientError(f"{self.display_name}: could not reach the service ({exc.__class__.__name__})") from exc
        if resp.status_code >= 400:
            raise self._error(resp)
        return resp

    def _error(self, resp: httpx.Response) -> Exception:
        code, detail = resp.status_code, _detail(resp)
        who = self.display_name
        if code == 401 or (code == 403 and "moderation" not in detail.lower()):
            return AuthError(f"{who}: the API key was rejected ({detail or code}). Check the key in the server settings or choose another provider.")
        if code == 400 and "api key" in detail.lower():
            return AuthError(f"{who}: the API key was rejected. Check the key in the server settings or choose another provider.")
        if code == 402:
            return PermanentError(f"{who}: the account is out of credits. Add credits or choose another provider.")
        if code == 429:
            return TransientError(f"{who}: rate limit reached. Wait a moment and try again, or choose another provider.")
        if code in (408, 425) or code >= 500:
            return TransientError(f"{who}: the service is unavailable right now (HTTP {code}). Try again or choose another provider.")
        if code == 403:
            return PermanentError(f"{who} refused the request (content moderation): {detail}")
        if code == 413:
            return PermanentError(f"{who}: the image is too large for this service.")
        return PermanentError(f"{who} rejected the request (HTTP {code}): {detail}")

    def _json(self, resp: httpx.Response) -> dict:
        try:
            data = resp.json()
        except ValueError as exc:
            raise PermanentError(f"{self.display_name}: unexpected answer (not JSON)") from exc
        if not isinstance(data, dict):
            raise PermanentError(f"{self.display_name}: unexpected answer")
        return data

    def _decode(self, b64: str) -> bytes:
        try:
            data = base64.b64decode(b64, validate=False)
        except ValueError as exc:
            raise PermanentError(f"{self.display_name}: the image data could not be read") from exc
        if not data:
            raise PermanentError(f"{self.display_name}: returned an empty image")
        return data


# ---- Google Gemini -----------------------------------------------------------
_GEMINI_RATIOS = ["1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"]
_GEMINI_WIDE_RATIOS = [*_GEMINI_RATIOS, "1:4", "1:8", "4:1", "8:1"]  # Nano Banana 2.1 and 3.1 Flash Image


class GeminiImageProvider(HttpImageProvider):
    """Gemini image models through the Gemini API (Interactions endpoint); editing sends the picture with the instruction."""

    name = "gemini"
    label = "Google Gemini"
    supports_edit = True

    def supported_aspect_ratios(self) -> list[str]:
        return list(self.ratios_for(self.model))

    @staticmethod
    def ratios_for(model: str) -> list[str]:
        return _GEMINI_RATIOS if ("2.5" in model or "pro" in model) else _GEMINI_WIDE_RATIOS

    async def generate(self, prompt: str, size: Optional[str] = None) -> bytes:
        return await self._call(prompt, size)

    async def edit(self, image: bytes, instruction: str, size: Optional[str] = None) -> bytes:
        parts = [{"type": "text", "text": instruction},
                 {"type": "image", "mime_type": "image/png", "data": base64.b64encode(image).decode()}]
        return await self._call(parts, size)

    async def _call(self, payload: Any, size: Optional[str]) -> bytes:
        fmt: dict[str, Any] = {"type": "image"}
        if size:
            fmt["aspect_ratio"] = closest_ratio(size, self.supported_aspect_ratios())
        resp = await self._request(
            "POST", f"{self.base_url}/v1beta/interactions",
            headers={"x-goog-api-key": self._key, "Content-Type": "application/json"},
            json={"model": self.model, "input": payload, "response_format": fmt},
        )
        data = self._json(resp)
        found = (data.get("output_image") or {}).get("data")
        if not found:
            for step in data.get("steps") or []:
                if isinstance(step, dict) and step.get("type") == "model_output":
                    for block in step.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "image" and block.get("data"):
                            found = block["data"]
                            break
                if found:
                    break
        if not found:
            raise PermanentError(f"{self.display_name}: no image came back (the prompt may have been blocked or answered with text only)")
        return self._decode(found)


# ---- registry -------------------------------------------------------------------
class ImageProviderNotConfigured(ImageChoiceError):
    """The provider is known, but this server has no API key for it."""


class ImageProviderRegistry:
    """Builds the provider a post asks for (cached) and describes what the server offers.

    ``default`` is the provider used when a post chose nothing. ``overrides`` ({provider id: instance}) replace the
    built ones (tests and custom deployments).
    """

    def __init__(self, settings: Settings, default: Optional[ImageProvider] = None, overrides: Optional[dict[str, ImageProvider]] = None):
        self.settings = settings
        self.default = default
        self.overrides = dict(overrides or {})
        self._built: dict[tuple[str, str], ImageProvider] = {}

    # keys
    def _key(self, provider: str) -> Optional[str]:
        s = self.settings
        secret = {"openai": s.openai_api_key, "gemini": s.gemini_api_key}.get(provider)
        return secret.get_secret_value() if secret else None

    def is_configured(self, provider: str) -> bool:
        return provider in self.overrides or bool(self._key(provider)) or bool(self.default and self.default.name == provider)

    # building
    def build(self, provider: str, model: Optional[str] = None) -> ImageProvider:
        spec = CATALOG.get(provider)
        if spec is None:
            raise ImageChoiceError(f"Unknown image provider '{provider}'")
        model = model or spec.default_model
        if provider in self.overrides:
            return self.overrides[provider]
        if self.default and self.default.name == provider and (self.default.model == model or not model):
            return self.default
        key = self._key(provider)
        if not key:
            raise ImageProviderNotConfigured(
                f"{spec.label} is not set up on this server (add {spec.key_setting}). Choose another image model."
            )
        cached = self._built.get((provider, model))
        if cached:
            return cached
        s, timeout = self.settings, self.settings.image_timeout_seconds
        if provider == "openai":
            built: ImageProvider = OpenAIImageProvider(key, model, s.image_size, s.openai_base_url, quality=s.image_quality)
        else:
            built = GeminiImageProvider(key, model, s.gemini_image_base_url, timeout)
        self._built[(provider, model)] = built
        return built

    def configured_default(self) -> Optional[ImageProvider]:
        """The server's own choice (IMAGE_PROVIDER / IMAGE_MODEL), or None when it is off or has no key."""
        provider = self.settings.image_provider
        if provider == "none" or not self._key(provider):
            return None
        return self.build(provider, self.settings.image_model or None)

    def resolve(self, provider: Optional[str] = None, model: Optional[str] = None) -> Optional[ImageProvider]:
        """The provider for a post's choice (None, None = the default, which may be None = no image provider)."""
        provider, model = normalize_selection(provider, model)
        if provider is None:
            return self.default
        return self.build(provider, model)

    # description for the UI
    def describe(self) -> dict[str, Any]:
        default = self.default
        providers = []
        for spec in CATALOG.values():
            models = []
            for m in spec.models:
                ratios = _ratios(spec.id, m.id)
                models.append({"id": m.id, "label": m.label, "edit": m.edit, "note": m.note, "aspect_ratios": ratios,
                               "edit_note": "" if m.edit else spec.edit_note})
            providers.append({"id": spec.id, "label": spec.label, "configured": self.is_configured(spec.id),
                              "key_setting": spec.key_setting, "default_model": spec.default_model, "models": models})
        if default is not None and default.name not in CATALOG:  # an injected provider
            providers.append({"id": default.name, "label": default.display_name, "configured": True, "key_setting": "",
                              "default_model": default.model, "models": [{
                                  "id": default.model, "label": default.model or default.display_name, "edit": default.supports_image_editing(),
                                  "note": "", "aspect_ratios": default.supported_aspect_ratios(), "edit_note": ""}]})
        return {
            "default": {"provider": default.name, "model": default.model, "label": default.display_name,
                        "edit_supported": default.supports_image_editing()} if default else None,
            "providers": providers,
        }


def _ratios(provider: str, model: str) -> list[str]:
    if provider == "openai":
        return ["1:1", "4:5", "5:4", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9"] if model == "gpt-image-2" else ["1:1", "2:3", "3:2"]
    return GeminiImageProvider.ratios_for(model)
