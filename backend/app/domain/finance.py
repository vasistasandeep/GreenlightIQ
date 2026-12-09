"""Pure finance metrics for the Greenlighting Decision Companion (R1-R3).

IRR, Gross_Margin and Variance. No I/O, no database access, no floats. Every
monetary value is a :class:`decimal.Decimal` evaluated in a local 50-digit
context, so results are deterministic and independent of the caller's context.

Cash-flow convention (R1.2, design Decision 1): milestone month ``m`` maps to
period ``t = m - 1`` (``m <= 0`` clamps to period 0), mirroring the payback walk
in :mod:`app.domain.windowing`. The monthly margin is credited in every period
``0 .. H-1`` with ``H = max(horizon_months, last_milestone_period + 1)``.

The IRR solver scans a fixed monthly-rate grid for sign changes of the NPV and
bisects each bracket. It returns a rate only when exactly one root exists;
otherwise it returns ``NO_CONVERGENCE`` with a detail code, never picking one
root silently.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from functools import lru_cache
from typing import Literal

from app.domain.currency import ExchangeRate, normalize_to_usd

__all__ = [
    "ILLUSTRATIVE_IRR_LABEL",
    "NO_SIGN_CHANGE",
    "NO_CONVERGENCE",
    "NO_ROOT_IN_RANGE",
    "MULTIPLE_ROOTS",
    "ITERATION_LIMIT",
    "NO_REVENUE_BASIS",
    "NO_COMPARISON_FIGURE",
    "ZERO_REFERENCE",
    "CashFlowSeries",
    "IrrResult",
    "FigureOrNull",
    "VarianceResult",
    "build_cash_flow_series",
    "npv",
    "compute_irr",
    "gross_margin_pct",
    "variance",
]

# Reason codes (R1.4, R1.5, R2.2, R3.4, R3.5).
NO_SIGN_CHANGE = "NO_SIGN_CHANGE"
NO_CONVERGENCE = "NO_CONVERGENCE"
NO_REVENUE_BASIS = "NO_REVENUE_BASIS"
NO_COMPARISON_FIGURE = "NO_COMPARISON_FIGURE"
ZERO_REFERENCE = "ZERO_REFERENCE"

# Detail codes under NO_CONVERGENCE (design Decision 1).
NO_ROOT_IN_RANGE = "NO_ROOT_IN_RANGE"
MULTIPLE_ROOTS = "MULTIPLE_ROOTS"
ITERATION_LIMIT = "ITERATION_LIMIT"

#: Label for IRR and Gross_Margin computed from modeled cash flows (R25.1).
ILLUSTRATIVE_IRR_LABEL = "illustrative, based on modeled cash flows"

_PREC = 50
_PCT_QUANTUM = Decimal("0.01")
_HUNDRED = Decimal(100)

# Solver constants (design Decision 1).
_R_MIN = Decimal("-0.99")
_R_MAX = Decimal(10)
_LOG_START = Decimal("1e-6")
_LOG_POINTS = 300
_UNIFORM_STEP = Decimal("0.01")
_WIDTH_TOLERANCE = Decimal("1e-14")
_MERGE_DISTANCE = Decimal("1e-9")

Number = Decimal | int | str
# ``to_usd(currency, rate_date)`` returns the rate (or ExchangeRate) converting
# ``currency`` to USD on ``rate_date``; ``None`` means the rate is unavailable.
RateLookup = Callable[[str, date], ExchangeRate | Number | None]


def _to_decimal(value: Number, name: str = "value") -> Decimal:
    """Coerce to ``Decimal``; ``float`` (and ``bool``) raise ``TypeError``."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise TypeError(f"{name} must be numeric, not bool")
    if isinstance(value, (int, str)):
        return Decimal(value)
    raise TypeError(
        f"{name} must be Decimal, int, or str; got {type(value).__name__}"
    )


@dataclass(frozen=True)
class CashFlowSeries:
    """Net cash flow per monthly period; index 0 is the first milestone month."""

    flows: tuple[Decimal, ...]
    horizon_months: int


@dataclass(frozen=True)
class IrrResult:
    """IRR outcome. ``monthly_rate``/``annual_rate`` are null unless solved."""

    monthly_rate: Decimal | None
    annual_rate: Decimal | None
    reason_code: Literal["NO_SIGN_CHANGE", "NO_CONVERGENCE"] | None
    detail: Literal["NO_ROOT_IN_RANGE", "MULTIPLE_ROOTS", "ITERATION_LIMIT"] | None
    candidate_rates: tuple[Decimal, ...] = ()
    converged_npv: Decimal | None = None


@dataclass(frozen=True)
class FigureOrNull:
    """A figure, or null with the reason it could not be computed."""

    value: Decimal | None
    reason_code: str | None


