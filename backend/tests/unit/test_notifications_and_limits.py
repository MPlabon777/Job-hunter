"""Email sender and login limiter, without network services."""

import smtplib
from typing import Any

import pytest

from app.core.ratelimit import LoginLimiter, MemoryStore, TooManyAttempts
from app.services.email import DisabledSender, OutgoingEmail, SmtpSender


class FakeSMTP:
    instances: list["FakeSMTP"] = []

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.host, self.port, self.calls = host, port, []  # type: ignore[var-annotated]
        FakeSMTP.instances.append(self)

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *_: Any) -> None:
        self.calls.append("quit")

    def starttls(self, context: Any) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(("login", user))

    def send_message(self, msg: Any) -> None:
        self.calls.append(("send", msg["To"], msg["Subject"], msg.get_content()))


async def test_smtp_sender_uses_tls_and_login(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSMTP.instances.clear()
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    sender = SmtpSender("smtp.test", 587, "bot", "secret", "Job-Hunter <bot@test>", True)
    await sender.send(OutgoingEmail(to="jane@example.com", subject="Hi", text="Body"))
    calls = FakeSMTP.instances[0].calls
    assert calls[0] == "starttls" and calls[1] == ("login", "bot")
    assert calls[2][:3] == ("send", "jane@example.com", "Hi")
    assert calls[2][3].strip() == "Body"


async def test_disabled_sender_refuses() -> None:
    sender = DisabledSender()
    assert sender.enabled is False
    with pytest.raises(RuntimeError):
        await sender.send(OutgoingEmail(to="a@b.c", subject="x", text="y"))


class BrokenStore(MemoryStore):
    async def count(self, key: str) -> tuple[int, int]:
        raise ConnectionError("redis down")

    async def hit(self, key: str, window: int) -> None:
        raise ConnectionError("redis down")


async def test_limiter_blocks_after_max_failures_and_clears_on_success() -> None:
    limiter = LoginLimiter(MemoryStore(), MemoryStore(), max_failures=3, window_seconds=60)
    for _ in range(3):
        await limiter.check("A@x.com", "1.2.3.4")
        await limiter.failed("a@x.com", "1.2.3.4")
    with pytest.raises(TooManyAttempts) as exc:
        await limiter.check("a@X.com ", "9.9.9.9")  # same account, any IP, any case
    assert 0 < exc.value.retry_after <= 60
    await limiter.check("b@x.com", "1.2.3.4")  # the IP allows more than one account's worth
    await limiter.succeeded("a@x.com", "1.2.3.4")
    await limiter.check("a@x.com", "1.2.3.4")


async def test_limiter_falls_back_to_memory_when_redis_is_down() -> None:
    limiter = LoginLimiter(BrokenStore(), MemoryStore(), max_failures=2, window_seconds=60)
    await limiter.failed("a@x.com", None)
    await limiter.failed("a@x.com", None)
    with pytest.raises(TooManyAttempts):
        await limiter.check("a@x.com", None)
