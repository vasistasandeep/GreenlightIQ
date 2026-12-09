"""Property-based tests for advisory approval routing (greenlighting-decision-companion).

# Feature: greenlighting-decision-companion, Property 16: Routing resolves exactly one containing tier with correct boundaries
# Feature: greenlighting-decision-companion, Property 17: Routing is monotonic in cost
# Feature: greenlighting-decision-companion, Property 18: Routing configuration validation and configuration-driven results

Validates: Requirements 7.1, 7.2, 7.3, 7.4, 7.5, 7.8, 7.11, 7.12
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.companion_config import CRORE, DEFAULT_ROUTING_TIERS
from app.domain.routing import (
    ApprovalTier,
    ApproverStep,
    RoutingConfigError,
    resolve_tier,
    usd_to_inr,
    validate_tiers,
)

_KINDS = ("RECOMMEND", "AGREE", "DECIDE", "RECORD")

_steps = st.lists(
    st.builds(
        ApproverStep,
        role_label=st.text(alphabet="ABCDEFGHIJ_", min_size=1, max_size=6),
        kind=st.sampled_from(_KINDS),
    ),
    min_size=1,
    max_size=5,
).map(tuple)


@st.composite
def valid_tiers(draw: st.DrawFn) -> list[ApprovalTier]:
    """Contiguous tiers: first starts at 0, last open-ended, random cut points."""
    cuts = draw(st.lists(st.integers(1, 10**12), min_size=0, max_size=6, unique=True))
    bounds = [Decimal(0)] + [Decimal(c) for c in sorted(cuts)]
    tiers = []
    for i, lower in enumerate(bounds):
        upper = bounds[i + 1] if i + 1 < len(bounds) else None
        tiers.append(
            ApprovalTier(name=f"T{i}", lower_inr=lower, upper_inr=upper, steps=draw(_steps))
        )
    return tiers


_usd = st.decimals(min_value=0, max_value=10**11, places=2)
_rate = st.decimals(min_value=Decimal("0.001"), max_value=Decimal("1"), places=6)


def test_default_tiers_match_requirement_7_4() -> None:
    """Validates: Requirements 7.4."""
    t1, t2, t3 = DEFAULT_ROUTING_TIERS
    assert (t1.lower_inr, t1.upper_inr) == (Decimal(0), 5 * CRORE)
    assert (t2.lower_inr, t2.upper_inr) == (5 * CRORE, 128 * CRORE)
    assert (t3.lower_inr, t3.upper_inr) == (128 * CRORE, None)
    assert [(s.role_label, s.kind) for s in t1.steps] == [
        ("CCO", "DECIDE"),
        ("BUSINESS_HEAD", "RECORD"),
    ]
    chain = [("CCO", "RECOMMEND"), ("CRO", "AGREE"), ("CEO", "DECIDE"), ("CFO", "DECIDE")]
    assert [(s.role_label, s.kind) for s in t2.steps] == chain
    assert [(s.role_label, s.kind) for s in t3.steps] == [*chain, ("SPE", "DECIDE")]
    validate_tiers(DEFAULT_ROUTING_TIERS)


@settings(max_examples=100, deadline=None)
@given(tiers=valid_tiers(), usd=_usd, rate=_rate)
def test_property_16_resolves_exactly_one_containing_tier(tiers, usd, rate) -> None:
    # Feature: greenlighting-decision-companion, Property 16: Routing resolves exactly one containing tier with correct boundaries
    # **Validates: Requirements 7.1, 7.2, 7.3, 7.12**
    inr = usd_to_inr(usd, rate)
    assert inr == usd / rate
    tier = resolve_tier(inr, tiers)
    containing = [
        t
        for t in tiers
        if t.lower_inr <= inr and (t.upper_inr is None or inr < t.upper_inr)
    ]
    assert containing == [tier]
    assert tier.lower_inr <= inr
    assert tier.upper_inr is None or tier.upper_inr > inr


@settings(max_examples=100, deadline=None)
@given(tiers=valid_tiers())
def test_property_16_amount_at_bound_falls_in_higher_tier(tiers) -> None:
    # Feature: greenlighting-decision-companion, Property 16: Routing resolves exactly one containing tier with correct boundaries
    # **Validates: Requirements 7.1, 7.2, 7.3, 7.12**
    for i, tier in enumerate(tiers):
        assert resolve_tier(tier.lower_inr, tiers) is tier
        if tier.upper_inr is not None:
            assert resolve_tier(tier.upper_inr, tiers) is tiers[i + 1]
            assert resolve_tier(tier.upper_inr - Decimal("0.01"), tiers) is tier


@settings(max_examples=100, deadline=None)
@given(tiers=valid_tiers(), usd_a=_usd, usd_b=_usd, rate=_rate)
def test_property_17_routing_is_monotonic_in_cost(tiers, usd_a, usd_b, rate) -> None:
    # Feature: greenlighting-decision-companion, Property 17: Routing is monotonic in cost
    # **Validates: Requirements 7.11**
    c1, c2 = sorted((usd_a, usd_b))
    t1 = resolve_tier(usd_to_inr(c1, rate), tiers)
    t2 = resolve_tier(usd_to_inr(c2, rate), tiers)
    assert t2.lower_inr >= t1.lower_inr
    assert tiers.index(t2) >= tiers.index(t1)


@settings(max_examples=100, deadline=None)
@given(tiers=valid_tiers(), usd=_usd, rate=_rate)
def test_property_18_valid_config_accepted_and_drives_result(tiers, usd, rate) -> None:
    # Feature: greenlighting-decision-companion, Property 18: Routing configuration validation and configuration-driven results
    # **Validates: Requirements 7.5, 7.8**
    validate_tiers(tiers)
    tier = resolve_tier(usd_to_inr(usd, rate), tiers)
    # Result is the configured tier itself, with configured step order.
    assert any(tier is t for t in tiers)
    assert tier.steps == tiers[tiers.index(tier)].steps


@settings(max_examples=100, deadline=None)
@given(
    tiers=valid_tiers().filter(lambda t: len(t) >= 2),
    data=st.data(),
    mutation=st.sampled_from(["gap", "overlap", "unordered", "empty_steps"]),
)
def test_property_18_mutated_config_rejected(tiers, data, mutation) -> None:
    # Feature: greenlighting-decision-companion, Property 18: Routing configuration validation and configuration-driven results
    # **Validates: Requirements 7.5, 7.8**
    i = data.draw(st.integers(0, len(tiers) - 2))
    bad = list(tiers)
    if mutation == "gap":
        bad[i + 1] = replace(bad[i + 1], lower_inr=bad[i + 1].lower_inr + 1)
    elif mutation == "overlap":
        bad[i + 1] = replace(bad[i + 1], lower_inr=bad[i + 1].lower_inr - Decimal("0.5"))
    elif mutation == "unordered":
        bad[i] = replace(bad[i], upper_inr=bad[i].lower_inr)
    else:
        j = data.draw(st.integers(0, len(tiers) - 1))
        bad[j] = replace(bad[j], steps=())
    with pytest.raises(RoutingConfigError):
        validate_tiers(bad)
    with pytest.raises(RoutingConfigError):
        resolve_tier(Decimal(0), bad)


def test_property_18_structural_rejections() -> None:
    # Feature: greenlighting-decision-companion, Property 18: Routing configuration validation and configuration-driven results
    # **Validates: Requirements 7.5, 7.8**
    step = (ApproverStep("CCO", "DECIDE"),)
    with pytest.raises(RoutingConfigError):
        validate_tiers([])
    with pytest.raises(RoutingConfigError):  # last tier bounded
        validate_tiers([ApprovalTier("A", Decimal(0), Decimal(5), step)])
    with pytest.raises(RoutingConfigError):  # non-last open-ended
        validate_tiers(
            [
                ApprovalTier("A", Decimal(0), None, step),
                ApprovalTier("B", Decimal(5), None, step),
            ]
        )
    with pytest.raises(RoutingConfigError):
        usd_to_inr(Decimal(1), Decimal(0))
