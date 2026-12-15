"""Regression: modeled drivers are derived from the USD-normalised cost.

The guardrails engine converts only the acquisition cost to USD; ``ltv``,
``monthly_margin`` and milestone amounts are consumed as USD figures. Deriving
them from the NATIVE cost inflated the LTV multiple (INR 833,333,333 -> 308.33
instead of 3.7) and skewed payback. A non-USD title must now value like the
same-USD-value title; USD output is unchanged.
"""
from __future__ import annotations

import asyncio
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace

import pytest

from app.api.quick_evaluate import (
    QuickEvaluateRequest,
    _estimate_viewing_hours,
    _modeled_inputs,
    usd_rate_for,
)
from app.domain.cpvh import compute_cpvh
from app.domain.ltv import compute_ltv_to_cost
from app.domain.windowing import compute_payback_horizon

RATES = {"INR": Decimal("0.012"), "EUR": Decimal("1.08")}


class FakeRates:
    async def get_rate(self, frm, to, on):
        r = RATES.get(frm)
        return SimpleNamespace(rate=r, rate_date=on) if r else None

    async def get_latest_rate(self, frm, to):
        return None


def _body(cost: str, currency: str, pedigree: str = "5") -> QuickEvaluateRequest:
    return QuickEvaluateRequest(
        title_name="T",
        asset_type="ORIGINAL_FILM",
        acquisition_cost_or_budget=Decimal(cost),
        native_currency=currency,
        synopsis="A synopsis.",
        talent_pedigree_score=Decimal(pedigree),
    )


def _figures(cost: str, currency: str, pedigree: str = "5"):
    """(multiple, payback, cpvh, snapshot) the way the engine would compute them."""
    body = _body(cost, currency, pedigree)
    rate = asyncio.run(usd_rate_for(FakeRates(), currency))
    snap = _modeled_inputs(body, None, rate)
    cost_usd = body.acquisition_cost_or_budget
    if rate is not None:
        cost_usd = (cost_usd * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    multiple = compute_ltv_to_cost(
        snap["churn_reduction_value"],
        snap["ltv"],
        snap["watch_time_elasticity"],
        snap["cpm"],
        snap["ad_impressions"],
        cost_usd,
    )
    payback = compute_payback_horizon(snap["milestone_schedule"], Decimal(snap["monthly_margin"]))
    cpvh = compute_cpvh(cost_usd, _estimate_viewing_hours(body, rate))
    return multiple, payback, cpvh, snap


def test_usd_output_is_unchanged() -> None:
    multiple, payback, _cpvh, snap = _figures("10000000", "USD")
    assert round(multiple, 2) == Decimal("3.70")
    assert payback == 10
    assert snap["milestone_schedule"] == [{"month": 1, "amount": "10000000"}]
    assert snap["monthly_margin"] == "1111111.11"
    # Passing no rate is identical to the pre-fix call shape.
    assert _modeled_inputs(_body("10000000", "USD")) == _modeled_inputs(
        _body("10000000", "USD"), None, None
    )


@pytest.mark.parametrize("pedigree", ["0", "5", "9"])
def test_usd_inr_eur_equivalents_value_the_same(pedigree: str) -> None:
    usd = _figures("10000000", "USD", pedigree)
    inr = _figures("833333333", "INR", pedigree)
    eur = _figures("9259259.26", "EUR", pedigree)
    for other in (inr, eur):
        assert abs(other[0] - usd[0]) < Decimal("0.001")  # LTV multiple
        assert other[1] == usd[1]  # payback months
        assert abs(other[2] - usd[2]) < Decimal("0.0001")  # CPVH


def test_non_usd_drivers_are_usd_scale() -> None:
    _m, _p, _c, snap = _figures("833333333", "INR")
    # ~USD 10M cost -> USD-scale milestone and margin, not INR-scale.
    assert abs(Decimal(snap["milestone_schedule"][0]["amount"]) - Decimal("10000000")) <= 1
    assert abs(Decimal(snap["monthly_margin"]) - Decimal("1111111.11")) <= 1
    assert Decimal(snap["ltv"]) < Decimal("100000000")


def test_inr_multiple_is_no_longer_inflated() -> None:
    multiple, _p, _c, _s = _figures("833333333", "INR")
    assert round(multiple, 2) == Decimal("3.70")  # was 308.33
