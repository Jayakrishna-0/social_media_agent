"""Email verification with a one-time code (OTP) sent by email."""
import time

from fastapi.testclient import TestClient

from conftest import CSRF, FakeMailer, fake_runner, make_settings, signup, stored_text
from app.storage.base_storage import Collection


def _signup(client, email, password="password123"):
    return client.post("/api/auth/signup", json={"email": email, "password": password}, headers=CSRF)


def _code(client, email):
    return client.app.state.container.mailer.last_code(email)


def test_signup_sends_a_code_and_does_not_log_in(client):
    r = _signup(client, "new@example.com")
    assert r.status_code == 202
    assert r.json()["verification_required"] is True
    assert "sps_session" not in r.cookies
    code = _code(client, "new@example.com")
    assert len(code) == 6 and code.isdigit()
    assert client.get("/api/auth/me").status_code == 401  # not logged in yet


def test_right_code_verifies_and_logs_in(client):
    _signup(client, "ok@example.com")
    r = client.post("/api/auth/verify", json={"email": "ok@example.com", "code": _code(client, "ok@example.com")}, headers=CSRF)
    assert r.status_code == 200
    assert client.get("/api/auth/me").json()["email"] == "ok@example.com"
    # the code is single use
    again = client.post("/api/auth/verify", json={"email": "ok@example.com", "code": _code(client, "ok@example.com")}, headers=CSRF)
    assert again.status_code == 400


def test_wrong_codes_are_limited(client):
    _signup(client, "guess@example.com")
    real = _code(client, "guess@example.com")
    wrong = "000000" if real != "000000" else "111111"
    codes = [client.post("/api/auth/verify", json={"email": "guess@example.com", "code": wrong}, headers=CSRF)
             for _ in range(5)]
    assert all(r.status_code == 400 for r in codes)
    assert "ask for a new one" in codes[-1].json()["detail"]
    # after 5 wrong tries even the right code no longer works
    late = client.post("/api/auth/verify", json={"email": "guess@example.com", "code": real}, headers=CSRF)
    assert late.status_code == 400 and "Too many" in late.json()["detail"]


def test_expired_code_is_refused(client, container):
    _signup(client, "late@example.com")
    code = _code(client, "late@example.com")
    user = client.portal.call(container.users.by_email, "late@example.com")

    from app.storage.base_storage import Collection

    def expire(items):
        items[user.user_id]["otp_expires_at"] = time.time() - 1

    client.portal.call(container.storage.mutate, Collection.USERS, expire)
    r = client.post("/api/auth/verify", json={"email": "late@example.com", "code": code}, headers=CSRF)
    assert r.status_code == 400 and "expired" in r.json()["detail"]


def test_code_is_stored_hashed(client, container):
    _signup(client, "hash@example.com")
    raw = stored_text(client, container, Collection.USERS)
    assert _code(client, "hash@example.com") not in raw


def test_resend_waits_between_codes_and_replaces_the_old_one(client, container):
    _signup(client, "resend@example.com")
    first = _code(client, "resend@example.com")
    r = client.post("/api/auth/resend", json={"email": "resend@example.com"}, headers=CSRF)
    assert r.status_code == 429  # one code per minute

    from app.storage.base_storage import Collection
    user = client.portal.call(container.users.by_email, "resend@example.com")

    def long_ago(items):
        items[user.user_id]["otp_sent_at"] = time.time() - 120

    client.portal.call(container.storage.mutate, Collection.USERS, long_ago)
    assert client.post("/api/auth/resend", json={"email": "resend@example.com"}, headers=CSRF).status_code == 204
    second = _code(client, "resend@example.com")
    if second != first:
        old = client.post("/api/auth/verify", json={"email": "resend@example.com", "code": first}, headers=CSRF)
        assert old.status_code == 400
    assert client.post("/api/auth/verify", json={"email": "resend@example.com", "code": second}, headers=CSRF).status_code == 200


