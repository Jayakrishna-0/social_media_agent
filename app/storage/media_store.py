"""Where image, video and upload files live.

Records refer to a file by its key, "<folder>/<filename>" (generated_images/gen_x.png,
uploads/up_x.png, generated_videos/exe_x_16x9.mp4). Image tools, ffmpeg and the platform uploads
need a real file, so the app always works on a path inside one of the media folders:

* LocalMediaStore (JSON storage): the media folders are the project's folders and hold the files.
* PostgresMediaStore (DATABASE_URL): the bytes are kept in media_files. The media folders are a
  cache in the system temp folder (outside the project): a file is saved to the database when it
  gets its key, and copied back into the cache whenever a path is needed and the copy is missing.
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import tempfile
from pathlib import Path
from typing import Any, Optional

from app.utils.logger import get_logger

log = get_logger(__name__)

MEDIA_FOLDERS = ("generated_images", "uploads", "generated_videos")
_KINDS = {"generated_images": "image", "uploads": "upload", "generated_videos": "video"}


class MediaUnavailableError(FileNotFoundError):
    pass


_MEDIA_FIELDS = {"image_path", "video_path", "uploaded_image", "path"}
_MEDIA_MAPS = {"image_variants", "variants"}  # {platform: path}
_MEDIA_LISTS = {"image_slides", "slides"}  # a carousel: [path, path, ...]


def referenced_files(node: Any) -> set[str]:
    """The file names a stored record (post or schedule) points to, at any depth."""
    names: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in _MEDIA_FIELDS and isinstance(item, str) and item:
                    names.add(item.replace("\\", "/").rsplit("/", 1)[-1])
                elif key in _MEDIA_MAPS and isinstance(item, dict):
                    names.update(v.replace("\\", "/").rsplit("/", 1)[-1] for v in item.values() if isinstance(v, str) and v)
                elif key in _MEDIA_LISTS and isinstance(item, list):
                    names.update(v.replace("\\", "/").rsplit("/", 1)[-1] for v in item if isinstance(v, str) and v)
                elif isinstance(item, (dict, list)):
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(node)
    return names


class MediaStore:
    """Local files: nothing to save or fetch, the folder is the store."""

    def save(self, path: Path, key: str) -> None:
        """Keep the file at ``path`` under ``key`` (called once it is final)."""

    def fetch(self, key: str, path: Path) -> bool:
        """Put the file stored under ``key`` at ``path``. False when it is not stored."""
        return path.is_file()

    def exists(self, key: str) -> bool:
        return False

    def preview(self, key: str) -> Optional[bytes]:
        """The small JPEG kept for a file whose bytes expired, if any."""
        return None

    def owner(self, key: str) -> Optional[dict]:
        """{"user_id", "brand_id"} of whoever's work made the file (None: not recorded here)."""
        return None


LocalMediaStore = MediaStore


def _mime(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def _dimensions(data: bytes, mime: str) -> tuple[Optional[int], Optional[int]]:
    if not mime.startswith("image/"):
        return None, None
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:
            return img.width, img.height
    except Exception:
        return None, None


class PostgresMediaStore(MediaStore):
    def __init__(self, pool):
        self.pool = pool

    def exists(self, key: str) -> bool:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT 1 FROM media_files WHERE storage_key = %s", (key,)).fetchone()
            conn.commit()
        return row is not None

    def save(self, path: Path, key: str) -> None:
        """Store the file; a file written again under the same name (a re-made video) replaces the old bytes."""
        from app.auth.context import current_user_or_none

        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        mime = _mime(path)
        width, height = _dimensions(data, mime)
        user = current_user_or_none()
        folder = key.split("/", 1)[0]
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO media_files (storage_key, kind, mime_type, size_bytes, width, height, sha256, user_id, "
                "brand_id, data) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (storage_key) DO UPDATE SET data = EXCLUDED.data, sha256 = EXCLUDED.sha256, "
                "size_bytes = EXCLUDED.size_bytes, mime_type = EXCLUDED.mime_type, width = EXCLUDED.width, "
                "height = EXCLUDED.height, status = 'active', expired_at = NULL, last_used_at = now(), created_at = now() "
                "WHERE media_files.sha256 IS DISTINCT FROM EXCLUDED.sha256 OR media_files.data IS NULL",
                (key, _KINDS.get(folder, "image"), mime, len(data), width, height, sha,
                 user.user_id if user else None, user.brand_id if user else None, data),
            )
            conn.commit()
        log.debug("Saved %s to the database (%d bytes)", key, len(data))

    def owner(self, key: str) -> Optional[dict]:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT user_id, brand_id FROM media_files WHERE storage_key = %s", (key,)).fetchone()
            conn.commit()
        return dict(row) if row else None

    def preview(self, key: str) -> Optional[bytes]:
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT t.data FROM media_files m JOIN media_files t ON t.media_id = m.thumbnail_media_id "
                "WHERE m.storage_key = %s AND t.data IS NOT NULL", (key,)).fetchone()
            conn.commit()
        return bytes(row["data"]) if row else None

    def fetch(self, key: str, path: Path) -> bool:
        if path.is_file():
            return True
        with self.pool.connection() as conn:
            row = conn.execute("SELECT data FROM media_files WHERE storage_key = %s AND data IS NOT NULL", (key,)).fetchone()
            if row is not None:
                conn.execute("UPDATE media_files SET last_used_at = now() WHERE storage_key = %s", (key,))
            conn.commit()
        if row is None:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".fetch-", dir=path.parent)
        with os.fdopen(fd, "wb") as fh:
            fh.write(row["data"])
        os.replace(tmp, path)
        return True


# The store of the running app (set by dependencies.build_container).
_store: MediaStore = LocalMediaStore()


def set_media_store(store: MediaStore) -> None:
    global _store
    _store = store


def media_store() -> MediaStore:
    return _store


def default_cache_dir() -> Path:
    return Path(tempfile.gettempdir()) / "social_media_agent" / "media"
