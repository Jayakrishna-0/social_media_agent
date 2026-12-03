"""Steps 3 and 6 through the API: per-user connect/disconnect, status cache, locks and rate limits."""
from fastapi.testclient import TestClient

from app.schemas.input_schema import Platform
from conftest import FakeMailer, CSRF, create_post, fake_runner, make_settings, signup


def _states(browser, refresh=False):
    url = "/api/connectors/status" + ("?refresh=true" if refresh else "")
    return {s["platform"]: s["state"] for s in browser.get(url).json()}


def test_disconnect_affects_only_that_user(client):
    alice, bob = signup(client, "c-alice@example.com"), signup(client, "c-bob@example.com")
    assert _states(alice)["linkedin"] == "CONNECTED"
    r = alice.post("/api/connectors/linkedin/disconnect", headers=CSRF)
    assert r.status_code == 200 and r.json()["state"] == "NOT_CONNECTED"
    assert _states(alice)["linkedin"] == "NOT_CONNECTED"  # the cache was dropped after the change
    assert _states(bob)["linkedin"] == "CONNECTED"

    # alice's next post fails on LinkedIn, bob's goes out
    failed = create_post(alice)
    assert failed["status"] == "FAILED"
    assert create_post(bob)["status"] == "COMPLETED"

    r = alice.post("/api/connectors/linkedin/connect", json={}, headers=CSRF)
    assert r.status_code == 200 and r.json()["status"]["state"] == "CONNECTED"
    assert _states(alice)["linkedin"] == "CONNECTED"


def test_status_is_cached_per_user_and_refresh_bypasses_it(client, container):
    alice = signup(client, "cache@example.com")
    calls = {"n": 0}
    linkedin = container.connectors[Platform.LINKEDIN]
    original = linkedin.check_status

    async def counting():
        calls["n"] += 1
        return await original()

    linkedin.check_status = counting
    _states(alice)
    _states(alice)
    assert calls["n"] == 1  # second view served from the cache
    _states(alice, refresh=True)
    assert calls["n"] == 2
    alice.get("/api/connectors/status?platform=linkedin&refresh=true")  # one app only
    assert calls["n"] == 3
    one = alice.get("/api/connectors/status?platform=twitter").json()
    assert [s["platform"] for s in one] == ["twitter"]
    assert calls["n"] == 3


def test_connect_and_disconnect_are_rate_limited_per_user(tmp_path):
    settings = make_settings(tmp_path, connect_actions_per_minute=3)
    from app.dependencies import build_container
    from app.main import create_app

    container = build_container(settings, runner=fake_runner, image_provider=None, video_generator=None, mailer=FakeMailer())
    with TestClient(create_app(settings, container)) as c:
        alice, bob = signup(c, "rl-alice@example.com"), signup(c, "rl-bob@example.com")
        codes = [alice.post("/api/connectors/linkedin/disconnect", headers=CSRF).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        assert bob.post("/api/connectors/linkedin/disconnect", headers=CSRF).status_code == 200  # own budget


def test_one_connect_or_disconnect_at_a_time(client, container):
    import asyncio

    alice = signup(client, "lock@example.com")
    linkedin = container.connectors[Platform.LINKEDIN]
    original = linkedin.disconnect
    gate = {"event": None}

    async def slow_disconnect():
        gate["event"] = asyncio.Event()
        await gate["event"].wait()
        return await original()

    linkedin.disconnect = slow_disconnect

    from app.api import connectors as connectors_api
    from app.auth.context import as_user

    user = client.portal.call(container.users.by_email, "lock@example.com").context()

    async def run_both():
        with as_user(user):
            first = asyncio.create_task(connectors_api.disconnect_platform(Platform.LINKEDIN, user, container))
            while gate["event"] is None:
                await asyncio.sleep(0.01)
            try:
                await connectors_api.disconnect_platform(Platform.LINKEDIN, user, container)
                second = 200
            except Exception as exc:  # HTTPException
                second = getattr(exc, "status_code", None)
            gate["event"].set()
            await first
            return second

    assert client.portal.call(run_both) == 409
    linkedin.disconnect = original
    assert _states(alice, refresh=True)["linkedin"] == "NOT_CONNECTED"
