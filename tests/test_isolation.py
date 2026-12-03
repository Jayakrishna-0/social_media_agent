"""Step 4: each user sees and changes only their own posts, topics, groups, schedules and files."""
import io
import json

from PIL import Image

from app.schemas.input_schema import Platform
from conftest import CSRF, admin_headers, create_post, signup


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (30, 90, 200)).save(buf, format="PNG")
    return buf.getvalue()


def test_posts_are_private_to_their_owner(client, container):
    alice, bob = signup(client, "alice@example.com"), signup(client, "bob@example.com")
    post = create_post(alice, topic="Remote team rituals")
    pid = post["execution_id"]
    assert post["status"] == "COMPLETED"

    assert [p["execution_id"] for p in alice.get("/api/posts").json()["items"]] == [pid]
    assert bob.get("/api/posts").json()["items"] == []
    assert bob.get("/api/posts/history").json() == []
    for path in (f"/api/posts/{pid}", f"/api/posts/status/{pid}"):
        assert alice.get(path).status_code == 200
        assert bob.get(path).status_code == 404
    assert bob.post(f"/api/posts/{pid}/discard", headers=CSRF).status_code == 404
    assert bob.post(f"/api/posts/{pid}/approve", headers=CSRF).status_code == 404

    record = alice.get(f"/api/posts/{pid}").json()
    assert record["user_id"] == alice.get("/api/auth/me").json()["user_id"]


def test_posts_are_published_as_the_user_who_made_them(client, container):
    alice, bob = signup(client, "alice2@example.com"), signup(client, "bob2@example.com")
    create_post(alice)
    create_post(bob)
    published = container.connectors[Platform.LINKEDIN].published
    ids = {alice.get("/api/auth/me").json()["user_id"], bob.get("/api/auth/me").json()["user_id"]}
    assert {item.user_id for item in published} == ids


def test_old_records_belong_to_the_owner(client, container):
    """Records saved before accounts existed (no user_id) stay with the API-key owner."""
    legacy = create_post(client.__class__(client.app, headers=admin_headers()), topic="Legacy topic")
    pid = legacy["execution_id"]

    def strip_owner(items):
        items[pid].pop("user_id", None)

    from app.storage.base_storage import Collection
    client.portal.call(container.storage.mutate, Collection.HISTORY, strip_owner)

    admin = client.__class__(client.app, headers=admin_headers())
    assert admin.get(f"/api/posts/{pid}").status_code == 200
    assert signup(client, "newcomer@example.com").get(f"/api/posts/{pid}").status_code == 404


def test_topics_are_per_user(client):
    alice, bob = signup(client, "t-alice@example.com"), signup(client, "t-bob@example.com")
    created = alice.post("/api/topics", json={"name": "Cloud costs"}, headers=CSRF).json()
    bob.post("/api/topics", json={"name": "Cloud costs"}, headers=CSRF)  # same name: a separate topic
    assert [t["name"] for t in alice.get("/api/topics").json()] == ["Cloud costs"]
    assert len(bob.get("/api/topics").json()) == 1
    assert bob.get("/api/topics").json()[0]["topic_id"] != created["topic_id"]
    assert bob.delete(f"/api/topics/{created['topic_id']}", headers=CSRF).status_code == 404
    assert bob.put("/api/topics", json={"topic_id": created["topic_id"], "name": "Hijacked"}, headers=CSRF).status_code == 404
    assert alice.get("/api/topics").json()[0]["name"] == "Cloud costs"


def test_whatsapp_groups_are_per_user(client):
    alice, bob = signup(client, "w-alice@example.com"), signup(client, "w-bob@example.com")
    alice.get("/api/whatsapp/groups?refresh=true")
    bob.get("/api/whatsapp/groups?refresh=true")  # both are members of the same mock groups
    alice.post("/api/whatsapp/groups/select", json={"group_ids": ["mock-group-1@g.us"]}, headers=CSRF)

    assert [g["group_id"] for g in alice.get("/api/whatsapp/groups/selected").json()] == ["mock-group-1@g.us"]
    assert bob.get("/api/whatsapp/groups/selected").json() == []
    assert len(bob.get("/api/whatsapp/groups?refresh=false").json()["groups"]) == 2

    # disconnecting WhatsApp clears only that user's groups
    assert alice.post("/api/connectors/whatsapp/disconnect", headers=CSRF).status_code == 200
    assert alice.get("/api/whatsapp/groups?refresh=false").json()["groups"] == []
    assert len(bob.get("/api/whatsapp/groups?refresh=false").json()["groups"]) == 2


def test_a_user_cannot_post_to_another_users_groups(client, container):
    alice, bob = signup(client, "g-alice@example.com"), signup(client, "g-bob@example.com")
    alice.get("/api/whatsapp/groups?refresh=true")
    alice.post("/api/whatsapp/groups/select", json={"group_ids": ["mock-group-1@g.us"]}, headers=CSRF)
    # bob never discovered or selected the group, so naming its id does not let him post there
    body = create_post(bob, platforms=("whatsapp",), whatsapp_group_ids="mock-group-1@g.us")
    statuses = {d["destination_id"]: d["status"] for d in bob.get(f"/api/posts/{body['execution_id']}").json()["destination_results"]}
    assert statuses == {"whatsapp:mock-group-1@g.us": "SKIPPED"}
    assert container.connectors[Platform.WHATSAPP].published == []


def test_schedules_are_private(client):
    alice, bob = signup(client, "s-alice@example.com"), signup(client, "s-bob@example.com")
    r = alice.post("/api/posts/create", data={
        "topic": "Weekly product tips", "platforms": ["linkedin"], "recurrence": "daily", "start_date": "2099-01-01",
        "preferences": json.dumps({"image_mode": "none"}),
    }, headers=CSRF)
    assert r.status_code == 201, r.text
    sid = r.json()["schedule"]["schedule_id"]
    assert [s["schedule_id"] for s in alice.get("/api/schedules").json()] == [sid]
    assert bob.get("/api/schedules").json() == []
    assert bob.get(f"/api/schedules/{sid}").status_code == 404
    assert bob.post(f"/api/schedules/{sid}/pause", headers=CSRF).status_code == 404
    assert bob.delete(f"/api/schedules/{sid}", headers=CSRF).status_code == 404
    assert bob.put(f"/api/schedules/{sid}", json={"platforms": ["twitter"]}, headers=CSRF).status_code == 404
    assert alice.get(f"/api/schedules/{sid}").json()["status"] == "ACTIVE"


def test_uploaded_and_generated_files_are_private(client):
    alice, bob = signup(client, "m-alice@example.com"), signup(client, "m-bob@example.com")
    r = alice.post("/api/posts/create", data={
        "text": "Our new office is open", "platforms": ["linkedin"],
        "preferences": json.dumps({"image_mode": "reuse_uploaded"}),
    }, files={"image": ("photo.png", _png(), "image/png")}, headers=CSRF)
    assert r.status_code == 200, r.text
    name = alice.get(f"/api/posts/{r.json()['execution_id']}").json()["uploaded_image"]
    assert alice.get(f"/api/media/uploads/{name}").status_code == 200
    assert bob.get(f"/api/media/uploads/{name}").status_code == 404
