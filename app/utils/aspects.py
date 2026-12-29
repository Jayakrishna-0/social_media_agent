"""The picture size each platform shows best, and the formats a user can pick instead.

One table (PLATFORM_IMAGE_CONFIG) feeds the image generator, the API (GET /api/posts/image-formats) and the
web UI. The platform keys are the app's Platform values ("twitter" is X; "x" is accepted as an alias).
"""
from __future__ import annotations

from typing import Iterable, Optional

DEFAULT_FORMAT = "default"

# Every channel defaults to the same 1080x1080 square, so one drawn picture serves all of them. The other shapes
# stay available; the image generator still draws only one picture and fits it to them (see image_generator).
SQUARE_SIZE = "1080x1080"

PLATFORM_IMAGE_CONFIG: dict[str, dict[str, dict]] = {
    "linkedin": {
        "default": {"width": 1080, "height": 1080, "ratio": "1:1", "label": "Square post"},
        "portrait": {"width": 1080, "height": 1350, "ratio": "4:5", "label": "Portrait post"},
    },
    "instagram": {
        "default": {"width": 1080, "height": 1080, "ratio": "1:1", "label": "Feed square"},
        "portrait": {"width": 1080, "height": 1350, "ratio": "4:5", "label": "Feed portrait"},
        "story": {"width": 1080, "height": 1920, "ratio": "9:16", "label": "Story / Reel"},
    },
    "whatsapp": {
        "default": {"width": 1080, "height": 1080, "ratio": "1:1", "label": "Chat image"},
        "status": {"width": 1080, "height": 1920, "ratio": "9:16", "label": "Status"},
    },
    "twitter": {
        "default": {"width": 1080, "height": 1080, "ratio": "1:1", "label": "Square post"},
        "landscape": {"width": 1600, "height": 900, "ratio": "16:9", "label": "Landscape post"},
    },
    "facebook": {
        "default": {"width": 1080, "height": 1080, "ratio": "1:1", "label": "Square post"},
        "portrait": {"width": 1080, "height": 1350, "ratio": "4:5", "label": "Portrait post"},
    },
    "slack": {
        "default": {"width": 1080, "height": 1080, "ratio": "1:1", "label": "Square image"},
    },
}
PLATFORM_ALIASES = {"x": "twitter"}
# Posts and schedules saved before square became the default stored "square"; it is the default now.
FORMAT_ALIASES = {"square": DEFAULT_FORMAT}


class UnknownImageFormatError(ValueError):
    """An unsupported platform or format (the API answers 422)."""


def normalize_platform(platform: str) -> str:
    key = PLATFORM_ALIASES.get(str(platform).lower().strip(), str(platform).lower().strip())
    if key not in PLATFORM_IMAGE_CONFIG:
        raise UnknownImageFormatError(
            f"Unsupported platform '{platform}'. Choose one of: {', '.join(PLATFORM_IMAGE_CONFIG)} (or x)"
        )
    return key


def resolve_format(platform: str, image_format: Optional[str] = None) -> dict:
    """The preset for a platform and format (default when none is given); raises UnknownImageFormatError."""
    key = normalize_platform(platform)
    name = (image_format or DEFAULT_FORMAT).lower().strip()
    name = FORMAT_ALIASES.get(name, name)
    formats = PLATFORM_IMAGE_CONFIG[key]
    if name not in formats:
        raise UnknownImageFormatError(
            f"{key} has no '{image_format}' image format. Choose one of: {', '.join(formats)}"
        )
    return {"platform": key, "format": name, **formats[name]}


def normalize_formats(formats: Optional[dict[str, str]]) -> dict[str, str]:
    """Validate {platform: format}; keys come back as platform values. Defaults are dropped (they are implied)."""
    clean: dict[str, str] = {}
    for platform, name in (formats or {}).items():
        preset = resolve_format(platform, name)
        if preset["format"] != DEFAULT_FORMAT:
            clean[preset["platform"]] = preset["format"]
    return clean


def sizes_for(platforms: Iterable[str], formats: Optional[dict[str, str]] = None) -> dict[str, str]:
    """{'linkedin': '1080x1350', ...}: the exact output size for each chosen platform and format."""
    formats = formats or {}
    out: dict[str, str] = {}
    for platform in platforms:
        try:
            preset = resolve_format(platform, formats.get(str(platform)))
        except UnknownImageFormatError:
            continue
        out[preset["platform"]] = f"{preset['width']}x{preset['height']}"
    return out


def base_size(sizes: Iterable[str]) -> Optional[str]:
    """The one size actually drawn for a post: the square when any channel uses it, otherwise the first channel's.

    Every other size is made from this picture by fitting it (whole, with a blurred fill), never by cropping.
    """
    sizes = list(dict.fromkeys(sizes))
    if not sizes:
        return None
    return SQUARE_SIZE if SQUARE_SIZE in sizes else sizes[0]


def native_size(width: int, height: int) -> str:
    """The size actually requested from the image model: the same shape, both sides a multiple of 16.

    Models reject sizes like 1080x1350; the result is then resized to the exact preset (media_handler.ensure_size).
    """
    snap = lambda v: max(16, round(v / 16) * 16)  # noqa: E731
    base, best = snap(width), None
    for w in range(max(16, base - 64), base + 65, 16):  # keep the shape as exact as the 16-pixel grid allows
        h = snap(w * height / width)
        error = abs((w / h) / (width / height) - 1)
        key = (error > 0.005, abs(w - width), error, -w)  # near-exact shapes first, then the closest size
        if best is None or key < best[0]:
            best = (key, w, h)
    return f"{best[1]}x{best[2]}"
