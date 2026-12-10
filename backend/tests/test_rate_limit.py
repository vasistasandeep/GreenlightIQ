"""Per-caller fixed-window limiter (task 5.2, R16.8)."""

from __future__ import annotations

import logging

import pytest

from app.core.errors import RateLimitedError
from app.core.rate_limit import RateLimiter, redis_url_for_rate_limit


class _Clock:
    def __init__(self, t: float = 600.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class _FakeRedis:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.expires: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key: str, seconds: int) -> None:
        self.expires[key] = seconds


class _BrokenRedis:
    def __init__(self) -> None:
        self.calls = 0

    async def incr(self, key: str) -> int:
        self.calls += 1
        raise ConnectionError("down")

    async def expire(self, key: str, seconds: int) -> None:  # pragma: no cover
        raise ConnectionError("down")


async def test_in_process_limit_window_and_retry_after() -> None:
    clock = _Clock(600.0 + 10)
    limiter = RateLimiter(limit_per_minute=2, clock=clock)
    await limiter.check("a")
    await limiter.check("a")
    with pytest.raises(RateLimitedError) as err:
        await limiter.check("a")
    assert err.value.retry_after == 51
    assert err.value.error_code == "RATE_LIMITED"
    await limiter.check("b")  # separate budget per caller
    clock.t = 660.0  # next window
    await limiter.check("a")


async def test_redis_keys_and_expiry() -> None:
    fake = _FakeRedis()
    limiter = RateLimiter(limit_per_minute=1, redis_client=fake, clock=_Clock(600.0))
    await limiter.check("workflow-system")
    assert list(fake.counts) == ["rl:workflow-system:10"]
    assert fake.expires["rl:workflow-system:10"] > 60
    with pytest.raises(RateLimitedError):
        await limiter.check("workflow-system")


async def test_redis_failure_falls_back_and_warns_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken = _BrokenRedis()
    clock = _Clock(600.0)
    limiter = RateLimiter(limit_per_minute=2, redis_client=broken, clock=clock)
    with caplog.at_level(logging.WARNING, logger="cineroi.rate_limit"):
        await limiter.check("a")
        await limiter.check("a")
        with pytest.raises(RateLimitedError):
            await limiter.check("a")
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert broken.calls == 1  # not retried within the back-off period


def test_redis_url_uses_dedicated_db() -> None:
    assert redis_url_for_rate_limit("redis://h:6379/0") == "redis://h:6379/2"
