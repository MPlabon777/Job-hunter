"""Failed-login limiter: after N failures for one account (or one IP) within the window,
further attempts get HTTP 429 until the window passes. A successful login clears the
account's counter.

Redis keeps the counters shared across API replicas. If Redis is unreachable the limiter
falls back to per-process memory (and logs it) rather than locking everyone out.
"""

import hashlib
import threading
import time
from typing import Protocol

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import get_logger

log = get_logger(__name__)


class TooManyAttempts(AppError):
    status_code = 429
    code = "too_many_attempts"

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"Too many failed sign-in attempts. Try again in "
                         f"{max(1, retry_after // 60)} minute(s).")
        self.retry_after = retry_after


class _Store(Protocol):
    async def count(self, key: str) -> tuple[int, int]: ...  # (failures, seconds left)
    async def hit(self, key: str, window: int) -> None: ...
    async def clear(self, key: str) -> None: ...


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    async def count(self, key: str) -> tuple[int, int]:
        with self._lock:
            n, expires = self._data.get(key, (0, 0.0))
            left = int(expires - time.monotonic())
            if left <= 0:
                self._data.pop(key, None)
                return 0, 0
            return n, left

    async def hit(self, key: str, window: int) -> None:
        with self._lock:
            n, expires = self._data.get(key, (0, 0.0))
            if expires <= time.monotonic():
                n, expires = 0, time.monotonic() + window
            self._data[key] = (n + 1, expires)

    async def clear(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)


class RedisStore:
    def __init__(self, url: str) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)

    async def count(self, key: str) -> tuple[int, int]:
        raw, ttl = await self._redis.get(key), await self._redis.ttl(key)
        return (int(raw) if raw else 0), max(int(ttl), 0)

    async def hit(self, key: str, window: int) -> None:
        pipe = self._redis.pipeline()
        pipe.incr(key)
        pipe.expire(key, window, nx=True)
        await pipe.execute()

    async def clear(self, key: str) -> None:
        await self._redis.delete(key)


class LoginLimiter:
    def __init__(self, primary: _Store, fallback: _Store, max_failures: int,
                 window_seconds: int) -> None:
        self.primary, self.fallback = primary, fallback
        self.max_failures, self.window = max_failures, window_seconds

    @staticmethod
    def _keys(email: str, ip: str | None) -> list[str]:
        account = hashlib.sha256(email.strip().lower().encode()).hexdigest()[:32]
        keys = [f"jh:login:acct:{account}"]
        if ip:
            keys.append(f"jh:login:ip:{ip}")
        return keys

    async def _count(self, key: str) -> tuple[int, int]:
        try:
            return await self.primary.count(key)
        except Exception as exc:
            log.warning("ratelimit.fallback", error=type(exc).__name__)
            return await self.fallback.count(key)

    async def _do(self, op: str, *args: object) -> object:
        try:
            return await getattr(self.primary, op)(*args)
        except Exception as exc:
            if self.primary is not self.fallback:
                log.warning("ratelimit.fallback", error=type(exc).__name__)
            return await getattr(self.fallback, op)(*args)

    async def check(self, email: str, ip: str | None) -> None:
        for i, key in enumerate(self._keys(email, ip)):
            # One IP gets more room than one account (shared offices, NAT).
            limit = self.max_failures * (1 if i == 0 else 4)
            n, left = await self._count(key)
            if n >= limit:
                raise TooManyAttempts(left or self.window)

    async def failed(self, email: str, ip: str | None) -> None:
        for key in self._keys(email, ip):
            await self._do("hit", key, self.window)

    async def succeeded(self, email: str, ip: str | None) -> None:
        await self._do("clear", self._keys(email, ip)[0])


_limiter: LoginLimiter | None = None


def get_login_limiter() -> LoginLimiter:
    global _limiter
    if _limiter is None:
        s = get_settings()
        memory = MemoryStore()
        primary: _Store = RedisStore(s.redis_url) if s.rate_limit_backend == "redis" else memory
        _limiter = LoginLimiter(primary, memory, s.login_max_failures,
                                s.login_window_minutes * 60)
    return _limiter


def reset_login_limiter() -> None:
    global _limiter
    _limiter = None
