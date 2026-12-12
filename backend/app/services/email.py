"""Outgoing email for notifications and digests.

Email is optional: with no SMTP_HOST configured, the sender is disabled and notifications stay
in the app. Messages contain only what in-app notifications contain (titles, counts, links),
never resume content, answers or contact details.
"""

import asyncio
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str


class EmailSender(Protocol):
    enabled: bool

    async def send(self, message: OutgoingEmail) -> None: ...


class DisabledSender:
    enabled = False

    async def send(self, message: OutgoingEmail) -> None:
        raise RuntimeError("Email is not configured (set SMTP_HOST)")


class SmtpSender:
    enabled = True

    def __init__(self, host: str, port: int, username: str | None, password: str | None,
                 sender: str, starttls: bool, timeout: float = 20.0) -> None:
        self.host, self.port, self.username, self.password = host, port, username, password
        self.sender, self.starttls, self.timeout = sender, starttls, timeout

    def _send_blocking(self, message: OutgoingEmail) -> None:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.sender, message.to, message.subject
        msg.set_content(message.text)
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
            if self.starttls:
                smtp.starttls(context=ssl.create_default_context())
            if self.username and self.password:
                smtp.login(self.username, self.password)
            smtp.send_message(msg)

    async def send(self, message: OutgoingEmail) -> None:
        await asyncio.to_thread(self._send_blocking, message)


def get_email_sender() -> EmailSender:
    s = get_settings()
    if not s.smtp_host:
        return DisabledSender()
    return SmtpSender(s.smtp_host, s.smtp_port, s.smtp_username or None,
                      s.smtp_password.get_secret_value() or None, s.smtp_from, s.smtp_starttls)
