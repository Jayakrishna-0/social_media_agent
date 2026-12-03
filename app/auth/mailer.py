"""Sending the verification code by email over SMTP (Gmail by default)."""
from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from typing import Protocol

from app.config import Settings
from app.utils.logger import get_logger

log = get_logger(__name__)


class MailNotConfiguredError(RuntimeError):
    pass


class MailSendError(RuntimeError):
    pass


class Mailer(Protocol):
    async def send_code(self, to: str, code: str, minutes: int, purpose: str = "verify") -> None: ...


_WORDING = {
    # purpose: (kind of code, what it is for, who should ignore it)
    "verify": ("verification", "Enter it on the sign-in page to verify your email.",
               "If you did not try to sign up or log in, ignore this email."),
    "reset": ("password reset", "Enter it on the sign-in page to choose a new password.",
              "If you did not ask to reset your password, ignore this email: your password stays the same."),
}


def code_email(settings: Settings, to: str, code: str, minutes: int, purpose: str = "verify") -> EmailMessage:
    kind, use, ignore = _WORDING.get(purpose, _WORDING["verify"])
    msg = EmailMessage()
    sender = settings.smtp_from or settings.smtp_username or ""
    msg["From"] = formataddr((settings.smtp_from_name, sender))
    msg["To"] = to
    msg["Subject"] = f"{code} is your {settings.smtp_from_name} {kind} code"
    msg.set_content(f"Your {kind} code is: {code}\n\n{use} It expires in {minutes} minutes.\n\n{ignore}")
    msg.add_alternative(
        f"""<div style="font-family:Arial,sans-serif;font-size:15px;color:#1f2433">
<p>Your {kind} code is:</p>
<p style="font-size:30px;font-weight:bold;letter-spacing:6px;margin:12px 0">{code}</p>
<p>{use} It expires in {minutes} minutes.</p>
<p style="color:#5d6478;font-size:13px">{ignore}</p>
</div>""",
        subtype="html",
    )
    return msg


class SmtpMailer:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def configured(self) -> bool:
        s = self.settings
        return bool(s.smtp_host and s.smtp_username and s.smtp_password and s.smtp_password.get_secret_value().strip())

    def _send_sync(self, msg: EmailMessage) -> None:
        s = self.settings
        password = s.smtp_password.get_secret_value().replace(" ", "")  # Gmail shows app passwords in groups of 4
        context = ssl.create_default_context()
        if s.smtp_port == 465:
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds, context=context) as smtp:
                smtp.login(s.smtp_username, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds) as smtp:
                smtp.starttls(context=context)
                smtp.login(s.smtp_username, password)
                smtp.send_message(msg)

    async def send_code(self, to: str, code: str, minutes: int, purpose: str = "verify") -> None:
        if not self.configured:
            raise MailNotConfiguredError("Email sending is not set up on the server (SMTP_USERNAME / SMTP_PASSWORD)")
        try:
            await asyncio.to_thread(self._send_sync, code_email(self.settings, to, code, minutes, purpose))
        except smtplib.SMTPAuthenticationError as exc:
            log.error("SMTP login failed (%s). For Gmail use an App Password, not the account password.", exc.smtp_code)
            raise MailSendError("The verification email could not be sent (mail server login failed)") from exc
        except (smtplib.SMTPException, OSError) as exc:
            log.error("Sending the verification email failed: %s", exc.__class__.__name__)
            raise MailSendError("The verification email could not be sent; try again in a moment") from exc
        log.info("Sent a verification code email")
