"""Property-based tests for Premiere Categorisation (``app.domain.categorisation``).

* Property 13: Categorisation is total, inclusive and monotonic (R5.1, 5.2, 5.3, 5.9, 5.10)
* Property 14: Threshold validation accepts exactly the valid orderings (R5.4, 5.5)
* Property 15: Fallback score is deterministic and bounded (R5.7)

Note: the implementation additionally requires ``a_plus_min <= 100`` (beyond
R5.4); Property 14's iff is therefore exercised for triples within 0..100 and the
extra rule is checked separately.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.categorisation import (
    DEFAULT_FALLBACK_WEIGHTS,
    CategoryThresholds,
    ConfigError,
    PremiereCategory,
    ScoreOutOfRange,
    categorise,
    fallback_score,
    validate_thresholds,
)
from app.domain.recommendation import GuardrailCheck

_RANK = {
    PremiereCategory.C: 0,
    PremiereCategory.B: 1,
    PremiereCategory.A: 2,
    PremiereCategory.A_PLUS: 3,
}

_dec = lambda lo, hi, places=2: st.decimals(  # noqa: E731
    min_value=Decimal(lo),
    max_value=Decimal(hi),
    allow_nan=False,
    allow_infinity=False,
    places=places,
)

scores = _dec("0", "100")


@st.composite
def valid_thresholds(draw: st.DrawFn) -> CategoryThresholds:
    vals = draw(
        st.lists(st.integers(0, 10000), min_size=3, max_size=3, unique=True).map(sorted)
    )
    b, a, ap = (Decimal(v) / 100 for v in vals)
    return CategoryThresholds(a_plus_min=ap, a_min=a, b_min=b)


def _reference(score: Decimal, t: CategoryThresholds) -> PremiereCategory:
    if score >= t.a_plus_min:
        return PremiereCategory.A_PLUS
    if score >= t.a_min:
        return PremiereCategory.A
    if score >= t.b_min:
        return PremiereCategory.B
    return PremiereCategory.C


# Feature: greenlighting-decision-companion, Property 13: Categorisation is total, inclusive and monotonic
@settings(max_examples=200, deadline=None)
@given(t=valid_thresholds(), s1=scores, s2=scores)
def test_categorise_total_inclusive_monotonic(
    t: CategoryThresholds, s1: Decimal, s2: Decimal
) -> None:
    """**Validates: Requirements 5.1, 5.2, 5.3, 5.9, 5.10**"""
    for s in (s1, s2):
        assert categorise(s, t) is _reference(s, t)
    lo, hi = sorted((s1, s2))
    assert _RANK[categorise(hi, t)] >= _RANK[categorise(lo, t)]


# Feature: greenlighting-decision-companion, Property 13: Categorisation is total, inclusive and monotonic
@settings(max_examples=100, deadline=None)
@given(t=valid_thresholds())
def test_categorise_minimums_are_inclusive(t: CategoryThresholds) -> None:
    """**Validates: Requirements 5.1, 5.2**"""
    assert categorise(t.a_plus_min, t) is PremiereCategory.A_PLUS
    assert categorise(t.a_min, t) is PremiereCategory.A
    assert categorise(t.b_min, t) is PremiereCategory.B
    assert categorise(Decimal("0"), t) in PremiereCategory
    assert categorise(Decimal("100"), t) is PremiereCategory.A_PLUS


out_of_range = st.one_of(
    _dec("-1000000", "-0.01"),
    _dec("100.01", "1000000"),
    st.sampled_from(
        [Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")]
    ),
)


# Feature: greenlighting-decision-companion, Property 13: Categorisation is total, inclusive and monotonic
@settings(max_examples=100, deadline=None)
@given(t=valid_thresholds(), s=out_of_range)
def test_categorise_rejects_out_of_range_scores(t: CategoryThresholds, s: Decimal) -> None:
    """**Validates: Requirements 5.3, 5.10**"""
    with pytest.raises(ScoreOutOfRange):
        categorise(s, t)


# Feature: greenlighting-decision-companion, Property 14: Threshold validation accepts exactly the valid orderings
@settings(max_examples=300, deadline=None)
@given(
    a_plus=_dec("-10", "100"),
    a=_dec("-10", "100"),
    b=_dec("-10", "100"),
)
def test_validate_thresholds_iff_valid_ordering(a_plus: Decimal, a: Decimal, b: Decimal) -> None:
    """**Validates: Requirements 5.4, 5.5**"""
    t = CategoryThresholds(a_plus_min=a_plus, a_min=a, b_min=b)
    expected_valid = a_plus > a > b and Decimal(0) <= b <= Decimal(100)
    if expected_valid:
        validate_thresholds(t)
        categorise(Decimal("50"), t)  # usable
    else:
        with pytest.raises(ConfigError):
            validate_thresholds(t)
        # A rejected set is never applied: categorisation refuses to use it.
        with pytest.raises(ConfigError):
            categorise(Decimal("50"), t)
    # The thresholds object is never mutated by validation.
    assert (t.a_plus_min, t.a_min, t.b_min) == (a_plus, a, b)


# Feature: greenlighting-decision-companion, Property 14: Threshold validation accepts exactly the valid orderings
@settings(max_examples=100, deadline=None)
@given(
    a_plus=_dec("100.01", "1000"),
    gap=_dec("0.01", "50"),
)
def test_validate_thresholds_rejects_unreachable_a_plus(a_plus: Decimal, gap: Decimal) -> None:
    """**Validates: Requirements 5.4**"""
    t = CategoryThresholds(a_plus_min=a_plus, a_min=Decimal("70"), b_min=Decimal("55"))
    with pytest.raises(ConfigError):
        validate_thresholds(t)


# Feature: greenlighting-decision-companion, Property 14: Threshold validation accepts exactly the valid orderings
@pytest.mark.parametrize("bad", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_validate_thresholds_rejects_non_finite(bad: Decimal) -> None:
    """**Validates: Requirements 5.4**"""
    for t in (
        CategoryThresholds(a_plus_min=bad),
        CategoryThresholds(a_min=bad),
        CategoryThresholds(b_min=bad),
    ):
        with pytest.raises(ConfigError):
            validate_thresholds(t)


# ---------------------------------------------------------------------------
# Property 15
# ---------------------------------------------------------------------------

_NAMES = list(DEFAULT_FALLBACK_WEIGHTS)


@st.composite
def weights_summing_to_one(draw: st.DrawFn) -> dict[str, Decimal]:
    cuts = sorted(draw(st.lists(st.integers(0, 100), min_size=3, max_size=3)))
    parts = [cuts[0], cuts[1] - cuts[0], cuts[2] - cuts[1], 100 - cuts[2]]
    return {n: Decimal(p) / 100 for n, p in zip(_NAMES, parts, strict=True)}


def _check(name: str, breached: bool, shortfall: Decimal | None) -> GuardrailCheck:
    return GuardrailCheck(
        name=name,  # type: ignore[typeddict-item]
        computed_value=None,
        threshold=Decimal("1"),
        passed=not breached,
        breached=breached,
        shortfall_magnitude=shortfall if breached else None,
        correctable=None,
    )


@st.composite
def check_lists(draw: st.DrawFn) -> list[GuardrailCheck]:
    names = draw(st.lists(st.sampled_from(_NAMES), unique=True, max_size=4))
    out = []
    for n in names:
        breached = draw(st.booleans())
        shortfall = draw(st.one_of(st.none(), _dec("0", "5", places=4)))
        out.append(_check(n, breached, shortfall))
    return out


# Feature: greenlighting-decision-companion, Property 15: Fallback score is deterministic and bounded
@settings(max_examples=200, deadline=None)
@given(checks=check_lists(), w=weights_summing_to_one())
def test_fallback_score_deterministic_and_bounded(
    checks: list[GuardrailCheck], w: dict[str, Decimal]
) -> None:
    """**Validates: Requirements 5.7**"""
    first = fallback_score(checks, w)
    assert fallback_score(checks, w) == first
    assert Decimal(0) <= first <= Decimal(100)
    assert first == first.quantize(Decimal("0.01"))


# Feature: greenlighting-decision-companion, Property 15: Fallback score is deterministic and bounded
@settings(max_examples=100, deadline=None)
@given(
    names=st.lists(st.sampled_from(_NAMES), unique=True, max_size=4),
    w=weights_summing_to_one(),
)
def test_fallback_score_all_passed_is_100(names: list[str], w: dict[str, Decimal]) -> None:
    """**Validates: Requirements 5.7**"""
    checks = [_check(n, False, None) for n in names]
    # Every configured check passes; checks not present contribute nothing, so
    # supply all four to cover the full weight mass.
    full = [_check(n, False, None) for n in _NAMES]
    assert fallback_score(full, w) == Decimal("100.00")
    assert fallback_score(full) == Decimal("100.00")
    assert Decimal(0) <= fallback_score(checks, w) <= Decimal(100)


# Feature: greenlighting-decision-companion, Property 15: Fallback score is deterministic and bounded
@settings(max_examples=200, deadline=None)
@given(
    base=st.lists(st.booleans(), min_size=4, max_size=4),
    idx=st.integers(0, 3),
    shortfall=st.one_of(st.none(), _dec("0", "5", places=4)),
    w=weights_summing_to_one(),
)
def test_fallback_score_non_increasing_when_check_breaches(
    base: list[bool], idx: int, shortfall: Decimal | None, w: dict[str, Decimal]
) -> None:
    """**Validates: Requirements 5.7**"""
    before = [_check(n, b, Decimal("0.5")) for n, b in zip(_NAMES, base, strict=True)]
    before[idx] = _check(_NAMES[idx], False, None)
    after = list(before)
    after[idx] = _check(_NAMES[idx], True, shortfall)
    assert fallback_score(after, w) <= fallback_score(before, w)
