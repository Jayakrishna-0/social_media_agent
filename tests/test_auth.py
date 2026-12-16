"""Step 2: sign up, log in, log out, sessions, CSRF and the API-key (owner) login."""
from fastapi.testclient import TestClient

from conftest import FakeMailer, CSRF, admin_headers, signup, stored_text
from app.storage.base_storage import Collection


def test_requests_without_login_are_rejected(client):
    assert client.get("/api/posts").status_code == 401
    assert client.get("/api/connectors/status").status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/health").status_code == 200  # probes stay open


def test_signup_logs_in_and_me_returns_the_user(client):
    alice = signup(client, "Alice@Example.com")
    me = alice.get("/api/auth/me").json()
    assert me["email"] == "alice@example.com"  # stored lower-case
    assert me["is_owner"] is False
    assert alice.get("/api/posts").status_code == 200


def test_signup_validation(client):
    def try_signup(email, password):
        return client.post("/api/auth/signup", json={"email": email, "password": password}, headers=CSRF)

    assert try_signup("not-an-email", "password123").status_code == 422
    assert try_signup("bob@example.com", "short").status_code == 422
    assert try_signup("bob@example.com", "password123").status_code == 202  # code emailed
    signup(client, "carl@example.com")  # verified account
    assert try_signup("CARL@example.com", "password123").status_code == 422  # duplicate, case-insensitive


def test_login_with_right_and_wrong_password(client):
    signup(client, "carol@example.com", "correct-horse")
    browser = TestClient(client.app)
    bad = browser.post("/api/auth/login", json={"email": "carol@example.com", "password": "wrong-pass"}, headers=CSRF)
    assert bad.status_code == 401
    unknown = browser.post("/api/auth/login", json={"email": "nobody@example.com", "password": "whatever1"}, headers=CSRF)
    assert unknown.status_code == 401
    ok = browser.post("/api/auth/login", json={"email": "carol@example.com", "password": "correct-horse"}, headers=CSRF)
    assert ok.status_code == 200
    assert browser.get("/api/auth/me").json()["email"] == "carol@example.com"


def test_password_is_hashed_and_composio_id_is_not_the_email(client, container):
    signup(client, "dave@example.com", "secret-pass-1")
    raw = stored_text(client, container, Collection.USERS)
    assert "secret-pass-1" not in raw
    assert "scrypt$" in raw
    user = client.portal.call(container.users.by_email, "dave@example.com")
    assert user.composio_user_id.startswith("u_") and "dave" not in user.composio_user_id


def test_logout_ends_every_session(client):
    alice = signup(client, "erin@example.com")
    second_device = TestClient(client.app)
    second_device.post("/api/auth/login", json={"email": "erin@example.com", "password": "password123"}, headers=CSRF)
    assert second_device.get("/api/auth/me").status_code == 200
    stolen_cookie = alice.cookies.get("sps_session")
    assert alice.post("/api/auth/logout", headers=CSRF).status_code == 204
    assert second_device.get("/api/auth/me").status_code == 401
    replay = TestClient(client.app, cookies={"sps_session": stolen_cookie})
    assert replay.get("/api/auth/me").status_code == 401


def test_tampered_cookie_is_rejected(client):
    alice = signup(client, "frank@example.com")
    token = alice.cookies.get("sps_session")
    body, signature = token.split(".")
    forged = TestClient(client.app, cookies={"sps_session": body + "." + signature[:-2] + "AA"})
    assert forged.get("/api/auth/me").status_code == 401


def test_cookie_requests_that_change_things_need_the_csrf_header(client):
    alice = signup(client, "grace@example.com")
    assert alice.post("/api/connectors/linkedin/disconnect").status_code == 403
    assert alice.post("/api/connectors/linkedin/disconnect", headers=CSRF).status_code == 200
    login = TestClient(client.app).post("/api/auth/login", json={"email": "grace@example.com", "password": "password123"})
    assert login.status_code == 403


def test_api_key_logs_in_as_the_owner(client):
    me = client.get("/api/auth/me", headers=admin_headers()).json()
    assert me["is_owner"] is True
    assert client.get("/api/auth/me", headers={"X-API-Key": "wrong"}).status_code == 401


def test_signup_can_be_closed(tmp_path):
    from conftest import fake_runner, make_settings
    from app.dependencies import build_container
    from app.main import create_app

    settings = make_settings(tmp_path, allow_signup=False)
    container = build_container(settings, runner=fake_runner, image_provider=None, video_generator=None, mailer=FakeMailer())
    with TestClient(create_app(settings, container)) as c:
        r = c.post("/api/auth/signup", json={"email": "x@example.com", "password": "password123"}, headers=CSRF)
        assert r.status_code == 403


def test_login_attempts_are_rate_limited(tmp_path):
    from conftest import fake_runner, make_settings
    from app.dependencies import build_container
    from app.main import create_app

    settings = make_settings(tmp_path, login_attempts_per_minute=3)
    container = build_container(settings, runner=fake_runner, image_provider=None, video_generator=None, mailer=FakeMailer())
    with TestClient(create_app(settings, container)) as c:
        codes = [c.post("/api/auth/login", json={"email": "a@b.co", "password": "password1"}, headers=CSRF).status_code
                 for _ in range(4)]
        assert codes == [401, 401, 401, 429]

