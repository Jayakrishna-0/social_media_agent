"""Clean the temporary work files the app keeps outside the project when it uses PostgreSQL.

* video_runs/<post id>/: a video's work folder. A finished video's folder is deleted right away
  (video_generator.py); a failed or interrupted run's folder stays this long so its transcript can be read.
* uploads/, generated_images/, generated_videos/ in the media cache: copies of files that live in the
  database. resolve_media() fetches them again when needed, and marks a copy as used when it reuses it.

Nothing is cleaned without DATABASE_URL: then the media folders are the only copy of every file.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from app.config import PROJECT_ROOT, Settings
from app.utils.logger import get_logger

log = get_logger(__name__)


def _last_change(path: Path) -> float:
    """The newest modification time inside ``path`` (a file, or a folder and everything in it)."""
    newest = path.stat().st_mtime
    if path.is_dir():
        for child in path.rglob("*"):
            try:
                newest = max(newest, child.stat().st_mtime)
            except OSError:
                pass
    return newest


def prune_work_files(settings: Settings, max_age_hours: float, now: float | None = None) -> dict[str, int]:
    """Delete work folders and media copies unused for ``max_age_hours``. Returns counts per folder."""
    removed: dict[str, int] = {}
    if not settings.uses_database:
        return removed
    cutoff = (now if now is not None else time.time()) - max_age_hours * 3600
    folders = {
        "video_runs": settings.video_runs_dir,
        "uploads": settings.upload_dir,
        "generated_images": settings.generated_images_dir,
        "generated_videos": settings.generated_videos_dir,
    }
    for name, folder in folders.items():
        folder = Path(folder)
        if not folder.is_dir():
            continue
        if folder.resolve() == PROJECT_ROOT or PROJECT_ROOT in folder.resolve().parents:
            log.warning("Not cleaning %s: it is inside the project folder", folder)
            continue
        count = 0
        for entry in folder.iterdir():
            try:
                if _last_change(entry) >= cutoff:
                    continue
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
                count += 1
            except OSError as exc:  # in use (Windows) or already gone: try again next time
                log.debug("Could not remove %s: %s", entry, exc)
        if count:
            removed[name] = count
    if removed:
        log.info("Removed old work files: %s", ", ".join(f"{n} {c}" for n, c in removed.items()))
    return removed
