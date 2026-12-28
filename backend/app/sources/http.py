"""Polite HTTP client for job sources: rate limits, bounded retries, honest user agent.

Retries only on 429 and 5xx, with exponential backoff and `Retry-After` respected. Never
retries 401/403, and never tries to get around a block.
"""

import asyncio
import time
from collections.abc import Mapping
from typing import Any

import httpx

from app.core.logging import get_logger

log = get_logger(__name__)
USER_AGENT = "JobHunter/0.3 (personal job search assistant)"


class RateLimiter:
    """Simple per-host minimum interval between requests (one process)."""

    def __init__(self, per_minute: int) -> None:
        self.interval = 60.0 / max(per_minute, 1)
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if self._next > now:
                await asyncio.sleep(self._next - now)
            self._next = max(now, self._next) + self.interval


class SourceHttp:
    def __init__(
        self,
        *,
        per_minute: int = 30,
        max_attempts: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
        base_delay: float = 1.0,
    ) -> None:
        self.limiter = RateLimiter(per_minute)
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            transport=transport,
            follow_redirects=True,
        )

    async def get_json(self, url: str, params: Mapping[str, Any] | None = None) -> Any:
        return await self._json("GET", url, params=params)

    async def post_json(self, url: str, body: Mapping[str, Any],
                        headers: Mapping[str, str] | None = None) -> Any:
        return await self._json("POST", url, json=body, headers=headers)

    async def _json(self, method: str, url: str, **kwargs: Any) -> Any:
        for attempt in range(1, self.max_attempts + 1):
            await self.limiter.wait()
            try:
                response = await self.client.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                if attempt == self.max_attempts:
                    raise
                log.warning("source.http_retry", url=url, attempt=attempt, error=type(exc).__name__)
                await asyncio.sleep(self.base_delay * 2 ** (attempt - 1))
                continue
            if response.status_code == 429 or response.status_code >= 500:
                if attempt == self.max_attempts:
                    response.raise_for_status()
                retry_after = response.headers.get("Retry-After", "")
                delay = float(retry_after) if retry_after.isdigit() else self.base_delay * 2 ** (
                    attempt - 1
                )
                log.warning("source.http_retry", url=url, status=response.status_code,
                            attempt=attempt)
                await asyncio.sleep(min(delay, 60.0))
                continue
            response.raise_for_status()
            if "json" not in response.headers.get("content-type", "json"):
                raise httpx.DecodingError(f"Expected JSON from {url}")
            return response.json()
        raise RuntimeError("unreachable")

    async def aclose(self) -> None:
        await self.client.aclose()