def test_resend_does_not_reveal_unknown_emails(client):
    r = client.post("/api/auth/resend", json={"email": "nobody@example.com"}, headers=CSRF)
    assert r.status_code == 204
    assert client.app.state.container.mailer.sent == []


def test_unverified_login_is_refused_and_gets_a_code(client, container):
    _signup(client, "unverified@example.com")
    browser = TestClient(client.app)
    r = browser.post("/api/auth/login", json={"email": "unverified@example.com", "password": "password123"}, headers=CSRF)
    assert r.status_code == 403
    assert r.json()["verification_required"] is True
    assert "sps_session" not in r.cookies
    # wrong password does not reveal anything or send a code
    sent = len(container.mailer.sent)
    bad = browser.post("/api/auth/login", json={"email": "unverified@example.com", "password": "wrong-pass1"}, headers=CSRF)
    assert bad.status_code == 401 and len(container.mailer.sent) == sent


def test_unverified_email_can_be_claimed_by_the_real_owner(client):
    """A stranger signing up with someone's address first cannot keep it: the inbox owner wins."""
    _signup(client, "victim@example.com", "stranger-pass")
    owner = TestClient(client.app)
    client.app.state.container.users.settings.otp_resend_seconds = 0
    assert owner.post("/api/auth/signup", json={"email": "victim@example.com", "password": "owner-pass1"}, headers=CSRF).status_code == 202
    owner.post("/api/auth/verify", json={"email": "victim@example.com", "code": _code(client, "victim@example.com")}, headers=CSRF)
    stranger = TestClient(client.app)
    assert stranger.post("/api/auth/login", json={"email": "victim@example.com", "password": "stranger-pass"}, headers=CSRF).status_code == 401
    assert owner.get("/api/auth/me").json()["email"] == "victim@example.com"


def test_mail_failure_is_reported_and_can_be_retried(client, container):
    container.mailer.fail = True
    r = _signup(client, "smtpdown@example.com")
    assert r.status_code == 503
    container.mailer.fail = False
    assert client.post("/api/auth/resend", json={"email": "smtpdown@example.com"}, headers=CSRF).status_code == 204


def test_old_session_of_an_unverified_account_does_not_work(client, container):
    browser = signup(client, "was-ok@example.com")
    user = client.portal.call(container.users.by_email, "was-ok@example.com")

    from app.storage.base_storage import Collection

    def unverify(items):
        items[user.user_id]["email_verified"] = False

    client.portal.call(container.storage.mutate, Collection.USERS, unverify)
    assert browser.get("/api/auth/me").status_code == 401


def test_verification_can_be_turned_off(tmp_path):
    from app.dependencies import build_container
    from app.main import create_app

    settings = make_settings(tmp_path, require_email_verification=False)
    mailer = FakeMailer()
    container = build_container(settings, runner=fake_runner, image_provider=None, video_generator=None, mailer=mailer)
    with TestClient(create_app(settings, container)) as c:
        r = c.post("/api/auth/signup", json={"email": "x@example.com", "password": "password123"}, headers=CSRF)
        assert r.status_code == 201 and mailer.sent == []
        assert c.get("/api/auth/me").status_code == 200


def test_gmail_message_and_missing_settings(tmp_path):
    import asyncio

    from app.auth.mailer import MailNotConfiguredError, SmtpMailer, code_email

    settings = make_settings(tmp_path, smtp_username="studio@gmail.com", smtp_password="abcd efgh ijkl mnop")
    msg = code_email(settings, "to@example.com", "123456", 10)
    assert msg["To"] == "to@example.com" and "123456" in msg["Subject"]
    assert "studio@gmail.com" in msg["From"]
    assert SmtpMailer(settings).configured

    unset = SmtpMailer(make_settings(tmp_path, smtp_username=None, smtp_password=None))
    try:
        asyncio.run(unset.send_code("to@example.com", "123456", 10))
        raise AssertionError("should have raised")
    except MailNotConfiguredError:
        pass


