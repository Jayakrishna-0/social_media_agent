"""Read-only access to generated and uploaded images and rendered videos (used by the web UI to preview posts)."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse

from app.auth.context import visible
from app.dependencies import AppContainer, get_container
from app.storage.base_storage import Collection
from app.utils.file_handler import UnsafePathError, safe_join

router = APIRouter(prefix="/api/media", tags=["media"])

_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
_VIDEO_TYPES = {".mp4": "video/mp4"}
_MEDIA_FIELDS = {"image_path", "video_path", "uploaded_image", "path"}
_MEDIA_MAPS = {"image_variants", "variants"}
_MEDIA_LISTS = {"image_slides", "slides"}  # a carousel: [path, path, ...]


def _referenced(node: Any, names: set[str]) -> None:
    """Collect the file names in media fields of a stored record (at any depth)."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _MEDIA_FIELDS and isinstance(value, str) and value:
                names.add(value.replace("\\", "/").rsplit("/", 1)[-1])
            elif key in _MEDIA_MAPS and isinstance(value, dict):  # {platform: path}: the picture of each platform
                names.update(v.replace("\\", "/").rsplit("/", 1)[-1] for v in value.values() if isinstance(v, str) and v)
            elif key in _MEDIA_LISTS and isinstance(value, list):
                names.update(v.replace("\\", "/").rsplit("/", 1)[-1] for v in value if isinstance(v, str) and v)
            elif isinstance(value, (dict, list)):
                _referenced(value, names)
    elif isinstance(node, list):
        for item in node:
            _referenced(item, names)


async def _owns(container: AppContainer, filename: str) -> bool:
    """A file is served only to the user whose post or schedule uses it."""
    names: set[str] = set()
    for collection in (Collection.HISTORY, Collection.SCHEDULES):
        for raw in await container.storage.list(collection):
            if visible(raw):
                _referenced(raw, names)
                if filename in names:
                    return True
    return False


@router.get("/{folder}/{filename}")
async def get_media(
    folder: Literal["generated_images", "uploads", "generated_videos"], filename: str, container: AppContainer = Depends(get_container)
):
    """Serve one image from generated_images/ or uploads/, or one video from generated_videos/ (never anything outside them)."""
    settings = container.settings
    base = {"generated_images": settings.generated_images_dir, "uploads": settings.upload_dir, "generated_videos": settings.generated_videos_dir}[folder]
    types = _VIDEO_TYPES if folder == "generated_videos" else _IMAGE_TYPES
    try:
        path = safe_join(base, filename)
    except UnsafePathError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Media not found")
    media_type = types.get(path.suffix.lower())
    if media_type is None or not path.is_file() or not await _owns(container, filename):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Media not found")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})
