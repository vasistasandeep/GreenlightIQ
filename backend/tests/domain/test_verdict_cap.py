"""Verdict cap on the FALLBACK category (Requirement 23, task 5.12)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.domain.categorisation import (
    DEFAULT_VERDICT_CATEGORY_CAPS,
    PremiereCategory,
    apply_verdict_cap,
)
from app.domain.companion_config import (
    DEFAULT_COMPANION_CONFIG,
    CompanionConfigError,
    config_to_dict,
    parse_companion_config,
)

A, B, C, A_PLUS = (
    PremiereCategory.A,
    PremiereCategory.B,
    PremiereCategory.C,
    PremiereCategory.A_PLUS,
)
CAPS = DEFAULT_VERDICT_CATEGORY_CAPS
S = Decimal("83.42")


def test_fallback_negotiate_hard_caps_a_to_b() -> None:
    r = apply_verdict_cap(A, "NEGOTIATE_HARD", CAPS, "FALLBACK", S)
    assert (r.raw_category, r.applied_cap, r.final_category, r.uncapped_score) == (A, B, B, S)


def test_fallback_pass_caps_to_c() -> None:
    assert apply_verdict_cap(A_PLUS, "PASS", CAPS, "FALLBACK", S).final_category == C


def test_lower_raw_is_not_raised_by_cap() -> None:
    r = apply_verdict_cap(C, "NEGOTIATE_HARD", CAPS, "FALLBACK", S)
    assert r.final_category == C and r.applied_cap == B


def test_greenlight_is_uncapped() -> None:
    r = apply_verdict_cap(A_PLUS, "GREENLIGHT", CAPS, "FALLBACK", S)
    assert r.final_category == A_PLUS and r.applied_cap is None


@pytest.mark.parametrize("verdict", ["GREENLIGHT", "NEGOTIATE_HARD", "PASS"])
def test_supplied_is_never_capped(verdict: str) -> None:
    r = apply_verdict_cap(A_PLUS, verdict, CAPS, "SUPPLIED", S)
    assert r.final_category == A_PLUS and r.applied_cap is None


def test_defaults_and_round_trip() -> None:
    assert DEFAULT_COMPANION_CONFIG.verdict_category_caps == {
        "GREENLIGHT": None,
        "NEGOTIATE_HARD": B,
        "PASS": C,
    }
    d = config_to_dict(DEFAULT_COMPANION_CONFIG)
    assert d["verdict_category_caps"] == {"GREENLIGHT": None, "NEGOTIATE_HARD": "B", "PASS": "C"}
    assert config_to_dict(parse_companion_config(d)) == d


@pytest.mark.parametrize(
    "caps",
    [
        {"GREENLIGHT": None, "NEGOTIATE_HARD": "B"},  # missing PASS
        {"GREENLIGHT": None, "NEGOTIATE_HARD": "B", "PASS": "D"},  # bad category
        {"GREENLIGHT": None, "NEGOTIATE_HARD": "B", "PASS": "C", "MAYBE": "C"},  # bad verdict
        {"GREENLIGHT": None, "NEGOTIATE_HARD": "b", "PASS": "C"},
        "B",
    ],
)
def test_invalid_cap_mappings_are_rejected(caps: object) -> None:
    with pytest.raises(CompanionConfigError):
        parse_companion_config({"verdict_category_caps": caps})
