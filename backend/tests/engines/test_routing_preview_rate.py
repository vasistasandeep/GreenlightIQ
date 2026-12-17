"""Routing tiers on the 2026-12-16 INR rate (0.010860 USD per 1 INR)."""
from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.domain.companion_config import DEFAULT_COMPANION_CONFIG
from app.engines.companion import _routing_preview

RATE = Decimal("0.01086000")


class _Rates:
    async def get_rate(self, frm: str, to: str, on: date):
        return await self.get_latest_rate(frm, to)

    async def get_latest_rate(self, frm: str, to: str):
        return SimpleNamespace(rate=RATE, rate_date=date(2026, 12, 16))


def _preview(cost_usd: str):
    collab = SimpleNamespace(exchange_rates=_Rates())
    return asyncio.run(
        _routing_preview(collab, DEFAULT_COMPANION_CONFIG, Decimal(cost_usd), date(2026, 12, 16))
    )


@pytest.mark.parametrize(
    ("cost_usd", "tier", "inr"),
    [
        ("542999.99", "BELOW_5_CR", "49999999.07"),
        ("543000.00", "5_CR_TO_128_CR", "50000000.00"),
        ("13900799.99", "5_CR_TO_128_CR", "1279999999.07"),
        ("13900800.00", "128_CR_AND_ABOVE", "1280000000.00"),
    ],
)
def test_tiers_at_boundaries_use_new_inr_rate(cost_usd: str, tier: str, inr: str) -> None:
    preview = _preview(cost_usd)
    assert preview.tier.name == tier
    assert preview.inr_amount == Decimal(inr)
    assert str(preview.inr_amount) == inr  # no exponent form on the wire
