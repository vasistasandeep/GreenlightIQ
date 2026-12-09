"""Pure domain logic for the Benchmark vs Finalised-Figures verdict comparison.

The Benchmark_Verdict is always computed from modeled inputs. The
Finalised_Figures_Verdict is a derived, READ-ONLY comparison: this module only
validates finalised figures, maps them to engine overrides, labels figure
sources and builds the comparison block. It never calls the engine, never
touches persistence and never overwrites any stored verdict (Requirements 4.1,
4.6, 4.7).

Requirements: 4.2, 4.3, 4.4, 4.5, 4.7, 4.12, 4.13.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from app.domain.recommendation import GuardrailCheck

__all__ = [
    "COMPARISON_LABEL",
    "FIGURE_FIELDS",
    "FigureSource",
    "FieldError",
    "FinalisedFigures",
    "FinalisedOverrides",
    "Unapplied",
    "ChecksView",
    "validate_finalised_figures",
    "map_finalised_figures",
    "label_sources",
    "build_comparison",
]

COMPARISON_LABEL = (
    "comparison only; the Benchmark_Verdict remains the CineROI recommendation"
)

FigureSource = Literal["SUPPLIED", "FITTED", "FALLBACK"]

REVENUE_NOT_APPLICABLE = "REVENUE_NOT_APPLICABLE"
COST_NOT_NORMALIZED = "COST_NOT_NORMALIZED"

# Finalised figure field names (the keys of a submitted payload).
FIGURE_FIELDS: tuple[str, ...] = (
    "cost",
    "revenue",
    "projected_viewing_hours",
    "churn_reduction_pct",
    "monthly_margin",
    "programming_total_score",
)

# Fields for which a negative value is valid (a monthly margin can be a loss).
_NEGATIVE_ALLOWED = frozenset({"monthly_margin"})
_SCORE_MIN = Decimal("0")
_SCORE_MAX = Decimal("100")

_ZERO = Decimal("0")


@dataclass(frozen=True)
class FieldError:
    """A field-level validation error (R4.12)."""

    field: str
    code: str  # NON_NUMERIC | NON_FINITE | NEGATIVE | OUT_OF_RANGE | INVALID_CURRENCY
    message: str


@dataclass(frozen=True)
class FinalisedFigures:
    """Validated finalised figures. ``None`` means the figure was not supplied.

    ``cost`` is in ``currency`` (native); the caller normalizes to USD.
    ``revenue`` is the Revenue_Basis in USD.
    """

    cost: Decimal | None = None
    currency: str | None = None
    revenue: Decimal | None = None
    projected_viewing_hours: Decimal | None = None
    churn_reduction_pct: Decimal | None = None
    monthly_margin: Decimal | None = None
    programming_total_score: Decimal | None = None

    def supplied_fields(self) -> set[str]:
        """Names from :data:`FIGURE_FIELDS` that carry a value."""
        return {f for f in FIGURE_FIELDS if getattr(self, f) is not None}

    def is_empty(self) -> bool:
        return not self.supplied_fields()


@dataclass(frozen=True)
class FinalisedOverrides:
    """Input overrides for ``Guardrails_Engine.evaluate_scenario``.

    Attribute names match exactly what ``evaluate_scenario`` reads through
    ``getattr(input_overrides, name, None)``: ``cost_usd``,
    ``projected_viewing_hours``, ``churn_reduction_pct``,
    ``churn_reduction_value``, ``ad_impressions``, ``ltv``, ``cpm``,
    ``watch_time_elasticity`` and (added by task 3.2) ``monthly_margin``.
    ``ltv``, ``cpm`` and ``watch_time_elasticity`` are never overridden.
    """

    cost_usd: Decimal | None = None
    projected_viewing_hours: Decimal | None = None
    churn_reduction_pct: Decimal | None = None
    churn_reduction_value: Decimal | None = None
    ad_impressions: Decimal | None = None
    monthly_margin: Decimal | None = None
    ltv: None = None
    cpm: None = None
    watch_time_elasticity: None = None


@dataclass(frozen=True)
class Unapplied:
    """A supplied figure that could not be applied to the guardrail inputs."""

    field: str
    reason_code: str
    detail: str | None = None


# A verdict plus its guardrail checks: ``{"verdict": str, "checks": [...]}``.
ChecksView = Mapping[str, Any]


# --------------------------------------------------------------------------
# Validation (R4.12)
# --------------------------------------------------------------------------


def _parse_decimal(value: Any) -> tuple[Decimal | None, str | None]:
    """Return ``(decimal, error_code)``. Exactly one is non-None."""
    if isinstance(value, bool) or value is None:
        return None, "NON_NUMERIC"
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, (int, float, str)):
        try:
            d = Decimal(str(value).strip())
        except (InvalidOperation, ValueError):
            return None, "NON_NUMERIC"
    else:
        return None, "NON_NUMERIC"
    if not d.is_finite():
        return None, "NON_FINITE"
    return d, None


def validate_finalised_figures(
    raw: Mapping[str, Any],
) -> tuple[FinalisedFigures, list[FieldError]]:
    """Validate a raw finalised-figures payload.

    A key that is absent or ``None`` is "not supplied". Any supplied value that
    is non-numeric, non-finite or invalidly negative produces a field-level
    error naming the field. When any error exists the caller must persist
    nothing. Unknown keys are ignored.
    """
    errors: list[FieldError] = []
    values: dict[str, Decimal] = {}

    for name in FIGURE_FIELDS:
        if name not in raw or raw[name] is None:
            continue
        d, code = _parse_decimal(raw[name])
        if code == "NON_NUMERIC":
            errors.append(FieldError(name, code, f"{name} must be a number."))
            continue
        if code == "NON_FINITE":
            errors.append(FieldError(name, code, f"{name} must be a finite number."))
            continue
        assert d is not None
        if name == "programming_total_score":
            if not (_SCORE_MIN <= d <= _SCORE_MAX):
                errors.append(
                    FieldError(name, "OUT_OF_RANGE", f"{name} must be between 0 and 100.")
                )
                continue
        elif d < _ZERO and name not in _NEGATIVE_ALLOWED:
            errors.append(FieldError(name, "NEGATIVE", f"{name} must not be negative."))
            continue
        values[name] = d

    currency: str | None = None
    if "currency" in raw and raw["currency"] is not None:
        cur = raw["currency"]
        if isinstance(cur, str) and len(cur.strip()) == 3 and cur.strip().isalpha():
            currency = cur.strip().upper()
        else:
            errors.append(
                FieldError("currency", "INVALID_CURRENCY", "currency must be a 3-letter code.")
            )

    return FinalisedFigures(currency=currency, **values), errors


# --------------------------------------------------------------------------
# Mapping (R4.2)
# --------------------------------------------------------------------------


def map_finalised_figures(
    figs: FinalisedFigures,
    benchmark_inputs: Any,
    benchmark_total_value: Decimal | None,
    *,
    cost_usd: Decimal | None = None,
) -> tuple[FinalisedOverrides, list[Unapplied]]:
    """Map finalised figures to engine overrides.

    * ``cost`` -> ``cost_usd``. The caller normalizes a non-USD cost and passes
      it as ``cost_usd``; with no ``cost_usd`` a USD (or unspecified currency)
      cost is used as is, otherwise the cost is listed as unapplied with
      ``COST_NOT_NORMALIZED``.
    * ``revenue`` -> scale ``churn_reduction_value`` and ``ad_impressions`` by
      ``k = revenue / benchmark_total_value`` (so the recomputed total equals
      revenue and the SVOD/AVOD split is preserved). When the benchmark total is
      not positive: apply to ``churn_reduction_value`` alone if the benchmark
      ``ltv`` is positive, else list ``REVENUE_NOT_APPLICABLE``.
    * ``projected_viewing_hours``, ``churn_reduction_pct`` and ``monthly_margin``
      map directly. ``programming_total_score`` is not a guardrail input.
    """
    unapplied: list[Unapplied] = []
    kwargs: dict[str, Decimal] = {}

    if figs.cost is not None:
        if cost_usd is not None:
            kwargs["cost_usd"] = Decimal(cost_usd)
        elif figs.currency in (None, "USD"):
            kwargs["cost_usd"] = figs.cost
        else:
            unapplied.append(
                Unapplied("cost", COST_NOT_NORMALIZED, f"no USD amount for {figs.currency}")
            )

    if figs.revenue is not None:
        total = benchmark_total_value
        if total is not None and total > _ZERO:
            k = figs.revenue / total
            base_churn = getattr(benchmark_inputs, "churn_reduction_value", None)
            base_imps = getattr(benchmark_inputs, "ad_impressions", None)
            if base_churn is not None:
                kwargs["churn_reduction_value"] = Decimal(base_churn) * k
            if base_imps is not None:
                kwargs["ad_impressions"] = Decimal(base_imps) * k
            if base_churn is None and base_imps is None:
                unapplied.append(Unapplied("revenue", REVENUE_NOT_APPLICABLE, "no revenue drivers"))
        else:
            ltv = getattr(benchmark_inputs, "ltv", None)
            if ltv is not None and Decimal(ltv) > _ZERO:
                kwargs["churn_reduction_value"] = figs.revenue
            else:
                unapplied.append(
                    Unapplied("revenue", REVENUE_NOT_APPLICABLE, "benchmark total value is zero")
                )

    for name in ("projected_viewing_hours", "churn_reduction_pct", "monthly_margin"):
        value = getattr(figs, name)
        if value is not None:
            kwargs[name] = value

    return FinalisedOverrides(**kwargs), unapplied


# --------------------------------------------------------------------------
# Source labels (R4.3, R4.13)
# --------------------------------------------------------------------------


def label_sources(
    supplied_fields: set[str],
    fitted_fields: set[str],
    all_figures: Iterable[str] = FIGURE_FIELDS,
) -> dict[str, FigureSource]:
    """Label every figure: SUPPLIED > FITTED > FALLBACK.

    The result covers ``all_figures`` plus any supplied or fitted name, so no
    figure is left unlabelled.
    """
    names = set(all_figures) | set(supplied_fields) | set(fitted_fields)
    labels: dict[str, FigureSource] = {}
    for name in sorted(names):
        if name in supplied_fields:
            labels[name] = "SUPPLIED"
        elif name in fitted_fields:
            labels[name] = "FITTED"
        else:
            labels[name] = "FALLBACK"
    return labels


# --------------------------------------------------------------------------
# Comparison (R4.4, R4.5, R4.7)
# --------------------------------------------------------------------------


def _checks_by_name(view: ChecksView) -> dict[str, GuardrailCheck]:
    return {c["name"]: c for c in view.get("checks", [])}


def _check_dict(c: GuardrailCheck) -> dict[str, Any]:
    return dict(c)


def build_comparison(
    benchmark: ChecksView,
    finalised: ChecksView,
    unapplied: Sequence[Unapplied] = (),
) -> dict[str, Any]:
    """Build the ``verdict_comparison`` block.

    Each view is ``{"verdict": <status>, "checks": [GuardrailCheck, ...]}``.
    ``delta`` is finalised minus benchmark computed value (``None`` when either
    value is ``None``). The caller omits the block when no figure was supplied
    (R4.5); this function does not decide that.
    """
    b_checks = _checks_by_name(benchmark)
    f_checks = _checks_by_name(finalised)

    deltas: list[dict[str, Any]] = []
    for name, b in b_checks.items():
        f = f_checks.get(name)
        b_val = b["computed_value"]
        f_val = f["computed_value"] if f is not None else None
        delta = (
            Decimal(f_val) - Decimal(b_val)
            if b_val is not None and f_val is not None
            else None
        )
        deltas.append(
            {
                "name": name,
                "benchmark_value": b_val,
                "finalised_value": f_val,
                "delta": delta,
                "benchmark_passed": b["passed"],
                "finalised_passed": f["passed"] if f is not None else None,
            }
        )

    return {
        "label": COMPARISON_LABEL,
        "benchmark": {
            "verdict": benchmark["verdict"],
            "source": "BENCHMARK",
            "checks": [_check_dict(c) for c in benchmark.get("checks", [])],
        },
        "finalised": {
            "verdict": finalised["verdict"],
            "source": "FINALISED",
            "checks": [_check_dict(c) for c in finalised.get("checks", [])],
        },
        "deltas": deltas,
        "verdict_changed": benchmark["verdict"] != finalised["verdict"],
        "unapplied_figures": [
            {"field": u.field, "reason_code": u.reason_code, "detail": u.detail}
            for u in unapplied
        ],
    }
