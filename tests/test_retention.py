"""Media retention, previews, the app_logs table and "nothing created in the project" (PostgreSQL)."""
from __future__ import annotations

import io
import json
import logging
import time
import uuid

import pytest
from PIL import Image

from conftest import CSRF, ROOT, TEST_DATABASE_URL, make_settings, signup
from app.schemas.input_schema import InputType
from app.schemas.post_schema import ExecutionRecord, ExecutionStatus, ExecutionType

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="set TEST_DATABASE_URL to run PostgreSQL tests")


def _sql(container, sql, params=None, fetch=True):
    pool = container.storage.pool
    with pool.connection() as conn:
        cur = conn.execute(sql, params)
        rows = cur.fetchall() if fetch and cur.description else []
        conn.commit()
    return rows


def _png(w=800, h=600):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "teal").save(buf, "PNG")
    return buf.getvalue()


def _age_media(container, key, days):
    _sql(container, "UPDATE media_files SET last_used_at = now() - make_interval(days => %s) WHERE storage_key = %s",
         (days, key), fetch=False)


def _stored_file(container, name="gen_test.png", folder="generated_images"):
    path = getattr(container.settings, "generated_images_dir" if folder == "generated_images" else "upload_dir") / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_png())
    from app.utils.file_handler import media_key

    return media_key(path)


def test_an_old_unused_upload_expires_and_its_preview_is_served(client, container):
    alice = signup(client, "ret-alice@example.com")
    r = alice.post("/api/posts/create", data={
        "text": "Our new office is open", "platforms": ["linkedin"],
        "preferences": json.dumps({"image_mode": "reuse_uploaded"}),
    }, files={"image": ("photo.png", _png(), "image/png")}, headers=CSRF)
    assert r.status_code == 200, r.text
    post = alice.get(f"/api/posts/{r.json()['execution_id']}").json()
    assert post["status"] == "COMPLETED"
    name = post["uploaded_image"]
    _sql(container, "UPDATE media_files SET last_used_at = now() - interval '91 days'", fetch=False)

    client.portal.call(container.apply_retention)

    rows = _sql(container, "SELECT status, data IS NULL AS gone, thumbnail_media_id FROM media_files WHERE storage_key = %s",
                (f"uploads/{name}",))
    assert rows[0]["status"] == "expired" and rows[0]["gone"] and rows[0]["thumbnail_media_id"]
    assert not (container.settings.upload_dir / name).exists()  # the local copy went too
    got = alice.get(f"/api/media/uploads/{name}")
    assert got.status_code == 200 and got.headers["X-Media-Expired"] == "true"
    with Image.open(io.BytesIO(got.content)) as preview:
        assert preview.format == "JPEG" and max(preview.size) <= 320
    assert alice.get(f"/api/posts/{post['execution_id']}").json()["generated_content"]  # the post itself stays


def test_files_still_needed_are_kept(client, container):
    waiting_key = _stored_file(container, "gen_waiting.png")
    kept_key = _stored_file(container, "gen_forever.png")
    free_key = _stored_file(container, "gen_free.png")
    record = ExecutionRecord(execution_id=f"exe_{uuid.uuid4().hex[:16]}", execution_type=ExecutionType.ONE_TIME,
                             input_type=InputType.TOPIC, status=ExecutionStatus.AWAITING_APPROVAL,
                             image_path=waiting_key)
    client.portal.call(container.history.save, record)
    _sql(container, "UPDATE media_files SET keep_forever = true WHERE storage_key = %s", (kept_key,), fetch=False)
    for key in (waiting_key, kept_key, free_key):
        _age_media(container, key, 200)

    client.portal.call(container.apply_retention)

    status = {r["storage_key"]: r["status"] for r in _sql(container, "SELECT storage_key, status FROM media_files")}
    assert status[waiting_key] == "active", "a post waiting for approval still needs its picture"
    assert status[kept_key] == "active", "keep_forever"
    assert status[free_key] == "expired"


def test_recently_used_files_and_retention_zero_keep_everything(client, container):
    recent = _stored_file(container, "gen_recent.png")
    old = _stored_file(container, "gen_old.png")
    _age_media(container, recent, 10)
    _age_media(container, old, 400)
    container.settings.media_retention_days = 0  # 0 = never delete media
    client.portal.call(container.apply_retention)
    assert {r["status"] for r in _sql(container, "SELECT status FROM media_files")} == {"active"}
    container.settings.media_retention_days = 90
    client.portal.call(container.apply_retention)
    status = {r["storage_key"]: r["status"] for r in _sql(container, "SELECT storage_key, status FROM media_files")}
    assert status[recent] == "active" and status[old] == "expired"


def test_warnings_and_errors_go_to_app_logs(client, container):
    logging.getLogger("app.test_retention").warning("Something to look at, token=abc123secret")
    logging.getLogger("app.test_retention").info("Only on the console")
    deadline, rows = time.time() + 10, []
    while time.time() < deadline and not rows:
        rows = _sql(container, "SELECT level, logger, message FROM app_logs WHERE logger = 'app.test_retention'")
        time.sleep(0.1)
    assert [(r["level"], r["logger"]) for r in rows] == [("WARNING", "app.test_retention")]
    assert "abc123secret" not in rows[0]["message"], "secrets are redacted before they are stored"
    _sql(container, "UPDATE app_logs SET created_at = now() - interval '40 days'", fetch=False)
    client.portal.call(container.apply_retention)
    assert _sql(container, "SELECT count(*) AS n FROM app_logs WHERE logger = 'app.test_retention'")[0]["n"] == 0


def test_nothing_is_created_in_the_project_with_a_database(tmp_path):
    s = make_settings(tmp_path)
    probe = ROOT / f"zz_should_not_exist_{uuid.uuid4().hex[:6]}"
    s.data_dir, s.log_dir = probe / "data", probe / "logs"
    s.ensure_directories()
    assert not probe.exists()
