"""Regression: the blank-viewing-hours estimate sizes against the USD-normalised cost.

Before the fix the estimate divided the NATIVE-currency cost by a USD-scale
target CPVH, so an INR title came out ~83x too large in hours and its CPVH
collapsed. The estimate now uses the same dated-else-latest USD rate as the
guardrails; USD titles are unchanged.
"""
from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.api.quick_evaluate import (
    QuickEvaluateRequest,
    _estimate_viewing_hours,
    usd_rate_for,
)

USD_HOURS = Decimal("67340067")  # $10M, pedigree 5, ORIGINAL_FILM
TARGET_CPVH = Decimal("0.1485")


class FakeRates:
    def __init__(self, dated: dict[str, str] | None = None, latest: dict[str, str] | None = None):
        self.dated = dated or {}
        self.latest = latest or {}

    async def get_rate(self, frm, to, on):
        r = self.dated.get(frm)
        return SimpleNamespace(rate=Decimal(r), rate_date=on) if r else None

    async def get_latest_rate(self, frm, to):
        r = self.latest.get(frm)
        return SimpleNamespace(rate=Decimal(r), rate_date=date(2026, 1, 1)) if r else None


def _body(cost: str, currency: str = "USD") -> QuickEvaluateRequest:
    return QuickEvaluateRequest(
        title_name="T",
        asset_type="ORIGINAL_FILM",
        acquisition_cost_or_budget=Decimal(cost),
        native_currency=currency,
        synopsis="A synopsis.",
        talent_pedigree_score=Decimal("5"),
    )


def _hours(cost: str, currency: str, rates: FakeRates) -> Decimal:
    body = _body(cost, currency)
    rate = asyncio.run(usd_rate_for(rates, currency))
    return _estimate_viewing_hours(body, rate)


def test_usd_estimate_is_unchanged() -> None:
    assert _estimate_viewing_hours(_body("10000000")) == USD_HOURS
    assert _hours("10000000", "USD", FakeRates()) == USD_HOURS


def test_inr_usd_eur_equivalents_give_equal_hours_and_cpvh() -> None:
    rates = FakeRates(dated={"INR": "0.012"}, latest={"EUR": "1.08"})
    inr = _hours("833333333", "INR", rates)
    eur = _hours("9259259.26", "EUR", rates)
    usd = _hours("10000000", "USD", rates)
    for hours in (inr, eur):
        assert abs(hours - usd) <= 1  # rounding only
    for hours in (usd, inr, eur):
        assert abs(Decimal("10000000") / hours - TARGET_CPVH) < Decimal("0.0001")


def test_dated_rate_preferred_over_latest() -> None:
    rates = FakeRates(dated={"INR": "0.012"}, latest={"INR": "0.5"})
    assert asyncio.run(usd_rate_for(rates, "INR")) == Decimal("0.012")


def test_missing_rate_yields_no_rate_so_guardrails_still_reject() -> None:
    # No rate -> helper returns None; the guardrails engine raises
    # EXCHANGE_RATE_UNAVAILABLE (422) as before (covered by its own tests).
    assert asyncio.run(usd_rate_for(FakeRates(), "INR")) is None
    assert asyncio.run(usd_rate_for(FakeRates(), "USD")) is None


@pytest.mark.parametrize("currency", ["INR", "EUR"])
def test_native_cost_no_longer_inflates_hours(currency: str) -> None:
    rates = FakeRates(dated={"INR": "0.012", "EUR": "1.08"})
    cost = "833333333" if currency == "INR" else "9259259.26"
    assert _hours(cost, currency, rates) < USD_HOURS * 2
