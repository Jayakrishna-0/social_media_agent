"""With thousands of posts in the database, the operations a new post goes through stay fast.

Each of them reads only the posts it needs (by id, by topic, by key), so its time does not grow with
the number of posts. Needs TEST_DATABASE_URL.
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from conftest import TEST_DATABASE_URL
from app.schemas.input_schema import InputType, Platform
from app.schemas.post_schema import DestinationResult, ExecutionRecord, ExecutionStatus, ExecutionType, PublishStatus
from app.storage.base_storage import Collection
from app.storage.json_storage import to_record

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="set TEST_DATABASE_URL to run PostgreSQL tests")

POSTS = 2000


def _seed(client, container, count: int) -> None:
    """Write ``count`` published posts straight into the tables (fast), spread over 20 topics."""
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    records = []
    for i in range(count):
        eid = f"exe_seed{i:08d}"
        record = ExecutionRecord(
            execution_id=eid, execution_type=ExecutionType.ONE_TIME, input_type=InputType.TOPIC,
            status=ExecutionStatus.COMPLETED, original_topic=f"Topic {i % 20}", topic_key=f"topic {i % 20}",
            content_angle=f"Angle number {i} about topic {i % 20}", generated_content=f"Body of post {i}",
            platforms=[Platform.LINKEDIN], created_at=start + timedelta(minutes=i),
            destination_results=[DestinationResult(destination_id="linkedin", platform=Platform.LINKEDIN,
                                                   status=PublishStatus.PUBLISHED, idempotency_key=f"{eid}:linkedin")],
        )
        records.append(to_record(record))

    def write() -> None:
        from app.storage.postgres_storage import MAPPERS

        mapper = MAPPERS[Collection.HISTORY]
        with container.storage.pool.connection() as conn:
            with conn.cursor() as cur:
                for raw in records:
                    mapper.write(cur, raw["execution_id"], raw)
            conn.commit()

    client.portal.call(lambda: __import__("asyncio").to_thread(write))


def _timed(client, fn, *args, **kwargs) -> float:
    started = time.perf_counter()
    client.portal.call(lambda: fn(*args, **kwargs))
    return time.perf_counter() - started


def test_a_new_posts_operations_stay_fast_with_thousands_of_posts(client, container):
    _seed(client, container, POSTS)
    history = container.history
    eid = f"exe_{uuid.uuid4().hex[:16]}"
    record = ExecutionRecord(execution_id=eid, execution_type=ExecutionType.ONE_TIME, input_type=InputType.TOPIC,
                             status=ExecutionStatus.RUNNING, original_topic="Topic 3", topic_key="topic 3")

    times = {
        "save a new post": _timed(client, history.save, record),
        "update it (a step finishing)": _timed(client, history.update, eid, lambda r: r.warnings.append("x")),
        "reserve an angle (checks recent posts on the topic)": _timed(
            client, history.reserve_angle, eid, "Topic 3", "A brand new angle nobody used", lookback=30, threshold=0.6),
        "recent posts on the topic (duplicate check)": _timed(client, history.recent_for_topic, "Topic 3", 30),
        "double-publish check": _timed(client, history.find_destination, "exe_seed00001234:linkedin"),
        "history page of 50": _timed(client, history.list, limit=50),
    }
    whole = _timed(client, container.storage.list, Collection.HISTORY)  # what every save used to do

    report = "\n".join(f"  {name:55} {seconds * 1000:7.1f} ms" for name, seconds in times.items())
    print(f"\nWith {POSTS} posts:\n{report}\n  {'(reading every post, as before)':55} {whole * 1000:7.1f} ms")
    for name, seconds in times.items():
        assert seconds < 0.5, f"{name} took {seconds:.2f}s with {POSTS} posts"
        assert seconds < whole / 3, f"{name} is not much faster than reading every post"

    assert client.portal.call(history.find_destination, "exe_seed00001234:linkedin").destination_id == "linkedin"
    assert len(client.portal.call(lambda: history.recent_for_topic("Topic 3", 30))) == 30
    assert client.portal.call(lambda: history.count()) == POSTS + 1
