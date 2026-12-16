"""Temporary work files outside the project (video work folders, media copies) are cleaned up."""
from __future__ import annotations

import os
import time

from conftest import ROOT, make_settings
from app.storage.work_files import prune_work_files

DAY = 24 * 3600


def _age(path, seconds):
    old = time.time() - seconds
    for p in [path, *path.rglob("*")] if path.is_dir() else [path]:
        os.utime(p, (old, old))


def _db_settings(tmp_path):
    settings = make_settings(tmp_path, database_url="postgresql://unused@localhost/x")
    cache = tmp_path / "cache"
    settings.upload_dir, settings.generated_images_dir = cache / "uploads", cache / "generated_images"
    settings.generated_videos_dir, settings.video_runs_dir = cache / "generated_videos", cache / "video_runs"
    for d in (settings.upload_dir, settings.generated_images_dir, settings.generated_videos_dir, settings.video_runs_dir):
        d.mkdir(parents=True)
    return settings


def test_old_work_files_go_and_recent_ones_stay(tmp_path):
    s = _db_settings(tmp_path)
    failed_run = s.video_runs_dir / "exe_failed"
    (failed_run / "film").mkdir(parents=True)
    (failed_run / "transcript.jsonl").write_text("why it failed")
    (failed_run / "film" / "voice.wav").write_bytes(b"x")
    running = s.video_runs_dir / "exe_running"
    running.mkdir()
    (running / "transcript.jsonl").write_text("still going")
    old_copy = s.generated_images_dir / "gen_old.png"
    old_copy.write_bytes(b"x")
    new_copy = s.generated_images_dir / "gen_new.png"
    new_copy.write_bytes(b"x")
    _age(failed_run, 2 * DAY)
    _age(old_copy, 2 * DAY)
    _age(running, 2 * DAY)
    (running / "transcript.jsonl").write_text("still going, just wrote")  # a file changed now keeps the folder

    assert prune_work_files(s, 24) == {"video_runs": 1, "generated_images": 1}
    assert not failed_run.exists() and not old_copy.exists()
    assert running.exists() and new_copy.exists()


def test_nothing_is_cleaned_without_the_database(tmp_path):
    """Without DATABASE_URL the media folders are the only copy of every file."""
    s = make_settings(tmp_path, database_url=None)  # JSON storage
    s.generated_images_dir.mkdir(parents=True)
    only_copy = s.generated_images_dir / "gen_x.png"
    only_copy.write_bytes(b"x")
    _age(only_copy, 30 * DAY)
    assert prune_work_files(s, 24) == {}
    assert only_copy.exists()


def test_folders_inside_the_project_are_never_cleaned(tmp_path):
    s = _db_settings(tmp_path)
    s.generated_images_dir = ROOT / "generated_images"  # e.g. misconfigured
    before = set(s.generated_images_dir.glob("*")) if s.generated_images_dir.exists() else set()
    prune_work_files(s, 0.0001, now=time.time() + 365 * DAY)
    after = set(s.generated_images_dir.glob("*")) if s.generated_images_dir.exists() else set()
    assert after == before


def test_reusing_a_copy_marks_it_as_used(tmp_path):
    from app.utils.file_handler import resolve_media

    s = _db_settings(tmp_path)
    copy = s.generated_images_dir / "gen_inuse.png"
    copy.write_bytes(b"x")
    _age(copy, 2 * DAY)
    assert resolve_media("generated_images/gen_inuse.png", [s.generated_images_dir]) == copy.resolve()
    assert prune_work_files(s, 24) == {}  # just used, so kept
    assert copy.exists()
