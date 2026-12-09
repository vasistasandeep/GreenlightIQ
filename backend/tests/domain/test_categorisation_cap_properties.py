"""Property tests for the verdict category cap (Requirement 23, task 5.13)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.categorisation import (
    DEFAULT_VERDICT_CATEGORY_CAPS,
    VERDICT_ORDER,
    VERDICTS,
    CategoryThresholds,
    PremiereCategory,
    apply_verdict_cap,
    categorise,
)
from app.domain.companion_config import CompanionConfigError, parse_companion_config

SETTINGS = settings(max_examples=150, deadline=None)

scores = st.decimals(min_value=0, max_value=100, places=2, allow_nan=False, allow_infinity=False)
thresholds = (
    st.lists(st.integers(min_value=0, max_value=100), min_size=3, max_size=3, unique=True)
    .map(sorted)
    .map(
        lambda v: CategoryThresholds(
            a_plus_min=Decimal(v[2]), a_min=Decimal(v[1]), b_min=Decimal(v[0])
        )
    )
)
categories = st.sampled_from(list(PremiereCategory))
cap_values = st.one_of(st.none(), categories)
verdicts = st.sampled_from(VERDICTS)
sources = st.sampled_from(["SUPPLIED", "FALLBACK"])
cap_maps = st.fixed_dictionaries({v: cap_values for v in VERDICTS})


def _rank(c: PremiereCategory) -> int:
    return VERDICT_ORDER.index(c)


# Feature: greenlighting-decision-companion, Property 33: The verdict cap bounds a FALLBACK
# category and never touches a SUPPLIED one
# **Validates: Requirements 23.2, 23.3, 23.4, 23.8, 23.9, 23.10**
@SETTINGS
@given(score=scores, t=thresholds, verdict=verdicts, caps=cap_maps, source=sources)
def test_cap_bounds_fallback_and_never_touches_supplied(score, t, verdict, caps, source) -> None:
    raw = categorise(score, t)
    result = apply_verdict_cap(raw, verdict, caps, source, score)
    cap = caps[verdict]

    assert result.raw_category == raw
    assert result.uncapped_score == score
    assert result.score_source == source
    assert _rank(result.final_category) <= _rank(raw)
    if source == "SUPPLIED" or cap is None:
        assert result.final_category == raw
    else:
        assert _rank(result.final_category) <= _rank(cap)
        assert result.final_category in (raw, cap)


# Feature: greenlighting-decision-companion, Property 33: The verdict cap bounds a FALLBACK
# category and never touches a SUPPLIED one
# **Validates: Requirements 23.3, 23.4, 23.8**
@SETTINGS
@given(score=scores, t=thresholds, source=sources)
def test_greenlight_with_default_caps_keeps_raw_category(score, t, source) -> None:
    raw = categorise(score, t)
    result = apply_verdict_cap(raw, "GREENLIGHT", DEFAULT_VERDICT_CATEGORY_CAPS, source, score)
    assert result.final_category == raw
    assert result.uncapped_score == score


# Feature: greenlighting-decision-companion, Property 33: The verdict cap bounds a FALLBACK
# category and never touches a SUPPLIED one
# **Validates: Requirements 23.9, 23.10**
@SETTINGS
@given(score=scores, t=thresholds, verdict=verdicts, caps=cap_maps)
def test_supplied_score_never_capped_even_for_incomplete_caps(score, t, verdict, caps) -> None:
    raw = categorise(score, t)
    result = apply_verdict_cap(raw, verdict, {}, "SUPPLIED", score)
    assert result.final_category == raw
    assert result.applied_cap is None


# Feature: greenlighting-decision-companion, Property 33: The verdict cap bounds a FALLBACK
# category and never touches a SUPPLIED one
# **Validates: Requirements 23.3, 23.6**
@SETTINGS
@given(caps=cap_maps)
def test_valid_cap_mapping_is_accepted_by_config(caps) -> None:
    block = {v: (None if c is None else c.value) for v, c in caps.items()}
    cfg = parse_companion_config({"verdict_category_caps": block})
    assert dict(cfg.verdict_category_caps) == caps


# Feature: greenlighting-decision-companion, Property 33: The verdict cap bounds a FALLBACK
# category and never touches a SUPPLIED one
# **Validates: Requirements 23.6, 23.7**
@SETTINGS
@given(
    caps=cap_maps,
    missing=verdicts,
    bad=st.text(max_size=8).filter(lambda s: s not in {c.value for c in PremiereCategory}),
    bad_verdict=verdicts,
)
def test_invalid_cap_mapping_is_rejected_by_config(caps, missing, bad, bad_verdict) -> None:
    block = {v: (None if c is None else c.value) for v, c in caps.items()}
    without = {k: v for k, v in block.items() if k != missing}
    with pytest.raises(CompanionConfigError):
        parse_companion_config({"verdict_category_caps": without})
    with pytest.raises(CompanionConfigError):
        parse_companion_config({"verdict_category_caps": {**block, bad_verdict: bad}})
