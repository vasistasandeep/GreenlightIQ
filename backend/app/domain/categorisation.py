"""Pure domain functions for Premiere Categorisation (Requirement 5).

Maps a Category_Score in ``[0, 100]`` to one of A_PLUS / A / B / C using
configurable minimum thresholds (each minimum inclusive, R5.1, R5.2), and
provides the deterministic FALLBACK score derived from guardrail checks when no
Programming Total Score is supplied (R5.7).

Errors:
    * :class:`ConfigError` (a ``ValueError``): invalid thresholds or fallback
      weights (R5.4). Callers loading configuration (e.g. ``companion_config``)
      must let this propagate at startup so partial thresholds are never used (R5.5).
    * :class:`ScoreOutOfRange` (a ``ValueError``): score outside 0..100 or
      non-finite (R5.3). No category is returned.

This module is pure: no I/O, no database access, no global state. All numeric
values are ``Decimal``; ``float`` arguments are rejected with ``TypeError``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from enum import Enum
from typing import Literal

from app.domain.recommendation import GuardrailCheck

__all__ = [
    "PremiereCategory",
    "CategoryThresholds",
    "ConfigError",
    "ScoreOutOfRange",
    "DEFAULT_THRESHOLDS",
    "DEFAULT_FALLBACK_WEIGHTS",
    "validate_thresholds",
    "categorise",
    "fallback_score",
    "VERDICTS",
    "VERDICT_ORDER",
    "DEFAULT_VERDICT_CATEGORY_CAPS",
    "CategoryResult",
    "apply_verdict_cap",
]

_ZERO = Decimal("0")
_ONE = Decimal("1")
_HUNDRED = Decimal("100")
_TWO_PLACES = Decimal("0.01")


class ConfigError(ValueError):
    """Raised when thresholds or fallback weights fail validation (R5.4, R5.5)."""


class ScoreOutOfRange(ValueError):
    """Raised when a Category_Score is outside 0..100 or non-finite (R5.3)."""


class PremiereCategory(str, Enum):  # noqa: UP042 - matches design / repo str-Enum style
    """Premiere category, ranked A_PLUS > A > B > C."""

    A_PLUS = "A_PLUS"
    A = "A"
    B = "B"
    C = "C"


@dataclass(frozen=True)
class CategoryThresholds:
    """Inclusive minimum scores for each category (defaults are illustrative,
    pending business confirmation)."""

    a_plus_min: Decimal = Decimal("85")
    a_min: Decimal = Decimal("70")
    b_min: Decimal = Decimal("55")


DEFAULT_THRESHOLDS = CategoryThresholds()

# Equal weights over the four guardrails (illustrative); must sum to 1.
DEFAULT_FALLBACK_WEIGHTS: dict[str, Decimal] = {
    "CPVH": Decimal("0.25"),
    "LTV_TO_COST": Decimal("0.25"),
    "CHURN_MITIGATION": Decimal("0.25"),
    "PAYBACK_HORIZON": Decimal("0.25"),
}


def _require_decimal(value: object, label: str) -> Decimal:
    if isinstance(value, float) or not isinstance(value, Decimal):
        raise TypeError(f"{label} must be a Decimal, got {type(value).__name__}")
    return value


def validate_thresholds(t: CategoryThresholds) -> None:
    """Validate thresholds (R5.4); raise :class:`ConfigError` when invalid.

    Requires finite values with ``a_plus_min > a_min > b_min`` and
    ``0 <= b_min <= 100``. Beyond R5.4, ``a_plus_min`` is also required to be at
    most 100 (a larger minimum would make A_PLUS unreachable); ``a_min`` is then
    bounded by the ordering rule.
    """
    for label, value in (
        ("a_plus_min", t.a_plus_min),
        ("a_min", t.a_min),
        ("b_min", t.b_min),
    ):
        _require_decimal(value, label)
        if not value.is_finite():
            raise ConfigError(f"Category threshold {label} must be finite, got {value}")
    if not t.a_plus_min > t.a_min:
        raise ConfigError(
            f"Category thresholds invalid: a_plus_min ({t.a_plus_min}) must be "
            f"greater than a_min ({t.a_min})"
        )
    if not t.a_min > t.b_min:
        raise ConfigError(
            f"Category thresholds invalid: a_min ({t.a_min}) must be greater than b_min ({t.b_min})"
        )
    if not _ZERO <= t.b_min <= _HUNDRED:
        raise ConfigError(
            f"Category thresholds invalid: b_min ({t.b_min}) must be between 0 and 100"
        )
    if t.a_plus_min > _HUNDRED:
        raise ConfigError(
            f"Category thresholds invalid: a_plus_min ({t.a_plus_min}) must be at most 100"
        )


def categorise(score: Decimal, t: CategoryThresholds) -> PremiereCategory:
    """Return the Premiere_Category for ``score`` (R5.1, R5.2, R5.9, R5.10).

    Each minimum is inclusive. Raises :class:`ScoreOutOfRange` for a score
    outside 0..100 or non-finite, and :class:`ConfigError` for invalid thresholds.
    """
    _require_decimal(score, "score")
    if not score.is_finite() or not _ZERO <= score <= _HUNDRED:
        raise ScoreOutOfRange(
            f"Category score must be a finite value between 0 and 100, got {score}"
        )
    validate_thresholds(t)
    if score >= t.a_plus_min:
        return PremiereCategory.A_PLUS
    if score >= t.a_min:
        return PremiereCategory.A
    if score >= t.b_min:
        return PremiereCategory.B
    return PremiereCategory.C


#: Verdicts the cap mapping must name (Requirement 23.7).
VERDICTS: tuple[str, ...] = ("GREENLIGHT", "NEGOTIATE_HARD", "PASS")

#: Categories from lowest to highest rank.
VERDICT_ORDER: tuple[PremiereCategory, ...] = (
    PremiereCategory.C,
    PremiereCategory.B,
    PremiereCategory.A,
    PremiereCategory.A_PLUS,
)

#: Illustrative default caps (pending business confirmation, R23.3).
DEFAULT_VERDICT_CATEGORY_CAPS: dict[str, PremiereCategory | None] = {
    "GREENLIGHT": None,
    "NEGOTIATE_HARD": PremiereCategory.B,
    "PASS": PremiereCategory.C,
}


@dataclass(frozen=True)
class CategoryResult:
    """Outcome of applying the verdict cap (R23.5). The score is never altered."""

    uncapped_score: Decimal
    raw_category: PremiereCategory
    applied_cap: PremiereCategory | None
    final_category: PremiereCategory
    score_source: Literal["SUPPLIED", "FALLBACK"]


def apply_verdict_cap(
    raw: PremiereCategory,
    verdict: str,
    caps: Mapping[str, PremiereCategory | None],
    source: Literal["SUPPLIED", "FALLBACK"],
    score: Decimal,
) -> CategoryResult:
    """Cap a FALLBACK category by the Benchmark_Verdict (R23.2, R23.4).

    ``final`` is the lower-ranked of ``raw`` and the cap for ``verdict`` when
    ``source`` is FALLBACK and the cap is not none; otherwise ``final == raw``.
    ``applied_cap`` is the configured cap that was consulted (None for SUPPLIED
    or when the verdict has no cap). Raises :class:`ConfigError` for a verdict
    missing from ``caps``.
    """
    if source != "FALLBACK":
        return CategoryResult(score, raw, None, raw, source)
    if verdict not in caps:
        raise ConfigError(f"No verdict category cap configured for verdict {verdict}")
    cap = caps[verdict]
    if cap is None:
        return CategoryResult(score, raw, None, raw, source)
    final = min(raw, cap, key=VERDICT_ORDER.index)
    return CategoryResult(score, raw, cap, final, source)


def _check_score(check: GuardrailCheck) -> Decimal:
    if check["passed"] and not check["breached"]:
        return _ONE
    shortfall = check["shortfall_magnitude"]
    if shortfall is None or not shortfall.is_finite():
        # Breached with no usable shortfall (unclassifiable / missing data).
        return _ZERO
    return min(_ONE, max(_ZERO, _ONE - shortfall))


def fallback_score(
    checks: Sequence[GuardrailCheck],
    weights: Mapping[str, Decimal] = DEFAULT_FALLBACK_WEIGHTS,
) -> Decimal:
    """Derive a FALLBACK Category_Score from guardrail checks (R5.7).

    Per check: 1 when passed; ``clamp(1 - shortfall_magnitude, 0, 1)`` when
    breached with a shortfall; 0 when breached with no shortfall (unclassifiable).
    Score = ``100 * sum(w_i * s_i)`` rounded half-even to two decimals, always in
    ``[0, 100]``.

    ``weights`` is keyed by guardrail name, must be non-negative, finite and sum
    to 1; every check's name must have a weight. Otherwise :class:`ConfigError`.
    """
    for name, w in weights.items():
        _require_decimal(w, f"weight[{name}]")
        if not w.is_finite() or w < _ZERO:
            raise ConfigError(
                f"Fallback weight for {name} must be finite and non-negative, got {w}"
            )
    if sum(weights.values(), _ZERO) != _ONE:
        raise ConfigError(f"Fallback weights must sum to 1, got {sum(weights.values(), _ZERO)}")
    total = _ZERO
    for check in checks:
        name = check["name"]
        if name not in weights:
            raise ConfigError(f"No fallback weight configured for check {name}")
        if check["shortfall_magnitude"] is not None:
            _require_decimal(check["shortfall_magnitude"], "shortfall_magnitude")
        total += weights[name] * _check_score(check)
    return (total * _HUNDRED).quantize(_TWO_PLACES, rounding=ROUND_HALF_EVEN)
