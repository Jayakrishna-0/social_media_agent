"""Image generation provider and storage of generated images."""
from __future__ import annotations

import base64
import math
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

from app.config import Settings
from app.utils.logger import get_logger
from app.utils.media_handler import ImageInfo, fit_to_size, safe_download, save_image_bytes
from app.utils.retry_handler import AuthError, PermanentError, TransientError
from app.utils.token_usage import record_usage

log = get_logger(__name__)


class ImageProvider(ABC):
    name: str

    @abstractmethod
    async def generate(self, prompt: str) -> bytes:
        """Return encoded image bytes (PNG/JPEG/WEBP)."""


class OpenAIImageProvider(ImageProvider):
    name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str,
        size: str,
        base_url: Optional[str] = None,
        max_bytes: int = 20_000_000,
        quality: str = "auto",
    ):
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=180)
        self.model = model
        self.size = size
        self.max_bytes = max_bytes
        self.quality = quality
        self._fallback_size: Optional[str] = None  # set once the API rejects `size` for this model

    async def generate(self, prompt: str) -> bytes:
        import openai

        size = self._fallback_size or self.size
        try:
            result = await self._request(prompt, size)
        except openai.BadRequestError as exc:
            # Some models only accept fixed sizes (e.g. gpt-image-1-mini: 1024x1024, 1024x1536, 1536x1024).
            # Use the supported size closest in shape to IMAGE_SIZE, then fit the result back to IMAGE_SIZE.
            fallback = closest_size(self.size, supported_sizes(exc.message)) if _is_size_error(exc) else None
            if not fallback or fallback == size:
                raise PermanentError(f"Image generation rejected: {exc.message}") from exc
            log.warning("Image size %s is not supported by %s; generating %s and fitting it to %s",
                        self.size, self.model, fallback, self.size)
            self._fallback_size = fallback
            try:
                result = await self._request(prompt, fallback)
            except openai.BadRequestError as retry_exc:
                raise PermanentError(f"Image generation rejected: {retry_exc.message}") from retry_exc
        record_usage(f"Image API ({self.model})", getattr(result, "usage", None))
        if not result.data:
            raise PermanentError("Image API returned no image")
        item = result.data[0]
        if item.b64_json:
            data = base64.b64decode(item.b64_json)
        elif item.url:
            data = await safe_download(item.url, self.max_bytes)
        else:
            raise PermanentError("Image API returned neither image data nor URL")
        if self._fallback_size and self._fallback_size != self.size:
            width, height = parse_size(self.size)
            data = fit_to_size(data, width, height)
        return data

    async def _request(self, prompt: str, size: str):
        import openai

        kwargs = {"model": self.model, "prompt": prompt, "size": size, "n": 1}
        if self.model.startswith("dall-e"):
            kwargs["response_format"] = "b64_json"
        elif self.quality != "auto":  # gpt-image models: low | medium | high
            kwargs["quality"] = self.quality
        try:
            return await self._client.images.generate(**kwargs)
        except openai.AuthenticationError as exc:
            raise AuthError("Image API authentication failed") from exc
        except openai.BadRequestError:
            raise  # handled by generate(): an unsupported size gets one fallback attempt
        except (openai.PermissionDeniedError, openai.NotFoundError) as exc:
            raise PermanentError(f"Image generation rejected: {exc.message}") from exc
        except (openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError) as exc:
            raise TransientError(f"Image API: {exc.__class__.__name__}") from exc


_SIZE = re.compile(r"\b(\d{3,4})x(\d{3,4})\b")


def parse_size(size: str) -> tuple[int, int]:
    width, height = (int(v) for v in size.lower().split("x"))
    return width, height


def supported_sizes(message: str) -> list[str]:
    """Sizes listed in an API error such as "Supported sizes are 1024x1024, 1024x1536, 1536x1024, and auto."."""
    tail = message.split("upported", 1)[1] if "upported" in message else ""
    return [f"{w}x{h}" for w, h in _SIZE.findall(tail)]


def closest_size(requested: str, options: list[str]) -> Optional[str]:
    """The option closest in shape (aspect ratio) to the requested size, preferring the larger on a tie."""
    try:
        width, height = parse_size(requested)
    except ValueError:
        return None
    target = width / height
    best = None
    for option in options:
        w, h = parse_size(option)
        key = (abs(math.log((w / h) / target)), -(w * h))
        if best is None or key < best[0]:
            best = (key, option)
    return best[1] if best else None


def _is_size_error(exc) -> bool:
    return getattr(exc, "param", None) == "size" or "Invalid size" in str(getattr(exc, "message", ""))


def build_image_provider(settings: Settings) -> Optional[ImageProvider]:
    if settings.image_provider == "openai" and settings.openai_api_key:
        return OpenAIImageProvider(
            settings.openai_api_key.get_secret_value(),
            settings.image_model,
            settings.image_size,
            settings.openai_base_url,
            quality=settings.image_quality,
        )
    return None


def store_generated_image(data: bytes, directory: Path, max_bytes: int = 20_000_000) -> tuple[Path, ImageInfo]:
    return save_image_bytes(data, directory, max_bytes, prefix="gen_")
