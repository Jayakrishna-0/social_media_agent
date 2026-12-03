"""Step 5: a scheduled run happens as the schedule's owner, with no logged-in request around it."""
import json

from app.auth.context import current_user_or_none
from app.schemas.input_schema import Platform
from conftest import CSRF, signup


def _make_schedule(browser) -> dict:
    r = browser.post("/api/posts/create", data={
        "topic": "Monthly security reminders", "platforms": ["linkedin"], "recurrence": "daily",
        "start_date": "2099-01-01", "preferences": json.dumps({"image_mode": "none"}),
    }, headers=CSRF)
    assert r.status_code == 201, r.text
    return r.json()["schedule"]


def test_scheduled_run_posts_as_the_owner(client, container):
    alice, bob = signup(client, "sch-alice@example.com"), signup(client, "sch-bob@example.com")
    schedule = _make_schedule(alice)
    alice_id = alice.get("/api/auth/me").json()["user_id"]
    assert schedule["user_id"] == alice_id

    # the scheduler calls the runner from its own task: no user is set there
    assert client.portal.call(lambda: _no_user()) is True
    record = client.portal.call(container.job_runner.run, schedule["schedule_id"], schedule["slots"][0]["slot_id"])

    assert record is not None and record.status.value == "COMPLETED"
    assert record.user_id == alice_id
    assert [i.user_id for i in container.connectors[Platform.LINKEDIN].published] == [alice_id]
    assert [p["execution_id"] for p in alice.get("/api/posts").json()["items"]] == [record.execution_id]
    assert bob.get("/api/posts").json()["items"] == []
    assert alice.get(f"/api/schedules/{schedule['schedule_id']}").json()["execution_count"] == 1


async def _no_user() -> bool:
    return current_user_or_none() is None


def test_scheduled_run_uses_the_owners_connection_state(client, container):
    alice = signup(client, "sch2-alice@example.com")
    schedule = _make_schedule(alice)
    alice.post("/api/connectors/linkedin/disconnect", headers=CSRF)
    record = client.portal.call(container.job_runner.run, schedule["schedule_id"], schedule["slots"][0]["slot_id"])
    assert record.status.value == "FAILED"  # alice disconnected LinkedIn, so nothing went out
    assert container.connectors[Platform.LINKEDIN].published == []


def test_schedule_of_a_deleted_user_is_paused(client, container):
    alice = signup(client, "gone@example.com")
    schedule = _make_schedule(alice)
    alice_id = alice.get("/api/auth/me").json()["user_id"]

    from app.storage.base_storage import Collection
    client.portal.call(container.storage.delete, Collection.USERS, alice_id)
    assert client.portal.call(container.job_runner.run, schedule["schedule_id"], schedule["slots"][0]["slot_id"]) is None
    raw = client.portal.call(container.storage.get, Collection.SCHEDULES, schedule["schedule_id"])
    assert raw["status"] == "PAUSED"
    assert container.connectors[Platform.LINKEDIN].published == []