@dataclass(frozen=True)
class VarianceResult:
    """Absolute and percentage variance, or nulls with a reason code."""

    absolute: Decimal | None
    percent: Decimal | None
    reason_code: str | None


def _milestone_fields(milestone: object) -> tuple[int, Decimal, str]:
    """Read ``(month, amount, currency)`` from an object or a mapping."""
    if isinstance(milestone, Mapping):
        month = milestone["month"]
        amount = milestone["amount"]
        currency = milestone.get("currency", "USD")
    else:
        month = milestone.month
        amount = milestone.amount
        currency = getattr(milestone, "currency", "USD")
    if isinstance(month, bool) or not isinstance(month, int):
        raise TypeError("milestone month must be an int")
    return month, _to_decimal(amount, "milestone amount"), str(currency or "USD")


def build_cash_flow_series(
    milestones: Iterable[object],
    monthly_margin: Number,
    horizon_months: int,
    rate_date: date | None,
    to_usd: RateLookup | None,
) -> CashFlowSeries:
    """Build the net monthly Cash_Flow_Series (R1.2).

    Args:
        milestones: Objects or mappings with ``month``, ``amount`` and optional
            ``currency``. Amounts are outflows.
        monthly_margin: Contribution inflow credited in every period.
        horizon_months: Configured horizon; extended to cover the last milestone.
        rate_date: Valuation rate date used for non-USD milestones.
        to_usd: ``(currency, rate_date) -> rate`` lookup for non-USD milestones.
            A ``None`` result raises ``MissingExchangeRateError``.
    """
    margin = _to_decimal(monthly_margin, "monthly_margin")
    if isinstance(horizon_months, bool) or not isinstance(horizon_months, int):
        raise TypeError("horizon_months must be an int")

    with localcontext() as ctx:
        ctx.prec = _PREC
        outflows: dict[int, Decimal] = {}
        last_period = 0
        for raw in milestones:
            month, amount, currency = _milestone_fields(raw)
            if currency != "USD":
                rate = to_usd(currency, rate_date) if to_usd is not None else None
                amount = normalize_to_usd(
                    amount, rate, rate_date=rate_date, from_currency=currency
                ).amount_usd
            period = month - 1 if month >= 1 else 0
            outflows[period] = outflows.get(period, Decimal(0)) - amount
            last_period = max(last_period, period)

        horizon = max(horizon_months, last_period + 1)
        flows = tuple(
            margin + outflows.get(t, Decimal(0)) for t in range(horizon)
        )
    return CashFlowSeries(flows=flows, horizon_months=horizon)


def _npv(flows: Sequence[Decimal], rate: Decimal) -> Decimal:
    """NPV inside the caller's (50-digit) context."""
    base = Decimal(1) + rate
    total = Decimal(0)
    for t, cf in enumerate(flows):
        total += cf / (base**t)
    return total


def npv(flows: Sequence[Decimal], monthly_rate: Decimal) -> Decimal:
    """Net present value ``sum(cf_t / (1 + r)^t)`` with exact integer powers."""
    rate = _to_decimal(monthly_rate, "monthly_rate")
    values = [_to_decimal(cf, "cash flow") for cf in flows]
    with localcontext() as ctx:
        ctx.prec = _PREC
        return _npv(values, rate)


@lru_cache(maxsize=1)
def _rate_grid() -> tuple[Decimal, ...]:
    """Fixed ascending monthly-rate grid, -0.99 to 10 (about 400 points)."""
    with localcontext() as ctx:
        ctx.prec = _PREC
        grid: list[Decimal] = []
        r = _R_MIN
        while r < 0:
            grid.append(r)
            r += _UNIFORM_STEP
        grid.append(Decimal(0))
        decades = (_R_MAX / _LOG_START).log10()
        for k in range(_LOG_POINTS + 1):
            if k == _LOG_POINTS:
                grid.append(_R_MAX)
            else:
                grid.append(_LOG_START * (Decimal(10) ** (decades * k / _LOG_POINTS)))
    return tuple(grid)


def _annual(monthly: Decimal) -> Decimal:
    return (Decimal(1) + monthly) ** 12 - 1


