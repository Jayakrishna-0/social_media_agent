"""Brand profile (one-time setup) and the daily posting agent (feed, keep/skip, queue, nightly run)."""
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.schemas.input_schema import Platform
from app.tools.website_tools import WebsiteContent
from conftest import CSRF, signup

BRAND = {
    "website_url": "https://acme.example",
    "name": "Acme Invoices",
    "product": "Invoicing software that sends and chases invoices automatically.",
    "audience": "Freelancers and small agencies",
    "voice": "friendly, plain-spoken",
    "competitors": ["BigLedger"],
    "content_pillars": ["getting paid faster", "less admin for freelancers"],
    "key_facts": ["Sends reminders automatically", "Works in 30 currencies"],
    "avoid": "Never promise legal or tax advice",
    "use_in_posts": True,
    "agent": {"enabled": False, "auto_post": False, "posts_per_day": 2, "post_times": ["09:00", "17:30"],
              "platforms": ["linkedin"], "image_mode": "none", "generate_at": "20:00", "timezone": "Asia/Kolkata"},
}


def _save(browser, **agent):
    body = {**BRAND, "agent": {**BRAND["agent"], **agent}}
    r = browser.put("/api/brand", json=body, headers=CSRF)
    assert r.status_code == 200, r.text
    return r.json()


