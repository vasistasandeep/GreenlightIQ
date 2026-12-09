"""Per-caller fixed-window rate limiter for the Integration_API (companion R16.8).

Counts requests per ``(caller, minute)`` in Redis (``INCR`` + ``EXPIRE``, key
``rl:{caller}:{minute}``) on a database distinct from the Celery broker (0) and
result backend (1). When Redis is unreachable the limiter falls back to an
in-process counter and logs a warning once per outage. Exceeding the limit
raises :class:`~app.core.errors.RateLimitedError` (``429 RATE_LIMITED`` with a
``Retry-After`` header).

The clock and the Redis client are injectable, so unit tests need no Redis.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.core.errors import RateLimitedError

__all__ = ["RateLimiter", "redis_url_for_rate_limit"]

logger = logging.getLogger("cineroi.rate_limit")

WINDOW_SECONDS = 60
#: Redis database used for limiter keys (Celery uses 0 and 1).
RATE_LIMIT_REDIS_DB = 2
#: Seconds to skip Redis after a failure before trying it again.
_REDIS_RETRY_SECONDS = 30.0


def redis_url_for_rate_limit(broker_url: str) -> str:
    """Return ``broker_url`` pointed at the limiter's dedicated Redis database."""
    parts = urlsplit(broker_url)
    return urlunsplit(parts._replace(path=f"/{RATE_LIMIT_REDIS_DB}"))


class RateLimiter:
    """Fixed-window limiter: at most ``limit_per_minute`` hits per caller per minute."""

    def __init__(
        self,
        *,
        limit_per_minute: int,
        redis_client: Any | None = None,
        redis_url: str | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._limit = limit_per_minute
        self._redis = redis_client
        self._redis_url = redis_url
        self._clock = clock
        self._memory: dict[tuple[str, int], int] = {}
        self._redis_down_until = 0.0
        self._warned = False

    def _get_redis(self) -> Any | None:
        if self._redis is None and self._redis_url:
            try:
                import redis.asyncio as aioredis

                self._redis = aioredis.from_url(
                    self._redis_url,
                    socket_connect_timeout=0.5,
                    socket_timeout=0.5,
                )
            except Exception:  # noqa: BLE001 - any failure means fall back
                self._redis_url = None
                return None
        return self._redis

    async def _redis_count(self, client: Any, caller: str, window: int) -> int:
        key = f"rl:{caller}:{window}"
        count = int(await client.incr(key))
        if count == 1:
            await client.expire(key, WINDOW_SECONDS + 5)
        return count

    def _memory_count(self, caller: str, window: int) -> int:
        # Drop closed windows so the map stays bounded.
        for stale in [k for k in self._memory if k[1] < window]:
            del self._memory[stale]
        key = (caller, window)
        self._memory[key] = self._memory.get(key, 0) + 1
        return self._memory[key]

    async def check(self, caller: str) -> None:
        """Record one request for ``caller``; raise ``RateLimitedError`` over budget."""
        now = self._clock()
        window = int(now // WINDOW_SECONDS)
        count: int | None = None

        client = self._get_redis() if now >= self._redis_down_until else None
        if client is not None:
            try:
                count = await self._redis_count(client, caller, window)
                if self._warned:
                    logger.info("rate limiter: Redis reachable again")
                    self._warned = False
            except Exception as exc:  # noqa: BLE001 - fall back on any Redis error
                self._redis_down_until = now + _REDIS_RETRY_SECONDS
                if not self._warned:
                    logger.warning(
                        "rate limiter: Redis unavailable (%s); using in-process "
                        "fallback counters",
                        type(exc).__name__,
                    )
                    self._warned = True
        elif self._redis_url is None and self._redis is None and not self._warned:
            # No Redis configured at all: single warning, then in-process only.
            logger.warning(
                "rate limiter: Redis not configured; using in-process counters"
            )
            self._warned = True

        if count is None:
            count = self._memory_count(caller, window)

        if count > self._limit:
            retry_after = int((window + 1) * WINDOW_SECONDS - now) + 1
            raise RateLimitedError(
                details={"limit_per_minute": self._limit},
                retry_after=min(max(retry_after, 1), WINDOW_SECONDS),
            )
