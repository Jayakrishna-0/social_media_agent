"""PostgreSQL storage: every field of every record has a column, and records round-trip unchanged.

The round-trip tests need TEST_DATABASE_URL (see conftest.py); the field-coverage test always runs.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest

from conftest import TEST_DATABASE_URL
from app.auth.users import UserRecord
from app.schemas.brand_schema import BrandProfile
from app.schemas.connector_schema import ConnectorStatus, WhatsAppGroup
from app.schemas.input_schema import ContentPreferences, InputType, Platform
from app.schemas.post_schema import (
    ContentVersion,
    DestinationResult,
    ExecutionRecord,
    ExecutionStatus,
    ExecutionType,
    FeedState,
    FormattedPayloads,
    ImageStatus,
    ImageVersion,
    LinkedInPayload,
    PublishStatus,
    ResearchFinding,
    StepTiming,
    TokenUsage,
    VideoStatus,
)
from app.schemas.schedule_schema import Frequency, LastExecution, ScheduleRecord, TimeSlot, Weekday
from app.schemas.topic_schema import TopicRecord
from app.storage.base_storage import Collection
from app.storage.json_storage import to_record
from app.storage.postgres_storage import MAPPERS, _Posts, _Schedules, _Users

needs_db = pytest.mark.skipif(not TEST_DATABASE_URL, reason="set TEST_DATABASE_URL to run PostgreSQL tests")


def test_every_field_has_a_place():
    """A new model field must get a column (or a child table) before it can be stored."""
    covered = {
        UserRecord: set(_Users.COLS) | set(_Users.CODE_COLS),
        BrandProfile: set(MAPPERS[Collection.BRANDS].COLS),
        TopicRecord: set(MAPPERS[Collection.TOPICS].COLS),
        WhatsAppGroup: set(MAPPERS[Collection.WHATSAPP_GROUPS].COLS),
        ConnectorStatus: set(MAPPERS[Collection.CONNECTOR_STATUS].COLS),
        ScheduleRecord: set(_Schedules.COLS) | {"slots", "platforms", "whatsapp_group_ids", "last_execution"},
        ExecutionRecord: set(_Posts.COLS) | set(_Posts.CHILD_FIELDS),
    }
    for model, columns in covered.items():
        missing = set(model.model_fields) - columns
        assert not missing, f"{model.__name__} fields with no column: {sorted(missing)}"
    assert set(ContentVersion.model_fields) == set(_Posts.CONTENT_VERSION) | {"texts", "descriptions"}
    assert set(ImageVersion.model_fields) == set(_Posts.IMAGE_VERSION) | {"path", "variants", "slides"}
    assert set(DestinationResult.model_fields) == set(_Posts.DESTINATION)
    assert set(TokenUsage.model_fields) == set(_Posts.TOKENS)
    assert set(StepTiming.model_fields) == set(_Posts.TIMING)


@pytest.fixture
def storage():
    from app.storage.postgres_storage import PostgresStorage

    store = PostgresStorage(TEST_DATABASE_URL)
    asyncio.run(store.initialize())
    yield store
    asyncio.run(store.close())


def _now() -> datetime:
    return datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc)


def _full_post(eid: str) -> ExecutionRecord:
    return ExecutionRecord(
        execution_id=eid, user_id="usr_a", brand_id="brd_a", execution_type=ExecutionType.AGENT,
        status=ExecutionStatus.AWAITING_APPROVAL, schedule_id="sch_1", slot_id="1000", topic_id="top_1",
        original_topic="Team productivity", topic_key="team productivity", input_type=InputType.WEBSITE,
        website_url="https://example.com", website_title="Example", content_angle="Save an hour a day",
        angle_reserved_at=_now(), generated_content="Body", content_headline="Head", content_fingerprint="fp",
        image_status=ImageStatus.GENERATED, image_path="generated_images/a.png",
        image_variants={"linkedin": "generated_images/a_li.png"}, image_slides=["s1.png", "s2.png"],
        image_versions=[ImageVersion(id="img1", label="Original", status=ImageStatus.GENERATED, path="a.png",
                                     variants={"instagram": "a_ig.png"}, formats={"instagram": "portrait"},
                                     concept="desk", alt_text="A desk", provider="openai", model="gpt-image-2",
                                     slides=["c1.png", "c2.png"], created_at=_now())],
        image_version_id="img1",
        content_versions=[ContentVersion(id="cv1", label="Original", headline="Head", body="Body", caption="Cap",
                                         whatsapp_message="WA", instagram_caption="IG", twitter_text="X",
                                         hashtags=["#a", "#b"], texts={"linkedin": "LI text", "twitter": ""},
                                         description="Desc", descriptions={"instagram": "IG desc"}, created_at=_now())],
        content_version_id="cv1", image_provider="openai", image_model="gpt-image-2", content_approved=True,
        content_description="A post", content_descriptions={"linkedin": "Mine"}, image_concept="desk",
        image_art_style="flat", uploaded_image="uploads/u.png", video_status=VideoStatus.GENERATED,
        video_path="generated_videos/v.mp4", video_summary="Summary", video_claims_needing_check=["claim"],
        video_cost_usd=0.42, caption="Cap", whatsapp_message="WA", instagram_caption="IG", twitter_text="X",
        hashtags=["#a"], platforms=[Platform.LINKEDIN, Platform.WHATSAPP], whatsapp_group_ids=["g1@g.us", "g2@g.us"],
        preferences=ContentPreferences(), research_sources=[ResearchFinding(fact="F", source_url="https://s", source_title="S")],
        scheduled_time=_now(), planned_for=_now(), feed_state=FeedState.KEPT, created_at=_now(), started_at=_now(),
        finished_at=_now(), updated_at=_now(),
        destination_results=[DestinationResult(destination_id="linkedin", platform=Platform.LINKEDIN,
                                               status=PublishStatus.PUBLISHED, external_post_id="urn:1", attempts=1,
                                               idempotency_key=f"{eid}:linkedin", published_at=_now(), warnings=["w"])],
        step_timings={"content": StepTiming(started_at=_now(), finished_at=_now(), seconds=12.34),
                      "image": StepTiming(started_at=_now(), finished_at=_now(), seconds=0.5, error="TimeoutError: slow")},
        errors=["e"], warnings=["w"], retry_info={"publishing": 2},
        token_usage={"content": TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15, llm_calls=1)},
        token_usage_by_agent={"Content Writer": TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15, llm_calls=1)},
        total_token_usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15, llm_calls=1),
        request_snapshot={"topic": "x"}, pending_payloads=FormattedPayloads(linkedin=LinkedInPayload(text="hi")),
        pending_schedule={"repeat": "daily"},
    )


@needs_db
def test_records_round_trip_unchanged(storage):
    eid = f"exe_{uuid.uuid4().hex[:16]}"
    records = {
        Collection.USERS: ("usr_a", to_record(UserRecord(user_id="usr_a", email="a@example.com", password_hash="h",
                                                         composio_user_id="u_a", otp_hash="x", otp_expires_at=1.5,
                                                         otp_sent_at=1.0, otp_attempts=2, otp_purpose="reset"))),
        Collection.BRANDS: ("brd_a", to_record(BrandProfile(brand_id="brd_a", user_id="usr_a", name="Acme",
                                                            competitors=["B"], key_facts=["f"], logo_urls=["https://l"]))),
        Collection.TOPICS: ("top_1", to_record(TopicRecord(topic_id="top_1", name="Team productivity",
                                                           topic_key="team productivity", source_execution_ids=[eid]))),
        Collection.WHATSAPP_GROUPS: ("usr_a:g1@g.us", to_record(WhatsAppGroup(group_id="g1@g.us", user_id="usr_a", name="G1"))),
        Collection.CONNECTOR_STATUS: ("status:usr_a:linkedin", to_record(ConnectorStatus(
            platform=Platform.LINKEDIN, mode="mock", state="CONNECTED")) | {"user_id": "usr_a", "brand_id": None}),
        Collection.SCHEDULES: ("sch_1", to_record(ScheduleRecord(
            schedule_id="sch_1", user_id="usr_a", original_topic="T", topic_key="t", input_type=InputType.TOPIC,
            frequency=Frequency.CUSTOM, weekdays=[Weekday.MON, Weekday.FRI],
            slots=[TimeSlot.from_time("10:00"), TimeSlot.from_time("18:30")], timezone="Asia/Kolkata",
            start_date=_now().date(), start_at=_now(), platforms=[Platform.LINKEDIN, Platform.WHATSAPP],
            whatsapp_group_ids=["g1@g.us"], last_execution=LastExecution(execution_id=eid, slot_id="1000",
                                                                         status=ExecutionStatus.COMPLETED, at=_now()),
            next_execution=_now(), execution_count=3))),
        Collection.HISTORY: (eid, to_record(_full_post(eid))),
    }

    async def run():
        for collection, (key, record) in records.items():
            await storage.upsert(collection, key, record)
            assert await storage.get(collection, key) == record, collection
            assert record in await storage.list(collection)

    asyncio.run(run())


@needs_db
def test_mutate_writes_only_changes_and_deletes(storage):
    async def run():
        await storage.upsert(Collection.TOPICS, "top_x", to_record(TopicRecord(topic_id="top_x", name="X1", topic_key="x1")))
        await storage.upsert(Collection.TOPICS, "top_y", to_record(TopicRecord(topic_id="top_y", name="Y1", topic_key="y1")))

        def op(items):
            items["top_x"]["name"] = "X2"
            del items["top_y"]
            return len(items)

        assert await storage.mutate(Collection.TOPICS, op) == 1
        assert (await storage.get(Collection.TOPICS, "top_x"))["name"] == "X2"
        assert await storage.get(Collection.TOPICS, "top_y") is None

        def boom(items):
            items["top_x"]["name"] = "lost"
            raise ValueError("rolled back")

        with pytest.raises(ValueError):
            await storage.mutate(Collection.TOPICS, boom)
        assert (await storage.get(Collection.TOPICS, "top_x"))["name"] == "X2"

    asyncio.run(run())


@needs_db
def test_only_one_scheduler_owns_the_jobs(tmp_path):
    """With PostgreSQL the owner lock is an advisory lock: a second process cannot take it."""
    from conftest import make_settings
    from app.scheduler.scheduler import _owner_lock, _PostgresOwnerLock

    settings = make_settings(tmp_path)
    first, second = _owner_lock(settings), _owner_lock(settings)
    assert isinstance(first, _PostgresOwnerLock)
    assert first.try_acquire()
    try:
        assert not second.try_acquire()
    finally:
        first.release()
    assert second.try_acquire()
    second.release()
    assert not (tmp_path / "data" / "scheduler.owner.lock").exists()


@needs_db
def test_media_lives_in_the_database_not_in_project_folders(client, container):
    """Uploads and generated images are stored in media_files; the folders are only a cache outside
    the project, refilled from the database, and only the owner can read a file."""
    import io
    import json as _json

    import psycopg
    from PIL import Image

    from conftest import CSRF, ROOT, signup
    from app.db.pool import normalize_url

    project_files = {d: set((ROOT / d).glob("*")) for d in ("uploads", "generated_images", "generated_videos")}
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "red").save(buf, "PNG")
    alice, bob = signup(client, "db-media-alice@example.com"), signup(client, "db-media-bob@example.com")
    r = alice.post("/api/posts/create", data={
        "text": "Our new office is open", "platforms": ["linkedin"],
        "preferences": _json.dumps({"image_mode": "reuse_uploaded"}),
    }, files={"image": ("photo.png", buf.getvalue(), "image/png")}, headers=CSRF)
    assert r.status_code == 200, r.text
    post = alice.get(f"/api/posts/{r.json()['execution_id']}").json()
    name = post["uploaded_image"]
    alice_id = alice.get("/api/auth/me").json()["user_id"]

    with psycopg.connect(normalize_url(TEST_DATABASE_URL)) as conn:
        rows = conn.execute("SELECT storage_key, kind, user_id, size_bytes, width, height, length(data) "
                            "FROM media_files ORDER BY storage_key").fetchall()
    stored = {row[0]: row for row in rows}
    assert stored[f"uploads/{name}"][1:6] == ("upload", alice_id, len(buf.getvalue()), 64, 48)
    pictures = [post["image_path"], *post["image_variants"].values()]
    assert pictures and all(p in stored for p in pictures), "every picture the post points to is stored"

    settings = container.settings
    assert ROOT not in settings.upload_dir.parents and ROOT not in settings.generated_images_dir.parents
    cached = settings.upload_dir / name
    cached.unlink()  # the cache can be wiped at any time
    got = alice.get(f"/api/media/uploads/{name}")
    assert got.status_code == 200 and got.content == buf.getvalue()  # refilled from the database
    assert bob.get(f"/api/media/uploads/{name}").status_code == 404
    assert {d: set((ROOT / d).glob("*")) for d in project_files} == project_files  # nothing written in the project


@needs_db
def test_a_file_made_again_under_the_same_name_replaces_the_stored_one(container):
    """A re-made video keeps its name (exe_<id>_16x9.mp4); the database must hold the new bytes."""
    from app.utils.file_handler import media_key, resolve_media

    folder = container.settings.generated_videos_dir
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "exe_samefile_16x9.mp4"
    path.write_bytes(b"first take")
    key = media_key(path)
    path.write_bytes(b"second take, longer")
    assert media_key(path) == key == "generated_videos/exe_samefile_16x9.mp4"
    path.unlink()
    assert resolve_media(key, [folder]).read_bytes() == b"second take, longer"


@needs_db
def test_mutate_is_atomic_under_concurrency(storage):
    """Twenty concurrent read-modify-write steps on one counter lose no update (advisory lock)."""

    async def run():
        await storage.upsert(Collection.BRANDS, "brd_c", to_record(BrandProfile(brand_id="brd_c", user_id="u", name="C")))

        def bump(items):
            items["brd_c"]["pillar_cursor"] += 1

        await asyncio.gather(*(storage.mutate(Collection.BRANDS, bump) for _ in range(20)))
        assert (await storage.get(Collection.BRANDS, "brd_c"))["pillar_cursor"] == 20

    asyncio.run(run())
