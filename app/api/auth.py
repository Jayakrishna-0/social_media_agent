"""Login: sign up, verify the email with a one-time code, log in, log out, who am I.

The session is an httpOnly signed cookie, issued only once the email is verified (when
REQUIRE_EMAIL_VERIFICATION is on, the default).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.auth.mailer import MailNotConfiguredError, MailSendError
from app.auth.users import ResendTooSoonError, SignupError, UserRecord, UserView, VerificationError
from app.dependencies import (
    CSRF_HEADER,
    HTTP_422,
    SESSION_COOKIE,
    AppContainer,
    get_container,
    get_current_user,
    login_rate_limit,
)
from app.auth.context import UserContext

router = APIRouter(prefix="/api/auth", tags=["auth"])


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class CodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=4, max_length=12)


class ResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=4, max_length=12)
    password: str = Field(min_length=1, max_length=256)


class ResendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)


class MeResponse(BaseModel):
    user_id: str
    email: str | None = None
    is_owner: bool = False


def _start_session(response: Response, container: AppContainer, user: UserRecord) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        container.sessions.issue(user),
        max_age=container.settings.session_ttl_hours * 3600,
        httponly=True,
        secure=container.settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


def _require_csrf(request: Request) -> None:
    if not request.headers.get(CSRF_HEADER):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing {CSRF_HEADER} header")


def _view(user: UserRecord) -> UserView:
    return UserView(user_id=user.user_id, email=user.email, created_at=user.created_at)


async def _send_code(container: AppContainer, user: UserRecord, purpose: str = "verify") -> None:
    """Email a fresh code. Raises HTTPException when it cannot be sent."""
    try:
        code = await container.users.issue_code(user.user_id, purpose)
    except ResendTooSoonError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc)) from exc
    try:
        await container.mailer.send_code(user.email, code, container.settings.otp_ttl_minutes, purpose)
    except (MailNotConfiguredError, MailSendError) as exc:
        await container.users.forget_code_send(user.user_id)  # let them retry at once
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc


def _needs_code(email: str, message: str, status_code: int) -> JSONResponse:
    """The browser shows the code screen when it sees ``verification_required``."""
    return JSONResponse(status_code=status_code,
                        content={"detail": message, "verification_required": True, "email": email})


@router.post("/signup", response_model=UserView, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(login_rate_limit)])
async def signup(body: Credentials, request: Request, response: Response, container: AppContainer = Depends(get_container)):
    """Create an account. With verification on, nothing is logged in yet: a code is emailed (202)."""
    _require_csrf(request)
    if not container.settings.allow_signup:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign-up is closed")
    try:
        user = await container.users.signup(body.email, body.password)
    except SignupError as exc:
        raise HTTPException(HTTP_422, str(exc)) from exc
    if not container.settings.require_email_verification:
        _start_session(response, container, user)
        return _view(user)
    await _send_code(container, user)
    return _needs_code(user.email, f"We sent a 6-digit code to {user.email}", status.HTTP_202_ACCEPTED)


@router.post("/login", response_model=UserView, dependencies=[Depends(login_rate_limit)])
async def login(body: Credentials, request: Request, response: Response, container: AppContainer = Depends(get_container)):
    _require_csrf(request)
    user = await container.users.authenticate(body.email, body.password)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    if container.settings.require_email_verification and not user.email_verified:
        # right password, unverified email: send a code (unless one went out a moment ago)
        try:
            await _send_code(container, user)
            message = f"Verify your email first: we sent a 6-digit code to {user.email}"
        except HTTPException as exc:
            if exc.status_code != status.HTTP_429_TOO_MANY_REQUESTS:
                raise
            message = f"Verify your email first: enter the code we sent to {user.email}"
        return _needs_code(user.email, message, status.HTTP_403_FORBIDDEN)
    _start_session(response, container, user)
    return _view(user)


@router.post("/verify", response_model=UserView, dependencies=[Depends(login_rate_limit)])
async def verify(body: CodeRequest, request: Request, response: Response, container: AppContainer = Depends(get_container)):
    """Check the emailed code; on success the email is verified and the user is logged in."""
    _require_csrf(request)
    try:
        user = await container.users.verify_code(body.email, body.code)
    except VerificationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    _start_session(response, container, user)
    return _view(user)


@router.post("/resend", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(login_rate_limit)])
async def resend(body: ResendRequest, request: Request, container: AppContainer = Depends(get_container)):
    """Email a new code. Answers the same whether or not the address has an account."""
    _require_csrf(request)
    user = await container.users.by_email(body.email)
    if user is not None and user.email and not user.email_verified:
        await _send_code(container, user, "verify")


@router.post("/forgot", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(login_rate_limit)])
async def forgot_password(body: ResendRequest, request: Request, container: AppContainer = Depends(get_container)):
    """Email a password-reset code. Answers the same whether or not the address has an account."""
    _require_csrf(request)
    user = await container.users.by_email(body.email)
    if user is not None and user.email:
        await _send_code(container, user, "reset")


@router.post("/reset", response_model=UserView, dependencies=[Depends(login_rate_limit)])
async def reset_password(body: ResetRequest, request: Request, response: Response,
                         container: AppContainer = Depends(get_container)):
    """Set a new password with the emailed code, end every other session, and log in."""
    _require_csrf(request)
    try:
        user = await container.users.reset_password(body.email, body.code, body.password)
    except SignupError as exc:  # password too short / too long
        raise HTTPException(HTTP_422, str(exc)) from exc
    except VerificationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    _start_session(response, container, user)
    return _view(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, user: UserContext = Depends(get_current_user),
                 container: AppContainer = Depends(get_container)):
    """Log out everywhere: every session this account has is ended."""
    if not user.is_owner:
        await container.users.end_sessions(user.user_id)
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me", response_model=MeResponse)
async def me(user: UserContext = Depends(get_current_user)):
    return MeResponse(user_id=user.user_id, email=user.email, is_owner=user.is_owner)
