"""Media retention (PostgreSQL): MEDIA_RETENTION_DAYS after a file was created its bytes are removed, the post stays.

A file is expired only when all of these hold:
* it was created more than MEDIA_RETENTION_DAYS days ago (opening or publishing it does not extend this);
* it is not marked keep_forever, and it is not a preview;
* no post that still needs it points to it: posts being made or waiting for approval, and feed posts
  kept for a time still to come;
* no active or paused schedule reuses it.

An expiring image keeps a small JPEG preview (thumbnail_media_id), which /api/media serves instead.
Warnings and errors in app_logs older than APP_LOGS_RETENTION_DAYS are deleted by the same job.
"""
from __future__ import annotations

import hashlib
import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

from app.config import Settings
from app.storage.base_storage import BaseStorage, Collection
from app.storage.media_store import referenced_files
from app.utils.logger import get_logger

log = get_logger(__name__)

_IN_PROGRESS = {"PENDING", "RUNNING", "AWAITING_APPROVAL"}
_PREVIEW_SIDE = 320


async def files_still_needed(storage: BaseStorage, now: Optional[datetime] = None) -> set[str]:
    """File names that posts in progress, queued feed posts and live schedules point to."""
    now = now or datetime.now(timezone.utc)
    needed: set[str] = set()
    in_progress = await storage.find(Collection.HISTORY, where={"status": list(_IN_PROGRESS)})
    queued = await storage.find(Collection.HISTORY, where={"feed_state": "kept", "planned_for": (">", now)})
    for raw in in_progress + queued:
        needed |= referenced_files(raw)
    for raw in await storage.list(Collection.SCHEDULES):
        if raw.get("status") in ("ACTIVE", "PAUSED"):
            needed |= referenced_files(raw)
    return needed


def _preview(data: bytes) -> Optional[bytes]:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:
            img = img.convert("RGB")
            img.thumbnail((_PREVIEW_SIDE, _PREVIEW_SIDE))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=80, optimize=True)
            return out.getvalue()
    except Exception:
        return None


def expire_media(pool, settings: Settings, needed: set[str], cache_dirs: Iterable[Path] = ()) -> dict[str, int]:
    """Expire unused media older than the retention window. Returns {"expired": n, "previews": n}."""
    days = settings.media_retention_days
    result = {"expired": 0, "previews": 0}
    if days <= 0:
        return result
    with pool.connection() as conn:
        candidates = conn.execute(
            "SELECT media_id, storage_key, kind, mime_type, user_id, brand_id FROM media_files "
            "WHERE status = 'active' AND NOT keep_forever AND kind <> 'thumbnail' "
            "AND created_at < now() - make_interval(days => %s) ORDER BY created_at", (days,)).fetchall()
        conn.commit()
        for row in candidates:
            name = row["storage_key"].rsplit("/", 1)[-1]
            if name in needed:
                continue
            with conn.transaction():
                current = conn.execute(  # re-check under a row lock: it may have been replaced by a new file meanwhile
                    "SELECT data FROM media_files WHERE media_id = %s AND status = 'active' "
                    "AND created_at < now() - make_interval(days => %s) FOR UPDATE", (row["media_id"], days)).fetchone()
                if current is None:
                    continue
                thumb_id = None
                if row["mime_type"].startswith("image/"):
                    small = _preview(bytes(current["data"]))
                    if small is not None:
                        thumb_id = conn.execute(
                            "INSERT INTO media_files (storage_key, kind, mime_type, size_bytes, sha256, user_id, brand_id, "
                            "data, keep_forever) VALUES (%s, 'thumbnail', 'image/jpeg', %s, %s, %s, %s, %s, true) "
                            "ON CONFLICT (storage_key) DO UPDATE SET data = EXCLUDED.data RETURNING media_id",
                            (f"thumbnails/{Path(name).stem}.jpg", len(small), hashlib.sha256(small).hexdigest(),
                             row["user_id"], row["brand_id"], small),
                        ).fetchone()["media_id"]
                        result["previews"] += 1
                conn.execute(
                    "UPDATE media_files SET data = NULL, status = 'expired', expired_at = now(), "
                    "thumbnail_media_id = coalesce(%s, thumbnail_media_id) WHERE media_id = %s", (thumb_id, row["media_id"]))
            result["expired"] += 1
            folder = row["storage_key"].split("/", 1)[0]
            for cache in cache_dirs:  # drop the local copy too, so nothing keeps using the old file
                if cache.name == folder:
                    (cache / name).unlink(missing_ok=True)
    if result["expired"]:
        log.info("Media retention: %d file(s) expired after %d days (%d preview(s) kept)",
                 result["expired"], days, result["previews"])
    return result


def prune_logs(pool, days: int) -> int:
    if days <= 0:
        return 0
    with pool.connection() as conn:
        count = conn.execute("DELETE FROM app_logs WHERE created_at < now() - make_interval(days => %s)", (days,)).rowcount
        conn.commit()
    return count
