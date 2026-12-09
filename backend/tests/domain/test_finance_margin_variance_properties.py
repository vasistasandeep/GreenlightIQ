"""Property-based tests for gross margin and variance (domain/finance.py).

# Feature: greenlighting-decision-companion, Property 5: Gross margin matches its formula and is bounded
# Feature: greenlighting-decision-companion, Property 6: Variance formula, antisymmetry, identity and null codes

Property 5 -- Validates: Requirements 2.1, 2.2, 2.5
Property 6 -- Validates: Requirements 3.1, 3.4, 3.5, 3.6, 3.7

Rounding note: both functions round half-even to 2 dp. Half-even rounding is
symmetric about zero (round(-x) == -round(x)), so antisymmetry of the absolute
variance holds *exactly* on the rounded values; no tolerance is needed. The
expected values below are computed independently at high precision and rounded
with the same mode, so the formula checks are exact too. Percent variance is
deliberately not asserted antisymmetric: its divisor changes when the figures
are swapped, and the design states antisymmetry for the absolute variance only.
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, localcontext

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.finance import (
    NO_COMPARISON_FIGURE,
    NO_REVENUE_BASIS,
    ZERO_REFERENCE,
    gross_margin_pct,
    variance,
)

_Q = Decimal("0.01")

_money = st.decimals(
    min_value=Decimal("-1000000000"),
    max_value=Decimal("1000000000"),
    places=4,
    allow_nan=False,
    allow_infinity=False,
)
_positive = st.decimals(
    min_value=Decimal("0.0001"),
    max_value=Decimal("1000000000"),
    places=4,
    allow_nan=False,
    allow_infinity=False,
)
_non_negative = st.decimals(
    min_value=Decimal("0"),
    max_value=Decimal("1000000000"),
    places=4,
    allow_nan=False,
    allow_infinity=False,
)
_non_positive = st.decimals(
    min_value=Decimal("-1000000000"),
    max_value=Decimal("0"),
    places=4,
    allow_nan=False,
    allow_infinity=False,
)
_nonzero = _money.filter(lambda d: d != 0)

_SETTINGS = settings(max_examples=200, deadline=None)


def _round(value: Decimal) -> Decimal:
    return value.quantize(_Q, rounding=ROUND_HALF_EVEN)


# Feature: greenlighting-decision-companion, Property 5: Gross margin matches its formula and is bounded
@_SETTINGS
@given(basis=_positive, cost=_non_negative)
def test_gross_margin_formula_and_bound(basis: Decimal, cost: Decimal) -> None:
    with localcontext() as ctx:
        ctx.prec = 60
        expected = _round((basis - cost) / basis * 100)
    result = gross_margin_pct(basis, cost)
    assert result.reason_code is None
    assert result.value == expected
    assert result.value <= Decimal("100")


# Feature: greenlighting-decision-companion, Property 5: Gross margin matches its formula and is bounded
@_SETTINGS
@given(basis=_non_positive, cost=_money)
def test_gross_margin_null_without_revenue_basis(
    basis: Decimal, cost: Decimal
) -> None:
    result = gross_margin_pct(basis, cost)
    assert result.value is None
    assert result.reason_code == NO_REVENUE_BASIS


# Feature: greenlighting-decision-companion, Property 6: Variance formula, antisymmetry, identity and null codes
@_SETTINGS
@given(comparison=_money, reference=_nonzero)
def test_variance_formula(comparison: Decimal, reference: Decimal) -> None:
    with localcontext() as ctx:
        ctx.prec = 60
        diff = comparison - reference
        exp_abs = _round(diff)
        exp_pct = _round(diff / reference * 100)
    result = variance(comparison, reference)
    assert result.reason_code is None
    assert result.absolute == exp_abs
    assert result.percent == exp_pct


# Feature: greenlighting-decision-companion, Property 6: Variance formula, antisymmetry, identity and null codes
@_SETTINGS
@given(a=_money, b=_money)
def test_variance_absolute_antisymmetry(a: Decimal, b: Decimal) -> None:
    forward = variance(a, b)
    backward = variance(b, a)
    assert forward.absolute == -backward.absolute


# Feature: greenlighting-decision-companion, Property 6: Variance formula, antisymmetry, identity and null codes
@_SETTINGS
@given(value=_money)
def test_variance_identity(value: Decimal) -> None:
    result = variance(value, value)
    assert result.absolute == 0
    if value != 0:
        assert result.percent == 0
        assert result.reason_code is None


# Feature: greenlighting-decision-companion, Property 6: Variance formula, antisymmetry, identity and null codes
@_SETTINGS
@given(reference=st.one_of(st.none(), _money))
def test_variance_missing_comparison(reference: Decimal | None) -> None:
    result = variance(None, reference)
    assert result.absolute is None
    assert result.percent is None
    assert result.reason_code == NO_COMPARISON_FIGURE


# Feature: greenlighting-decision-companion, Property 6: Variance formula, antisymmetry, identity and null codes
@_SETTINGS
@given(comparison=_money)
def test_variance_zero_reference(comparison: Decimal) -> None:
    result = variance(comparison, Decimal("0"))
    assert result.percent is None
    assert result.reason_code == ZERO_REFERENCE
    assert result.absolute == _round(comparison)


def test_variance_and_margin_reject_float() -> None:
    with pytest.raises(TypeError):
        variance(1.5, Decimal("1"))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        gross_margin_pct(Decimal("10"), 1.5)  # type: ignore[arg-type]