def _wait_feed_ready(browser, count, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        items = browser.get("/api/agent/feed").json()
        if len(items) >= count and all(i["status"] == "AWAITING_APPROVAL" for i in items):
            return items
        time.sleep(0.2)
    raise AssertionError(f"feed not ready: {browser.get('/api/agent/feed').json()}")


# ------------------------------------------------------------------ brand profile
def test_analyze_drafts_a_profile_without_saving(client, monkeypatch):
    async def fake_fetch(url, *a, **k):
        return WebsiteContent(url="https://acme.example/", title="Acme", site_name="Acme Invoices",
                              text="Acme sends invoices and chases late payments for freelancers.",
                              theme_color="#123456", logo_urls=["https://acme.example/logo.png"])

    monkeypatch.setattr("app.api.brand.fetch_website", fake_fetch)
    alice = signup(client, "brand-alice@example.com")
    r = alice.post("/api/brand/analyze", json={"website": "https://acme.example"}, headers=CSRF)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["draft"]["website_url"] == "https://acme.example/"
    assert body["draft"]["name"]
    assert body["theme_color"] == "#123456" and body["logo_urls"] == ["https://acme.example/logo.png"]
    assert alice.get("/api/brand").json() is None  # nothing saved yet


def test_save_and_read_profile_per_user(client):
    alice, bob = signup(client, "b1-alice@example.com"), signup(client, "b1-bob@example.com")
    saved = _save(alice)
    assert saved["name"] == "Acme Invoices" and saved["agent"]["post_times"] == ["09:00", "17:30"]
    assert alice.get("/api/brand").json()["product"].startswith("Invoicing")
    assert bob.get("/api/brand").json() is None


def test_profile_validation(client):
    alice = signup(client, "b2-alice@example.com")
    bad = {**BRAND, "agent": {**BRAND["agent"], "post_times": ["25:00"]}}
    assert alice.put("/api/brand", json=bad, headers=CSRF).status_code == 422
    no_name = {**BRAND, "name": ""}
    assert alice.put("/api/brand", json=no_name, headers=CSRF).status_code == 422


def test_brand_is_used_when_writing_posts(client, container):
    from conftest import create_post, fake_runner

    prompts = {}

    async def spy(agent, prompt, schema, images):
        prompts[agent] = prompt
        return await fake_runner(agent, prompt, schema, images)

    for a in [container.orchestrator, *container.orchestrator.specialized_agents]:
        a.runner = spy
    alice = signup(client, "b3-alice@example.com")
    _save(alice)
    create_post(alice, topic="Year-end invoicing tips")
    writer = prompts["Content Writer Agent"]
    assert "You are posting AS this brand" in writer and "Acme Invoices" in writer and "30 currencies" in writer
    assert "friendly, plain-spoken" in prompts["Caption Generator Agent"]
    assert "Acme Invoices" in prompts["Topic Selector Agent"]

    prompts.clear()
    alice.put("/api/brand", json={**BRAND, "use_in_posts": False}, headers=CSRF)
    create_post(alice, topic="Something unrelated entirely")
    assert "You are posting AS this brand" not in prompts["Content Writer Agent"]


# ------------------------------------------------------------------ posting agent
def test_make_posts_now_fills_the_feed(client, container):
    alice = signup(client, "a1-alice@example.com")
    _save(alice)
    r = alice.post("/api/agent/plan-now", headers=CSRF)
    assert r.status_code == 202, r.text
    assert len(r.json()) == 2  # one per posting time
    items = _wait_feed_ready(alice, 2)
    assert {i["execution_type"] for i in items} == {"AGENT"}
    assert all(i["feed_state"] == "new" and i["planned_for"] for i in items)
    topics = {i["original_topic"] for i in items}
    assert topics == {"Acme Invoices: getting paid faster", "Acme Invoices: less admin for freelancers"}
    assert container.connectors[Platform.LINKEDIN].published == []  # nothing goes out before Keep


def test_keep_queues_skip_discards_and_tick_publishes_on_time(client, container):
    alice = signup(client, "a2-alice@example.com")
    _save(alice)
    alice.post("/api/agent/plan-now", headers=CSRF)
    first, second = _wait_feed_ready(alice, 2)

    kept = alice.post(f"/api/agent/feed/{first['execution_id']}/keep", headers=CSRF).json()
    assert kept["feed_state"] == "kept" and kept["status"] == "AWAITING_APPROVAL"  # its time is in the future
    skipped = alice.post(f"/api/agent/feed/{second['execution_id']}/skip", headers=CSRF).json()
    assert skipped["feed_state"] == "skipped" and skipped["status"] == "CANCELLED"
    assert alice.get("/api/agent/feed").json() == []

    queue = alice.get("/api/agent/queue").json()
    assert [q["execution_id"] for q in queue if q["kind"] == "agent"] == [first["execution_id"]]

    # a minute before its time nothing happens; at its time the tick publishes it
    planned = datetime.fromisoformat(kept["planned_for"])
    client.portal.call(container.posting_agent.tick, planned - timedelta(minutes=1))
    assert container.connectors[Platform.LINKEDIN].published == []
    client.portal.call(container.posting_agent.tick, planned + timedelta(seconds=1))
    assert alice.get(f"/api/posts/{first['execution_id']}").json()["status"] == "COMPLETED"
    alice_id = alice.get("/api/auth/me").json()["user_id"]
    assert [p.user_id for p in container.connectors[Platform.LINKEDIN].published] == [alice_id]


def test_unqueue_and_post_now(client, container):
    alice = signup(client, "a3-alice@example.com")
    _save(alice)
    alice.post("/api/agent/plan-now", headers=CSRF)
    first, second = _wait_feed_ready(alice, 2)
    alice.post(f"/api/agent/feed/{first['execution_id']}/keep", headers=CSRF)
    back = alice.post(f"/api/agent/queue/{first['execution_id']}/unqueue", headers=CSRF).json()
    assert back["feed_state"] == "new"
    assert len(alice.get("/api/agent/feed").json()) == 2
    now = alice.post(f"/api/agent/queue/{second['execution_id']}/post-now", headers=CSRF).json()
    assert now["status"] == "COMPLETED"


def test_auto_post_keeps_posts_without_review(client):
    alice = signup(client, "a4-alice@example.com")
    _save(alice, auto_post=True)
    alice.post("/api/agent/plan-now", headers=CSRF)
    deadline = time.time() + 30
    while time.time() < deadline and len([q for q in alice.get("/api/agent/queue").json() if q["kind"] == "agent"]) < 2:
        time.sleep(0.2)
    assert len([q for q in alice.get("/api/agent/queue").json() if q["kind"] == "agent"]) == 2
    assert alice.get("/api/agent/feed").json() == []


def test_evening_run_makes_tomorrows_posts_once(client, container):
    alice = signup(client, "a5-alice@example.com")
    _save(alice, enabled=True, generate_at="00:00")  # due as soon as the day starts
    client.portal.call(container.posting_agent.tick)
    items = _wait_feed_ready(alice, 2)
    tomorrow = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date() + timedelta(days=1)
    assert {datetime.fromisoformat(i["planned_for"]).astimezone(timezone(timedelta(hours=5, minutes=30))).date()
            for i in items} == {tomorrow}
    client.portal.call(container.posting_agent.tick)  # already done for tomorrow
    time.sleep(0.5)
    assert len(alice.get("/api/agent/feed").json()) == 2


def test_agent_off_makes_nothing(client, container):
    alice = signup(client, "a6-alice@example.com")
    _save(alice, enabled=False, generate_at="00:00")
    client.portal.call(container.posting_agent.tick)
    time.sleep(0.3)
    assert alice.get("/api/agent/feed").json() == []


def test_other_users_cannot_touch_my_feed(client):
    alice, bob = signup(client, "a7-alice@example.com"), signup(client, "a7-bob@example.com")
    _save(alice)
    alice.post("/api/agent/plan-now", headers=CSRF)
    first, _ = _wait_feed_ready(alice, 2)
    assert bob.get("/api/agent/feed").json() == []
    for action in ("feed/{id}/keep", "feed/{id}/skip", "queue/{id}/post-now"):
        assert bob.post("/api/agent/" + action.format(id=first["execution_id"]), headers=CSRF).status_code == 404


def test_plan_now_needs_a_brand(client):
    alice = signup(client, "a8-alice@example.com")
    assert alice.post("/api/agent/plan-now", headers=CSRF).status_code == 409
    status = alice.get("/api/agent/status").json()
    assert status["has_brand"] is False and status["feed_count"] == 0


def test_queue_includes_upcoming_schedule_runs(client):
    import json
    alice = signup(client, "a9-alice@example.com")
    r = alice.post("/api/posts/create", data={"topic": "Weekly tips", "platforms": ["linkedin"], "recurrence": "daily",
                                              "start_date": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"),
                                              "preferences": json.dumps({"image_mode": "none"})}, headers=CSRF)
    assert r.status_code == 201, r.text
    queue = alice.get("/api/agent/queue?days=7").json()
    assert any(q["kind"] == "schedule" and q["title"] == "Weekly tips" for q in queue)
