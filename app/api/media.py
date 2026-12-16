"""Read-only access to generated and uploaded images and rendered videos (used by the web UI to preview posts)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import FileResponse

from app.auth.context import visible
from app.dependencies import AppContainer, get_container
from app.storage.base_storage import Collection
from app.storage.media_store import media_store, referenced_files
from app.utils.file_handler import UnsafePathError, resolve_media, safe_join

router = APIRouter(prefix="/api/media", tags=["media"])

_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
_VIDEO_TYPES = {".mp4": "video/mp4"}
_HEADERS = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}


async def _owns(container: AppContainer, key: str) -> bool:
    """A file is served only to the user whose post or schedule uses it.

    With the database each file records whose work made it: one lookup. Otherwise (JSON storage, or a
    file the database does not know) the user's posts and schedules are searched for its name.
    """
    recorded = await asyncio.to_thread(media_store().owner, key)
    if recorded is not None:
        return visible(recorded)
    filename = key.rsplit("/", 1)[-1]
    names: set[str] = set()
    for collection in (Collection.HISTORY, Collection.SCHEDULES):
        for raw in await container.storage.list(collection):
            if visible(raw):
                names |= referenced_files(raw)
                if filename in names:
                    return True
    return False


@router.get("/{folder}/{filename}")
async def get_media(
    folder: Literal["generated_images", "uploads", "generated_videos"], filename: str, container: AppContainer = Depends(get_container)
):
    """Serve one image from generated_images/ or uploads/, or one video from generated_videos/ (never anything outside them).

    An image whose file has expired (MEDIA_RETENTION_DAYS) is served as its small preview, marked with the
    header ``X-Media-Expired: true``.
    """
    settings = container.settings
    base = {"generated_images": settings.generated_images_dir, "uploads": settings.upload_dir, "generated_videos": settings.generated_videos_dir}[folder]
    types = _VIDEO_TYPES if folder == "generated_videos" else _IMAGE_TYPES
    try:
        safe_join(base, filename)  # reject bad names before anything else
    except UnsafePathError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Media not found")
    key = f"{folder}/{filename}"
    if types.get(Path(filename).suffix.lower()) is None or not await _owns(container, key):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Media not found")
    # ownership first: only the owner's request can copy a file out of the database
    path = await asyncio.to_thread(resolve_media, key, [base])
    if path.is_file():
        return FileResponse(path, media_type=types[path.suffix.lower()], headers=_HEADERS)
    preview = await asyncio.to_thread(media_store().preview, key)
    if preview is not None:
        return Response(preview, media_type="image/jpeg", headers=_HEADERS | {"X-Media-Expired": "true"})
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Media not found")
