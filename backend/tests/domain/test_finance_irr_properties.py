"""Property tests for IRR and cash-flow construction (task 1.7).

Targets :mod:`app.domain.finance`: ``compute_irr``, ``npv`` and
``build_cash_flow_series``.

Validates: Requirements 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9;
Properties 1, 2, 3, 4.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from app.domain import finance as fin

_TOL = Decimal("0.01")


def _money(lo: int, hi: int):
    """Whole-cent Decimal amounts between ``lo`` and ``hi`` units."""
    return st.integers(min_value=lo * 100, max_value=hi * 100).map(
        lambda c: Decimal(c) / 100
    )


@st.composite
def unique_root_flows(draw):
    """A leading outflow followed by inflows (NPV is monotonic in the rate)."""
    outflow = draw(_money(1_000, 1_000_000))
    inflows = draw(st.lists(_money(0, 200_000), min_size=1, max_size=24))
    return [-outflow, *inflows]


@st.composite
def two_root_flows(draw):
    """Quadratic NPV with two distinct positive monthly roots (+,-,+ signs)."""
    r1 = Decimal(draw(st.integers(min_value=1, max_value=30))) / 100
    gap = Decimal(draw(st.integers(min_value=5, max_value=40))) / 100
    r2 = r1 + gap
    scale = Decimal(draw(st.integers(min_value=10_000, max_value=1_000_000)))
    v1, v2 = 1 / (1 + r1), 1 / (1 + r2)
    flows = [scale * v1 * v2, -scale * (v1 + v2), scale]
    flows = [f.quantize(Decimal("0.01")) for f in flows]
    if draw(st.booleans()):
        flows = [-f for f in flows]
    return flows


# Feature: greenlighting-decision-companion, Property 1: IRR is a root of the NPV and annualizes correctly
# **Validates: Requirements 1.1, 1.3, 1.9**
@settings(max_examples=100, deadline=None)
@given(flows=unique_root_flows())
def test_irr_is_npv_root_and_annualizes(flows):
    result = fin.compute_irr(flows)
    if result.monthly_rate is None:
        assert result.reason_code in (fin.NO_SIGN_CHANGE, fin.NO_CONVERGENCE)
        assert result.annual_rate is None
        return
    assert abs(fin.npv(flows, result.monthly_rate)) <= _TOL
    with localcontext() as ctx:
        ctx.prec = 50  # the solver's working precision
        assert result.annual_rate == (Decimal(1) + result.monthly_rate) ** 12 - 1
    assert result.reason_code is None and result.detail is None


# Feature: greenlighting-decision-companion, Property 1: IRR is a root of the NPV and annualizes correctly
# **Validates: Requirements 1.1, 1.3, 1.9**
@settings(max_examples=100, deadline=None)
@given(
    outflow=_money(1_000, 100_000),
    n=st.integers(min_value=2, max_value=24),
    pct=st.integers(min_value=101, max_value=300),
)
def test_irr_defined_when_payback_exceeds_outflow(outflow, n, pct):
    """Level inflows summing to more than the outflow always yield a rate."""
    inflow = (outflow * pct / 100 / n).quantize(Decimal("0.01"))
    flows = [-outflow, *([inflow] * n)]
    assume(inflow * n > outflow)
    result = fin.compute_irr(flows)
    assert result.monthly_rate is not None
    assert abs(fin.npv(flows, result.monthly_rate)) <= _TOL


# Feature: greenlighting-decision-companion, Property 2: IRR is deterministic and scale-invariant
# **Validates: Requirements 1.7, 1.8**
@settings(max_examples=100, deadline=None)
@given(
    flows=unique_root_flows(),
    factor=st.integers(min_value=1, max_value=50).map(Decimal),
)
def test_irr_deterministic_and_scale_invariant(flows, factor):
    first = fin.compute_irr(flows)
    assert fin.compute_irr(flows) == first
    assume(first.monthly_rate is not None)
    scaled = fin.compute_irr([f * factor for f in flows])
    assert scaled.monthly_rate is not None
    # The solver stops at an absolute NPV tolerance, so "equal within the
    # solver tolerance" means each rate is a root of the original series
    # within that tolerance (the scaled root's NPV is divided by the factor).
    assert abs(fin.npv(flows, scaled.monthly_rate)) <= _TOL
    assert abs(fin.npv(flows, first.monthly_rate)) <= _TOL


# Feature: greenlighting-decision-companion, Property 3: IRR returns a defined null result when no unique root exists
# **Validates: Requirements 1.4, 1.5**
@settings(max_examples=100, deadline=None)
@given(
    amounts=st.lists(_money(0, 100_000), min_size=0, max_size=20),
    negative=st.booleans(),
)
def test_irr_no_sign_change(amounts, negative):
    flows = [-a if negative else a for a in amounts]
    result = fin.compute_irr(flows)
    assert result.monthly_rate is None and result.annual_rate is None
    assert result.reason_code == fin.NO_SIGN_CHANGE


# Feature: greenlighting-decision-companion, Property 3: IRR returns a defined null result when no unique root exists
# **Validates: Requirements 1.4, 1.5**
@settings(max_examples=100, deadline=None)
@given(flows=two_root_flows())
def test_irr_multiple_roots_is_null(flows):
    result = fin.compute_irr(flows)
    assert result.monthly_rate is None and result.annual_rate is None
    assert result.reason_code == fin.NO_CONVERGENCE
    assert result.detail == fin.MULTIPLE_ROOTS
    assert len(result.candidate_rates) >= 2


# Feature: greenlighting-decision-companion, Property 3: IRR returns a defined null result when no unique root exists
# **Validates: Requirements 1.4, 1.5**
@settings(max_examples=100, deadline=None)
@given(
    outflow=_money(100_000, 1_000_000),
    inflow=_money(0, 5),
    tail=st.integers(min_value=0, max_value=3),
)
def test_irr_no_root_in_range(outflow, inflow, tail):
    assume(inflow > 0)
    flows = [-outflow, inflow, *([Decimal(0)] * tail)]
    result = fin.compute_irr(flows)
    assert result.monthly_rate is None
    assert result.reason_code == fin.NO_CONVERGENCE
    assert result.detail == fin.NO_ROOT_IN_RANGE


# Feature: greenlighting-decision-companion, Property 3: IRR returns a defined null result when no unique root exists
# **Validates: Requirements 1.4, 1.5**
@settings(max_examples=100, deadline=None)
@given(flows=unique_root_flows())
def test_irr_iteration_limit_never_returns_bad_rate(flows):
    result = fin.compute_irr(flows, iteration_limit=0)
    if result.monthly_rate is None:
        assert result.reason_code in (fin.NO_SIGN_CHANGE, fin.NO_CONVERGENCE)
        if result.reason_code == fin.NO_CONVERGENCE:
            assert result.detail in (
                fin.ITERATION_LIMIT,
                fin.NO_ROOT_IN_RANGE,
                fin.MULTIPLE_ROOTS,
            )
    else:
        assert abs(fin.npv(flows, result.monthly_rate)) <= _TOL


# Feature: greenlighting-decision-companion, Property 3: IRR returns a defined null result when no unique root exists
# **Validates: Requirements 1.5**
def test_irr_iteration_limit_reports_iteration_limit():
    flows = [Decimal(-1000)] + [Decimal(300)] * 5
    result = fin.compute_irr(flows, iteration_limit=1)
    assert result.monthly_rate is None
    assert result.reason_code == fin.NO_CONVERGENCE
    assert result.detail == fin.ITERATION_LIMIT


# Feature: greenlighting-decision-companion, Property 4: Cash-flow series construction preserves milestone totals
# **Validates: Requirements 1.2**
@settings(max_examples=100, deadline=None)
@given(
    milestones=st.lists(
        st.tuples(
            st.integers(min_value=-5, max_value=60),
            _money(0, 10_000_000),
            st.sampled_from(["USD", "EUR"]),
        ),
        max_size=12,
    ),
    margin=_money(0, 1_000_000),
    horizon=st.integers(min_value=0, max_value=72),
)
def test_cash_flow_series_preserves_milestone_totals(milestones, margin, horizon):
    rate = Decimal(2)
    series = fin.build_cash_flow_series(
        [{"month": m, "amount": a, "currency": c} for m, a, c in milestones],
        margin,
        horizon,
        date(2025, 1, 1),
        lambda currency, d: rate,
    )
    expected = {}
    last = 0
    for m, a, c in milestones:
        period = m - 1 if m >= 1 else 0
        usd = a * rate if c == "EUR" else a
        expected[period] = expected.get(period, Decimal(0)) + usd
        last = max(last, period)

    assert len(series.flows) == max(horizon, last + 1)
    assert series.horizon_months == len(series.flows)
    contributions = [f - margin for f in series.flows]
    assert sum(contributions, Decimal(0)) == -sum(expected.values(), Decimal(0))
    for t, contribution in enumerate(contributions):
        assert contribution == -expected.get(t, Decimal(0))
        if t not in expected:
            assert series.flows[t] == margin


# Feature: greenlighting-decision-companion, Property 1: IRR is a root of the NPV and annualizes correctly
# **Validates: Requirements 1.6**
def test_float_arguments_raise_type_error_and_outputs_are_decimal():
    with pytest.raises(TypeError):
        fin.compute_irr([-1000.0, 600.0, 600.0])
    with pytest.raises(TypeError):
        fin.npv([Decimal(-1), Decimal(2)], 0.1)
    with pytest.raises(TypeError):
        fin.build_cash_flow_series([], 1.5, 12, None, None)

    flows = [Decimal(-1000), Decimal(600), Decimal(600)]
    result = fin.compute_irr(flows)
    assert isinstance(result.monthly_rate, Decimal)
    assert isinstance(result.annual_rate, Decimal)
    assert isinstance(fin.npv(flows, result.monthly_rate), Decimal)
    series = fin.build_cash_flow_series([], Decimal(5), 3, None, None)
    assert all(isinstance(f, Decimal) for f in series.flows)
