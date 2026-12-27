"""Phone push alerts through ntfy (https://ntfy.sh or a self-hosted ntfy server).

Each user may save one ntfy topic URL (and an access token for a protected topic). The URL
and token are stored encrypted. Push text is exactly the in-app notification text: job
titles, companies, counts and a link into the app, never resume content, answers or contact
details. Anyone who knows a topic URL on the public ntfy.sh server can read it, so the
dashboard suggests a long random topic name.
"""

import base64
import ipaddress
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from app.core.logging import get_logger

log = get_logger(__name__)

# Notifications that mean "act now" ring the phone; the rest arrive quietly.
URGENT_TYPES = {"manual_action_needed", "questions_needed", "approval_needed",
                "submission_uncertain", "application_failed", "interview_soon"}
TAGS = {"applied": "white_check_mark", "digest": "clipboard", "new_matches": "mag",
        "interview_soon": "calendar", "application_failed": "x", "test": "bell"}


class PushUrlError(ValueError):
    pass


def validate_push_url(url: str) -> str:
    """An https URL with a topic path, on a named host or a public IP address. The server
    sends requests to this URL, so private and loopback addresses are refused."""
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise PushUrlError("Use an https:// ntfy topic URL, like https://ntfy.sh/your-topic")
    if parts.username or parts.password:
        raise PushUrlError("Put the access token in its own field, not in the URL")
    if parts.path.strip("/") == "" or parts.query or parts.fragment:
        raise PushUrlError("The URL needs a topic name, like https://ntfy.sh/your-topic")
    host = parts.hostname
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise PushUrlError("Use a public ntfy server address") from None
    else:
        if not ip.is_global:
            raise PushUrlError("Use a public ntfy server address")
    return url


@dataclass(frozen=True)
class PushMessage:
    title: str
    text: str
    click_url: str | None = None
    urgent: bool = False
    tag: str | None = None


class PushSender(Protocol):
    async def send(self, url: str, token: str | None, message: PushMessage) -> None: ...


def _header(value: str) -> str:
    # httpx sends header values as ASCII; ntfy decodes RFC 2047 for anything else.
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(value.encode()).decode() + "?="


class NtfySender:
    def __init__(self, timeout: float = 15.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.timeout, self.transport = timeout, transport

    async def send(self, url: str, token: str | None, message: PushMessage) -> None:
        headers = {"Title": _header(message.title[:250]),
                   "Priority": "high" if message.urgent else "default"}
        if message.tag:
            headers["Tags"] = message.tag
        if message.click_url:
            headers["Click"] = message.click_url
        if token:
            headers["Authorization"] = f"Bearer {token}"
        # Redirects are not followed, so a topic URL cannot bounce the request elsewhere.
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport,
                                     follow_redirects=False) as client:
            r = await client.post(url, content=message.text.encode(), headers=headers)
        if r.status_code >= 300:
            raise RuntimeError(f"ntfy answered HTTP {r.status_code}")


_sender: PushSender = NtfySender()


def get_push_sender() -> PushSender:
    return _sender


def set_push_sender(sender: PushSender) -> None:
    """For tests."""
    global _sender
    _sender = sender