def compute_irr(
    flows: Sequence[Decimal],
    *,
    iteration_limit: int = 200,
    npv_tolerance: Decimal = Decimal("0.01"),
) -> IrrResult:
    """Compute the monthly and annualised IRR of a Cash_Flow_Series (R1.1-R1.5)."""
    values = [_to_decimal(cf, "cash flow") for cf in flows]
    tolerance = _to_decimal(npv_tolerance, "npv_tolerance")
    if isinstance(iteration_limit, bool) or not isinstance(iteration_limit, int):
        raise TypeError("iteration_limit must be an int")

    if not any(v > 0 for v in values) or not any(v < 0 for v in values):
        return IrrResult(None, None, NO_SIGN_CHANGE, None, ())

    with localcontext() as ctx:
        ctx.prec = _PREC
        grid = _rate_grid()
        fvals = [_npv(values, r) for r in grid]

        roots: list[tuple[Decimal, Decimal]] = []  # (rate, npv)
        limit_hit = False

        # Grid points already within tolerance are roots; consecutive hits are
        # one cluster represented by the point with the smallest |NPV|.
        i = 0
        hit = [abs(f) <= tolerance for f in fvals]
        hit_indices: set[int] = set()
        while i < len(grid):
            if hit[i]:
                j = i
                best = i
                while j + 1 < len(grid) and hit[j + 1]:
                    j += 1
                    if abs(fvals[j]) < abs(fvals[best]):
                        best = j
                roots.append((grid[best], fvals[best]))
                hit_indices.update(range(i, j + 1))
                i = j + 1
            else:
                i += 1

        for k in range(len(grid) - 1):
            if k in hit_indices or (k + 1) in hit_indices:
                continue
            fa, fb = fvals[k], fvals[k + 1]
            if (fa > 0) == (fb > 0):
                continue
            lo, hi, flo = grid[k], grid[k + 1], fa
            mid = (lo + hi) / 2
            fmid = _npv(values, mid)
            iterations = 0
            converged = False
            while True:
                mid = (lo + hi) / 2
                fmid = _npv(values, mid)
                if abs(fmid) <= tolerance or (hi - lo) < _WIDTH_TOLERANCE:
                    converged = True
                    break
                if iterations >= iteration_limit:
                    break
                iterations += 1
                if (fmid > 0) == (flo > 0):
                    lo, flo = mid, fmid
                else:
                    hi = mid
            if not converged:
                limit_hit = True
                continue
            roots.append((mid, fmid))

        if limit_hit:
            return IrrResult(None, None, NO_CONVERGENCE, ITERATION_LIMIT, ())

        roots.sort(key=lambda item: item[0])
        distinct: list[tuple[Decimal, Decimal]] = []
        for rate, f in roots:
            if distinct and abs(rate - distinct[-1][0]) < _MERGE_DISTANCE:
                continue
            distinct.append((rate, f))

        if not distinct:
            return IrrResult(None, None, NO_CONVERGENCE, NO_ROOT_IN_RANGE, ())
        if len(distinct) > 1:
            return IrrResult(
                None,
                None,
                NO_CONVERGENCE,
                MULTIPLE_ROOTS,
                tuple(rate for rate, _ in distinct),
            )

        rate, f = distinct[0]
        return IrrResult(rate, _annual(rate), None, None, (), f)


def gross_margin_pct(revenue_basis: Decimal, cost_usd: Decimal) -> FigureOrNull:
    """Gross_Margin ``(revenue - cost) / revenue * 100`` to 2 dp, half-even (R2.1, R2.2)."""
    revenue = _to_decimal(revenue_basis, "revenue_basis")
    cost = _to_decimal(cost_usd, "cost_usd")
    if revenue <= 0:
        return FigureOrNull(None, NO_REVENUE_BASIS)
    with localcontext() as ctx:
        ctx.prec = _PREC
        value = ((revenue - cost) / revenue * _HUNDRED).quantize(
            _PCT_QUANTUM, rounding=ROUND_HALF_EVEN
        )
    return FigureOrNull(value, None)


def variance(
    comparison: Decimal | None, reference: Decimal | None
) -> VarianceResult:
    """Variance of ``comparison`` against ``reference`` (R3.1, R3.4, R3.5)."""
    if comparison is None or reference is None:
        # Both figures must exist to compare; None is rejected before floats so
        # a missing figure never masks a type error on the other argument.
        if comparison is not None:
            _to_decimal(comparison, "comparison")
        if reference is not None:
            _to_decimal(reference, "reference")
        return VarianceResult(None, None, NO_COMPARISON_FIGURE)
    comp = _to_decimal(comparison, "comparison")
    ref = _to_decimal(reference, "reference")
    with localcontext() as ctx:
        ctx.prec = _PREC
        diff = comp - ref
        absolute = diff.quantize(_PCT_QUANTUM, rounding=ROUND_HALF_EVEN)
        if ref == 0:
            return VarianceResult(absolute, None, ZERO_REFERENCE)
        percent = (diff / ref * _HUNDRED).quantize(
            _PCT_QUANTUM, rounding=ROUND_HALF_EVEN
        )
    return VarianceResult(absolute, percent, None)
