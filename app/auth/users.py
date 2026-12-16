"""User accounts, password hashing and signed session tokens (standard library only)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from app.auth.context import OWNER_USER_ID, UserContext
from app.config import Settings
from app.schemas.post_schema import utcnow
from app.storage.base_storage import BaseStorage, Collection, Items
from app.storage.json_storage import to_record
from app.utils.logger import get_logger

log = get_logger(__name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD = 8
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


class UserRecord(BaseModel):
    user_id: str
    email: Optional[str] = None  # None for the owner account (reached with the X-API-Key)
    password_hash: Optional[str] = None
    # The id this user's connections live under in Composio. Random, never the email.
    composio_user_id: str
    session_version: int = 0  # bumped on logout: every session issued before is rejected
    created_at: datetime = Field(default_factory=utcnow)
    # Email verification by one-time code. Accounts made before verification existed count as
    # unverified: they get a code the next time they log in.
    email_verified: bool = False
    otp_hash: Optional[str] = None  # HMAC of the code, never the code itself
    otp_expires_at: float = 0.0
    otp_sent_at: float = 0.0
    otp_attempts: int = 0
    otp_purpose: str = "verify"  # "verify" (confirm the email) or "reset" (forgot password)

    def context(self) -> UserContext:
        return UserContext(user_id=self.user_id, composio_user_id=self.composio_user_id, email=self.email)


class UserView(BaseModel):
    user_id: str
    email: Optional[str] = None
    created_at: datetime


class SignupError(ValueError):
    pass


class VerificationError(ValueError):
    pass


class ResendTooSoonError(ValueError):
    def __init__(self, seconds: int):
        super().__init__(f"Wait {seconds} seconds before asking for a new code")
        self.seconds = seconds


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        # still spend the time, so a missing account is not faster than a wrong password
        hashlib.scrypt(password.encode(), salt=b"0" * 16, **_SCRYPT)
        return False
    _, salt, digest = stored.split("$", 2)
    candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(candidate.hex(), digest)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def load_session_secret(settings: Settings) -> bytes:
    """SESSION_SECRET, else a random one generated once and kept in data/.session_secret."""
    if settings.session_secret and settings.session_secret.get_secret_value().strip():
        return settings.session_secret.get_secret_value().encode()
    if settings.uses_database:  # with PostgreSQL nothing is written into the project folder
        raise RuntimeError("SESSION_SECRET must be set in .env when DATABASE_URL is used")
    path = Path(settings.data_dir) / ".session_secret"
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="utf-8")
        log.info("Generated a session secret in %s", path)
    return path.read_text(encoding="utf-8").strip().encode()


class SessionSigner:
    def __init__(self, secret: bytes, ttl_seconds: int):
        self.secret = secret
        self.ttl = ttl_seconds

    def _sign(self, body: str) -> str:
        return _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())

    def issue(self, user: UserRecord) -> str:
        body = _b64(json.dumps({"u": user.user_id, "v": user.session_version, "e": int(time.time()) + self.ttl}).encode())
        return f"{body}.{self._sign(body)}"

    def read(self, token: str) -> Optional[tuple[str, int]]:
        """(user_id, session_version) of a valid, unexpired token, else None."""
        try:
            body, signature = token.split(".", 1)
            if not hmac.compare_digest(signature, self._sign(body)):
                return None
            data = json.loads(_unb64(body))
            if int(data["e"]) < time.time():
                return None
            return str(data["u"]), int(data["v"])
        except (ValueError, KeyError, TypeError):
            return None


class UserStore:
    def __init__(self, storage: BaseStorage, settings: Settings, secret: bytes = b""):
        self.storage = storage
        self.settings = settings
        self.secret = secret  # keys the code hashes

    def _code_hash(self, user_id: str, code: str) -> str:
        return hmac.new(self.secret, f"otp:{user_id}:{code}".encode(), hashlib.sha256).hexdigest()

    async def ensure_owner(self) -> UserRecord:
        """The owner account: X-API-Key logins and every record saved before accounts existed."""

        def op(items: Items) -> UserRecord:
            raw = items.get(OWNER_USER_ID)
            if raw is None:
                owner = UserRecord(user_id=OWNER_USER_ID, composio_user_id=self.settings.composio_user_id)
            else:
                owner = UserRecord.model_validate(raw)
                owner.composio_user_id = self.settings.composio_user_id  # follows COMPOSIO_USER_ID
            items[OWNER_USER_ID] = to_record(owner)
            return owner

        return await self.storage.mutate(Collection.USERS, op)

    async def get(self, user_id: str) -> Optional[UserRecord]:
        raw = await self.storage.get(Collection.USERS, user_id)
        return UserRecord.model_validate(raw) if raw else None

    async def by_email(self, email: str) -> Optional[UserRecord]:
        email = email.strip().lower()
        for raw in await self.storage.list(Collection.USERS):
            if raw.get("email") == email:
                return UserRecord.model_validate(raw)
        return None

    async def signup(self, email: str, password: str) -> UserRecord:
        email = email.strip().lower()
        if not EMAIL_RE.match(email) or len(email) > 254:
            raise SignupError("Enter a valid email address")
        if len(password) < MIN_PASSWORD:
            raise SignupError(f"Password must be at least {MIN_PASSWORD} characters")
        if len(password) > 256:
            raise SignupError("Password is too long")
        password_hash = hash_password(password)  # outside the storage lock: it is slow on purpose

        verify = self.settings.require_email_verification

        def op(items: Items) -> UserRecord:
            existing = next((raw for raw in items.values() if raw.get("email") == email), None)
            if existing is not None:
                if existing.get("email_verified") or not verify:
                    raise SignupError("An account with this email already exists")
                # Never verified: whoever proves they own the inbox (enters the code) gets the account,
                # so a stranger cannot block a real owner by signing up with their address first.
                user = UserRecord.model_validate(existing)
                user.password_hash = password_hash
                user.session_version += 1
            else:
                user = UserRecord(
                    user_id=f"usr_{uuid.uuid4().hex[:16]}",
                    email=email,
                    password_hash=password_hash,
                    composio_user_id=f"u_{uuid.uuid4().hex}",
                    email_verified=not verify,
                )
            items[user.user_id] = to_record(user)
            return user

        user = await self.storage.mutate(Collection.USERS, op)
        log.info("Created account %s", user.user_id)
        return user

    async def authenticate(self, email: str, password: str) -> Optional[UserRecord]:
        user = await self.by_email(email)
        ok = verify_password(password, user.password_hash if user else None)
        return user if ok and user else None

    async def issue_code(self, user_id: str, purpose: str = "verify") -> str:
        """A new 6-digit code for the account (the previous one stops working). Raises ResendTooSoonError.

        ``purpose`` keeps the two uses apart: a sign-up code cannot reset a password and vice versa.
        """
        code = f"{secrets.randbelow(1_000_000):06d}"
        now = time.time()
        s = self.settings

        def op(items: Items) -> None:
            raw = items.get(user_id)
            if raw is None:
                raise VerificationError("Unknown account")
            wait = int(raw.get("otp_sent_at", 0) + s.otp_resend_seconds - now)
            if wait > 0:
                raise ResendTooSoonError(wait)
            raw.update(otp_hash=self._code_hash(user_id, code), otp_expires_at=now + s.otp_ttl_minutes * 60,
                       otp_sent_at=now, otp_attempts=0, otp_purpose=purpose)

        await self.storage.mutate(Collection.USERS, op)
        return code

    async def forget_code_send(self, user_id: str) -> None:
        """The email could not be sent: allow asking again at once."""

        def op(items: Items) -> None:
            if user_id in items:
                items[user_id].update(otp_sent_at=0.0, otp_hash=None)

        await self.storage.mutate(Collection.USERS, op)

    async def _use_code(self, email: str, code: str, purpose: str, apply) -> UserRecord:
        """Check a code; when right, ``apply(user)`` changes the account and the code is used up.

        Raises VerificationError. Wrong attempts are counted (and saved) even though it raises.
        """
        email = email.strip().lower()
        code = code.strip().replace(" ", "")
        now = time.time()
        max_attempts = self.settings.otp_max_attempts

        def op(items: Items) -> UserRecord:
            raw = next((r for r in items.values() if r.get("email") == email), None)
            if raw is None or not raw.get("otp_hash") or raw.get("otp_purpose", "verify") != purpose:
                raise VerificationError("No code is waiting for this email; ask for a new one")
            user = UserRecord.model_validate(raw)
            if user.otp_expires_at < now:
                raise VerificationError("This code has expired; ask for a new one")
            if user.otp_attempts >= max_attempts:
                raise VerificationError("Too many wrong codes; ask for a new one")
            if not (code.isdigit() and hmac.compare_digest(user.otp_hash, self._code_hash(user.user_id, code))):
                raw["otp_attempts"] = user.otp_attempts + 1
                left = max_attempts - raw["otp_attempts"]
                raise VerificationError("Wrong code" + (f"; {left} attempt(s) left" if left else "; ask for a new one"))
            apply(user)
            user.otp_hash, user.otp_expires_at, user.otp_attempts = None, 0.0, 0
            items[user.user_id] = to_record(user)
            return user

        result: dict[str, object] = {}

        def counted(items: Items) -> None:
            try:
                result["user"] = op(items)
            except VerificationError as exc:
                result["error"] = exc

        await self.storage.mutate(Collection.USERS, counted)
        if "error" in result:
            raise result["error"]  # type: ignore[misc]
        return result["user"]  # type: ignore[return-value]

    async def verify_code(self, email: str, code: str) -> UserRecord:
        """Mark the email verified when ``code`` is right. Raises VerificationError otherwise."""

        def apply(user: UserRecord) -> None:
            user.email_verified = True

        return await self._use_code(email, code, "verify", apply)

    async def reset_password(self, email: str, code: str, new_password: str) -> UserRecord:
        """Set a new password when the emailed reset code is right.

        Every existing session is ended (someone who knew the old password is logged out), and the
        email counts as verified: the code proved the user owns the inbox.
        """
        if len(new_password) < MIN_PASSWORD:
            raise SignupError(f"Password must be at least {MIN_PASSWORD} characters")
        if len(new_password) > 256:
            raise SignupError("Password is too long")
        password_hash = hash_password(new_password)  # slow on purpose: outside the storage lock

        def apply(user: UserRecord) -> None:
            user.password_hash = password_hash
            user.email_verified = True
            user.session_version += 1

        return await self._use_code(email, code, "reset", apply)

    async def end_sessions(self, user_id: str) -> None:
        def op(items: Items) -> None:
            if user_id in items:
                items[user_id]["session_version"] = int(items[user_id].get("session_version", 0)) + 1

        await self.storage.mutate(Collection.USERS, op)