# --- forgot password ------------------------------------------------------------------------------
def test_forgot_password_resets_with_the_emailed_code(client):
    old_device = signup(client, "forgetful@example.com", "old-password1")
    client.app.state.container.users.settings.otp_resend_seconds = 0  # sign-up just sent a code
    browser = TestClient(client.app)
    assert browser.post("/api/auth/forgot", json={"email": "forgetful@example.com"}, headers=CSRF).status_code == 204
    code = _code(client, "forgetful@example.com")
    r = browser.post("/api/auth/reset", json={"email": "forgetful@example.com", "code": code, "password": "new-password1"},
                     headers=CSRF)
    assert r.status_code == 200
    assert browser.get("/api/auth/me").json()["email"] == "forgetful@example.com"  # logged in
    assert old_device.get("/api/auth/me").status_code == 401  # other sessions ended
    login = lambda pw: TestClient(client.app).post(  # noqa: E731
        "/api/auth/login", json={"email": "forgetful@example.com", "password": pw}, headers=CSRF).status_code
    assert login("old-password1") == 401
    assert login("new-password1") == 200


def test_forgot_password_does_not_reveal_unknown_emails(client):
    r = client.post("/api/auth/forgot", json={"email": "ghost@example.com"}, headers=CSRF)
    assert r.status_code == 204
    assert client.app.state.container.mailer.sent == []


def test_reset_needs_the_right_code_and_a_valid_password(client):
    signup(client, "careful@example.com", "first-password")
    client.app.state.container.users.settings.otp_resend_seconds = 0
    client.post("/api/auth/forgot", json={"email": "careful@example.com"}, headers=CSRF)
    code = _code(client, "careful@example.com")
    wrong = "000000" if code != "000000" else "111111"
    bad = client.post("/api/auth/reset", json={"email": "careful@example.com", "code": wrong, "password": "new-password1"}, headers=CSRF)
    assert bad.status_code == 400
    short = client.post("/api/auth/reset", json={"email": "careful@example.com", "code": code, "password": "short"}, headers=CSRF)
    assert short.status_code == 422
    ok = client.post("/api/auth/reset", json={"email": "careful@example.com", "code": code, "password": "new-password1"}, headers=CSRF)
    assert ok.status_code == 200
    again = client.post("/api/auth/reset", json={"email": "careful@example.com", "code": code, "password": "other-pass1"}, headers=CSRF)
    assert again.status_code == 400  # single use


def test_signup_code_cannot_reset_a_password_and_reset_code_cannot_verify(client):
    _signup(client, "mixed@example.com")
    signup_code = _code(client, "mixed@example.com")
    r = client.post("/api/auth/reset", json={"email": "mixed@example.com", "code": signup_code, "password": "new-password1"}, headers=CSRF)
    assert r.status_code == 400

    client.app.state.container.users.settings.otp_resend_seconds = 0
    client.post("/api/auth/forgot", json={"email": "mixed@example.com"}, headers=CSRF)
    reset_code = _code(client, "mixed@example.com")
    assert client.post("/api/auth/verify", json={"email": "mixed@example.com", "code": reset_code}, headers=CSRF).status_code == 400


def test_reset_also_verifies_an_unverified_email(client):
    """The reset code proves the inbox, so a never-verified account becomes verified."""
    _signup(client, "neververified@example.com")
    client.app.state.container.users.settings.otp_resend_seconds = 0
    client.post("/api/auth/forgot", json={"email": "neververified@example.com"}, headers=CSRF)
    code = _code(client, "neververified@example.com")
    r = client.post("/api/auth/reset", json={"email": "neververified@example.com", "code": code, "password": "brand-new-pass"}, headers=CSRF)
    assert r.status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_reset_email_wording():
    from app.auth.mailer import code_email
    from conftest import make_settings
    import tempfile
    from pathlib import Path

    msg = code_email(make_settings(Path(tempfile.mkdtemp())), "a@example.com", "654321", 10, "reset")
    assert "password reset" in msg["Subject"] and "654321" in msg["Subject"]
