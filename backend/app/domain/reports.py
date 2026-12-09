"""Pure domain functions for the Assurance reports (Requirements 12-14).

Three reports are computed over plain input records, with no I/O, no database
access and no wall-clock reads (``now`` is always a parameter):

* **Success funnel** (R12): counts per (verdict, deal stage) over each title's
  latest projection, plus a per-verdict success ratio.
* **Accuracy series** (R13): predicted-versus-actual pairs bucketed into monthly
  or quarterly periods; each period's MAPE is :func:`app.domain.mape.compute_mape`
  over that period's ``(actual, predicted)`` pairs.
* **Turnaround and ageing** (R14): elapsed time between consecutive
  ``deal_stage_transition`` records per title, per-stage statistics, and ageing
  buckets for non-terminal titles.

Conventions
-----------
* Success ratio = titles whose stage is APPROVED or CLOSED_WON, divided by the
  verdict's title count, quantized to two decimals (ROUND_HALF_UP). ``None`` when
  the verdict has zero titles.
* Elapsed time is a ``Decimal`` number of seconds. A stage interval is the time
  between a transition into a stage and the next transition out of it; it is
  attributed to the stage that was left. Per-title intervals therefore sum to
  ``last_timestamp - first_timestamp`` (R14.7).
* Median and 90th percentile use the **nearest-rank** method on the sorted
  values: rank = ``ceil(p/100 * n)`` (1-based), so the result is always an
  observed value and ``min <= median <= p90 <= max``.
* Ageing is whole elapsed days (floor of seconds / 86400, negative clamped to 0)
  between the title's latest transition (or creation) and ``now``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from app.domain.deal_stage import TERMINAL_STAGES, DealStage
from app.domain.mape import compute_mape

__all__ = [
    "DEFAULT_AGEING_BUCKETS",
    "REACHED_STAGES",
    "AgeBucket",
    "AgeBucketSpec",
    "AgeingTitle",
    "Funnel",
    "Granularity",
    "Interval",
    "PeriodAccuracy",
    "PredictionPair",
    "StageStats",
    "StageTransition",
    "TitleProjection",
    "accuracy_series",
    "ageing",
    "bucket_period",
    "latest_per_title",
    "stage_intervals",
    "success_funnel",
    "turnaround_stats",
]

Granularity = Literal["MONTH", "QUARTER"]

#: Stages that count as "success" for the funnel ratio (R12.2).
REACHED_STAGES: frozenset[DealStage] = frozenset({DealStage.APPROVED, DealStage.CLOSED_WON})

#: Verdicts always present in the funnel, even with zero titles (R12.1, R12.3).
_DEFAULT_VERDICTS: tuple[str, ...] = ("GREENLIGHT", "NEGOTIATE_HARD", "PASS")

_RATIO_PRECISION = Decimal("0.01")
_SECONDS_PER_DAY = 86400


# --------------------------------------------------------------------------- #
# Input / output records
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class TitleProjection:
    """One valuation projection of a title (a row of the funnel input)."""

    title_id: str
    verdict: str
    stage: DealStage
    valued_at: datetime


@dataclass(frozen=True)
class Funnel:
    """Funnel result: ``counts[verdict][stage]`` and ``ratios[verdict]``."""

    counts: dict[str, dict[DealStage, int]]
    ratios: dict[str, Decimal | None]
    total: int


@dataclass(frozen=True)
class PredictionPair:
    """A dated predicted/actual metric pair for a title with ground truth."""

    title_id: str
    observed_at: datetime
    actual: Decimal
    predicted: Decimal
    model_version: str | None = None


@dataclass(frozen=True)
class PeriodAccuracy:
    """Accuracy for one period. ``mape`` is ``None`` when not computable."""

    period: str
    count: int
    mape: Decimal | None
    predicted: Decimal | None
    actual: Decimal | None
    absolute_error: Decimal | None
    model_versions: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class StageTransition:
    """A ``deal_stage_transition`` audit record."""

    title_id: str
    from_stage: DealStage
    to_stage: DealStage
    at: datetime


@dataclass(frozen=True)
class Interval:
    """Time a title spent in ``stage`` between two consecutive transitions."""

    title_id: str
    stage: DealStage
    start: datetime
    end: datetime
    seconds: Decimal


@dataclass(frozen=True)
class StageStats:
    """Turnaround statistics for one stage; stats are ``None`` when count is 0."""

    stage: DealStage
    count: int
    median_seconds: Decimal | None
    p90_seconds: Decimal | None
    min_seconds: Decimal | None
    max_seconds: Decimal | None


@dataclass(frozen=True)
class AgeingTitle:
    """A title for ageing. ``since`` is the latest transition, else creation."""

    title_id: str
    stage: DealStage
    since: datetime


@dataclass(frozen=True)
class AgeBucketSpec:
    """An ageing bucket: whole days up to and including ``max_days`` (None=open)."""

    label: str
    max_days: int | None


@dataclass(frozen=True)
class AgeBucket:
    label: str
    count: int
    title_ids: tuple[str, ...]


#: Default ageing buckets: 0-7 days, 8-30 days, over 30 days (R14.4).
DEFAULT_AGEING_BUCKETS: tuple[AgeBucketSpec, ...] = (
    AgeBucketSpec("0-7 days", 7),
    AgeBucketSpec("8-30 days", 30),
    AgeBucketSpec("over 30 days", None),
)


# --------------------------------------------------------------------------- #
# Funnel (R12)
# --------------------------------------------------------------------------- #


def latest_per_title(rows: Iterable[TitleProjection]) -> list[TitleProjection]:
    """Keep only each title's latest projection (R12.4).

    Latest is the greatest ``valued_at``; ties go to the later row in input
    order. Output is sorted by ``title_id`` for determinism.
    """
    best: dict[str, TitleProjection] = {}
    for row in rows:
        current = best.get(row.title_id)
        if current is None or row.valued_at >= current.valued_at:
            best[row.title_id] = row
    return [best[key] for key in sorted(best)]


def success_funnel(
    rows: Iterable[TitleProjection],
    *,
    start: datetime | None = None,
    end: datetime | None = None,
) -> Funnel:
    """Build the success funnel over each title's latest projection.

    ``start``/``end`` (both inclusive, optional) keep only titles whose *latest*
    valuation falls in the range (R12.5). Counts cover every verdict x stage
    combination (R12.1) and sum to the number of titles in scope (R12.6).
    """
    latest = latest_per_title(rows)
    if start is not None:
        latest = [r for r in latest if r.valued_at >= start]
    if end is not None:
        latest = [r for r in latest if r.valued_at <= end]

    verdicts = list(_DEFAULT_VERDICTS)
    verdicts.extend(sorted({r.verdict for r in latest} - set(verdicts)))

    counts: dict[str, dict[DealStage, int]] = {
        verdict: {stage: 0 for stage in DealStage} for verdict in verdicts
    }
    for row in latest:
        counts[row.verdict][DealStage(row.stage)] += 1

    ratios: dict[str, Decimal | None] = {}
    for verdict in verdicts:
        total = sum(counts[verdict].values())
        if total == 0:
            ratios[verdict] = None
            continue
        reached = sum(counts[verdict][stage] for stage in REACHED_STAGES)
        ratios[verdict] = (Decimal(reached) / Decimal(total)).quantize(
            _RATIO_PRECISION, rounding=ROUND_HALF_UP
        )
    return Funnel(counts=counts, ratios=ratios, total=len(latest))


# --------------------------------------------------------------------------- #
# Accuracy over time (R13)
# --------------------------------------------------------------------------- #


def bucket_period(ts: datetime, granularity: Granularity = "QUARTER") -> str:
    """Label the period containing ``ts``: ``YYYY-MM`` or ``YYYY-Qn`` (R13.2)."""
    if granularity == "MONTH":
        return f"{ts.year:04d}-{ts.month:02d}"
    if granularity == "QUARTER":
        return f"{ts.year:04d}-Q{(ts.month - 1) // 3 + 1}"
    raise ValueError(f"Unsupported granularity: {granularity!r}")


def _period_index(ts: datetime, granularity: Granularity) -> int:
    if granularity == "MONTH":
        return ts.year * 12 + (ts.month - 1)
    return ts.year * 4 + (ts.month - 1) // 3


def _index_label(index: int, granularity: Granularity) -> str:
    if granularity == "MONTH":
        year, month = divmod(index, 12)
        return f"{year:04d}-{month + 1:02d}"
    year, quarter = divmod(index, 4)
    return f"{year:04d}-Q{quarter + 1}"


def accuracy_series(
    pairs: Iterable[PredictionPair],
    granularity: Granularity = "QUARTER",
) -> list[PeriodAccuracy]:
    """Accuracy per period, oldest first, with empty gaps filled (R13.1-13.3, 13.6).

    Every pair lands in exactly one period. A period's ``mape`` is
    ``compute_mape`` over its ``(actual, predicted)`` pairs (so it is ``None``
    when no pair is eligible). Periods between the first and last populated
    period that hold no pairs are returned with count 0 and null figures.
    ``predicted``/``actual`` are period sums and ``absolute_error`` is the mean
    absolute error. ``model_versions`` lists the distinct versions used (R13.4).
    """
    by_index: dict[int, list[PredictionPair]] = defaultdict(list)
    for pair in pairs:
        by_index[_period_index(pair.observed_at, granularity)].append(pair)
    if not by_index:
        return []

    result: list[PeriodAccuracy] = []
    for index in range(min(by_index), max(by_index) + 1):
        label = _index_label(index, granularity)
        members = by_index.get(index, [])
        if not members:
            result.append(PeriodAccuracy(label, 0, None, None, None, None))
            continue
        n = Decimal(len(members))
        result.append(
            PeriodAccuracy(
                period=label,
                count=len(members),
                mape=compute_mape([(p.actual, p.predicted) for p in members]),
                predicted=sum((p.predicted for p in members), Decimal(0)),
                actual=sum((p.actual for p in members), Decimal(0)),
                absolute_error=sum((abs(p.actual - p.predicted) for p in members), Decimal(0)) / n,
                model_versions=tuple(sorted({p.model_version for p in members if p.model_version})),
            )
        )
    return result


# --------------------------------------------------------------------------- #
# Turnaround (R14.1, 14.2, 14.5, 14.7)
# --------------------------------------------------------------------------- #


def stage_intervals(transitions: Iterable[StageTransition]) -> list[Interval]:
    """Elapsed time between consecutive transitions of each title (R14.1).

    For a title with transitions t1..tn (sorted by time, stable), emits n-1
    intervals; interval i spans t_i..t_{i+1} and belongs to the stage left by
    t_{i+1} (``from_stage``). The sum per title is ``t_n - t_1`` (R14.7).
    Output is ordered by title id, then time.
    """
    by_title: dict[str, list[StageTransition]] = defaultdict(list)
    for transition in transitions:
        by_title[transition.title_id].append(transition)

    out: list[Interval] = []
    for title_id in sorted(by_title):
        ordered = sorted(by_title[title_id], key=lambda t: t.at)
        for prev, nxt in zip(ordered, ordered[1:], strict=False):
            out.append(
                Interval(
                    title_id=title_id,
                    stage=DealStage(nxt.from_stage),
                    start=prev.at,
                    end=nxt.at,
                    seconds=Decimal(str((nxt.at - prev.at).total_seconds())),
                )
            )
    return out


def _nearest_rank(sorted_values: Sequence[Decimal], percentile: int) -> Decimal:
    n = len(sorted_values)
    rank = max(1, -(-n * percentile // 100))  # ceil(n * p / 100), integer math
    return sorted_values[rank - 1]


def turnaround_stats(intervals: Iterable[Interval]) -> dict[DealStage, StageStats]:
    """Per-stage count, median and p90 (nearest rank) of elapsed seconds (R14.2).

    Every :class:`DealStage` is present; a stage with no intervals has count 0
    and null statistics (R14.5).
    """
    grouped: dict[DealStage, list[Decimal]] = defaultdict(list)
    for interval in intervals:
        grouped[DealStage(interval.stage)].append(interval.seconds)

    stats: dict[DealStage, StageStats] = {}
    for stage in DealStage:
        values = sorted(grouped.get(stage, []))
        if not values:
            stats[stage] = StageStats(stage, 0, None, None, None, None)
            continue
        stats[stage] = StageStats(
            stage=stage,
            count=len(values),
            median_seconds=_nearest_rank(values, 50),
            p90_seconds=_nearest_rank(values, 90),
            min_seconds=values[0],
            max_seconds=values[-1],
        )
    return stats


# --------------------------------------------------------------------------- #
# Ageing (R14.3, 14.4)
# --------------------------------------------------------------------------- #


def ageing(
    titles: Iterable[AgeingTitle],
    now: datetime,
    buckets: Sequence[AgeBucketSpec] = DEFAULT_AGEING_BUCKETS,
) -> list[AgeBucket]:
    """Group non-terminal titles by whole days since ``since`` (R14.3, 14.4).

    Titles in CLOSED_WON, CLOSED_LOST or PASSED are excluded. Buckets must have
    strictly increasing ``max_days`` and end with one open bucket
    (``max_days=None``) so every non-terminal title lands in exactly one bucket.
    """
    specs = list(buckets)
    if not specs or specs[-1].max_days is not None:
        raise ValueError("The last ageing bucket must be open-ended (max_days=None).")
    bounds = [s.max_days for s in specs[:-1]]
    if any(b is None or b < 0 for b in bounds) or any(
        a >= b for a, b in zip(bounds, bounds[1:], strict=False)
    ):
        raise ValueError("Ageing bucket bounds must be non-negative and increasing.")

    members: list[list[str]] = [[] for _ in specs]
    for title in sorted(titles, key=lambda t: t.title_id):
        if DealStage(title.stage) in TERMINAL_STAGES:
            continue
        seconds = (now - title.since).total_seconds()
        days = max(0, int(seconds // _SECONDS_PER_DAY))
        slot = len(specs) - 1
        for i, spec in enumerate(specs[:-1]):
            if days <= spec.max_days:  # type: ignore[operator]
                slot = i
                break
        members[slot].append(title.title_id)

    return [
        AgeBucket(label=spec.label, count=len(ids), title_ids=tuple(ids))
        for spec, ids in zip(specs, members, strict=True)
    ]
