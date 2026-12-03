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


class ImageEditUnsupported(RuntimeError):
    """The configured image model cannot edit an existing picture (the API answers 501)."""


class ImageProvider(ABC):
    """What every image provider offers; the Image Generation Agent only talks to this interface.

    Implement ``generate`` (and ``edit`` when the provider has a native edit endpoint). The public names
    generate_image / edit_image / supports_image_editing / supported_aspect_ratios are the common contract.
    """

    name: str
    label: str = ""  # shown to people ("Google Gemini"); defaults to name
    model: str = ""
    supports_edit: bool = False

    @property
    def display_name(self) -> str:
        return self.label or self.name

    def supports_image_editing(self) -> bool:
        return bool(self.supports_edit)

    def supported_aspect_ratios(self) -> list[str]:
        """The shapes ("W:H") this model draws natively; other shapes are drawn at the closest one and fitted."""
        return []

    def edit_limitation(self) -> str:
        """Why this provider/model cannot edit a picture (said to the user instead of faking an edit)."""
        model = f" ({self.model})" if self.model else ""
        return (f"{self.display_name}{model} cannot edit pictures. Choose an image model that can edit pictures, "
                "or use Regenerate image to get a new picture.")

    async def generate_image(self, prompt: str, size: Optional[str] = None) -> bytes:
        return await self.generate(prompt, size)

    async def edit_image(self, image: bytes, instruction: str, size: Optional[str] = None) -> bytes:
        if not self.supports_image_editing():
            raise ImageEditUnsupported(self.edit_limitation())
        return await self.edit(image, instruction, size)

    async def edit(self, image: bytes, instruction: str, size: Optional[str] = None) -> bytes:
        """Return the image changed as instructed (same shape). Providers without editing leave this as is."""
        raise ImageEditUnsupported(self.edit_limitation())

    @abstractmethod
    async def generate(self, prompt: str, size: Optional[str] = None) -> bytes:
        """Return encoded image bytes (PNG/JPEG/WEBP), at ``size`` ("WIDTHxHEIGHT") when given."""


class OpenAIImageProvider(ImageProvider):
    name = "openai"
    label = "OpenAI"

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
        self._fallback_sizes: dict[str, str] = {}  # requested size -> size the API accepts for this model

    async def generate(self, prompt: str, size: Optional[str] = None) -> bytes:
        import openai

        target = size or self.size
        used = self._fallback_sizes.get(target, target)
        try:
            result = await self._request(prompt, used)
        except openai.BadRequestError as exc:
            # Some models only accept fixed sizes (e.g. gpt-image-1-mini: 1024x1024, 1024x1536, 1536x1024).
            # Use the supported size closest in shape to the requested one, then fit the result back to it.
            fallback = closest_size(target, supported_sizes(exc.message)) if _is_size_error(exc) else None
            if not fallback or fallback == used:
                raise PermanentError(f"Image generation rejected: {exc.message}") from exc
            log.warning("Image size %s is not supported by %s; generating %s and fitting it to %s",
                        target, self.model, fallback, target)
            self._fallback_sizes[target] = used = fallback
            try:
                result = await self._request(prompt, used)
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
        if used != target:
            width, height = parse_size(target)
            data = fit_to_size(data, width, height)
        return data

    @property
    def supports_edit(self) -> bool:  # the gpt-image models take a picture plus an instruction
        return self.model.startswith("gpt-image")

    def supported_aspect_ratios(self) -> list[str]:
        if self.model == "gpt-image-2":  # any shape up to 3:1 (sizes in multiples of 16)
            return ["1:1", "4:5", "5:4", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9"]
        return ["1:1", "2:3", "3:2"]  # fixed sizes: 1024x1024, 1024x1536, 1536x1024

    def edit_limitation(self) -> str:
        return (f"The image model '{self.model}' cannot edit pictures. "
                "Set the image model to a gpt-image model (or choose another provider) to enable Edit image.")

    async def edit(self, image: bytes, instruction: str, size: Optional[str] = None) -> bytes:
        import openai

        if not self.supports_edit:
            raise ImageEditUnsupported(
                f"The image model '{self.model}' cannot edit images. Set IMAGE_MODEL to a gpt-image model to enable Edit image."
            )
        kwargs = {"model": self.model, "prompt": instruction, "size": size or self.size, "n": 1,
                  "image": ("image.png", image, "image/png")}
        if self.quality != "auto":
            kwargs["quality"] = self.quality
        try:
            result = await self._client.images.edit(**kwargs)
        except openai.AuthenticationError as exc:
            raise AuthError("Image API authentication failed") from exc
        except (openai.BadRequestError, openai.PermissionDeniedError, openai.NotFoundError) as exc:
            raise PermanentError(f"Image edit rejected: {exc.message}") from exc
        except (openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError) as exc:
            raise TransientError(f"Image API: {exc.__class__.__name__}") from exc
        record_usage(f"Image API ({self.model})", getattr(result, "usage", None))
        if not result.data:
            raise PermanentError("Image API returned no image")
        item = result.data[0]
        if item.b64_json:
            return base64.b64decode(item.b64_json)
        if item.url:
            return await safe_download(item.url, self.max_bytes)
        raise PermanentError("Image API returned neither image data nor URL")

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
    """The provider the server is configured with (IMAGE_PROVIDER / IMAGE_MODEL); None when it has no key."""
    from app.tools.image_providers import ImageProviderRegistry

    return ImageProviderRegistry(settings).configured_default()


def store_generated_image(data: bytes, directory: Path, max_bytes: int = 20_000_000) -> tuple[Path, ImageInfo]:
    return save_image_bytes(data, directory, max_bytes, prefix="gen_")
