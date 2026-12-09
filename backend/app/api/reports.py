"""Assurance report routes (human, SSO session; read-only).

* ``GET /reports/funnel`` - success funnel by verdict and deal stage (R12).
* ``GET /reports/accuracy`` - predicted-versus-actual accuracy per period (R13).
* ``GET /reports/turnaround`` - per-stage turnaround and ageing buckets (R14).

All routes require ``Operation.VALUATION`` and are read-only. Service credentials
are rejected by the human auth dependency. Every report carries the model
version and companion configuration applied (R18.1). Turnaround derives from
``deal_stage_transition`` audit entries only, and says so in ``coverage_note``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.deps import SessionDep, require_operation
from app.core.errors import ValidationFailedError
from app.domain.reports import AgeBucketSpec, ageing
from app.engines.rbac import Operation
from app.engines.reports import ReportsEngine, ReportStamp

router = APIRouter(
    prefix="/reports",
    tags=["reports"],
    dependencies=[Depends(require_operation(Operation.VALUATION))],
)

TURNAROUND_COVERAGE_NOTE = (
    "Turnaround and ageing are derived from deal_stage_transition audit entries only. "
    "Stage changes made without such an entry are not reflected."
)


# --------------------------------------------------------------------------- #
# Response models
# --------------------------------------------------------------------------- #
class ReportStampOut(BaseModel):
    model_version_stamp: str | None
    config_source: str
    config_applied: dict[str, Any]


class FunnelResponse(BaseModel):
    stamp: ReportStampOut
    start: datetime | None
    end: datetime | None
    total: int
    counts: dict[str, dict[str, int]]
    ratios: dict[str, str | None]


class AccuracyPeriodOut(BaseModel):
    period: str
    count: int
    mape: str | None
    predicted: str | None
    actual: str | None
    absolute_error: str | None
    model_versions: list[str]


class AccuracyResponse(BaseModel):
    stamp: ReportStampOut
    granularity: Literal["monthly", "quarterly"]
    periods: list[AccuracyPeriodOut]


class StageStatsOut(BaseModel):
    stage: str
    count: int
    median_seconds: str | None
    p90_seconds: str | None
    min_seconds: str | None
    max_seconds: str | None


class AgeBucketOut(BaseModel):
    label: str
    count: int
    title_ids: list[str]


class TurnaroundResponse(BaseModel):
    stamp: ReportStampOut
    generated_at: datetime
    transition_count: int
    coverage_note: str
    stages: list[StageStatsOut]
    ageing: list[AgeBucketOut]


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _s(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _stamp(stamp: ReportStamp) -> ReportStampOut:
    return ReportStampOut(
        model_version_stamp=(
            None if stamp.model_version_stamp is None else str(stamp.model_version_stamp)
        ),
        config_source=stamp.config_source,
        config_applied=stamp.config_applied,
    )


def _invalid(field: str, message: str) -> ValidationFailedError:
    return ValidationFailedError(
        message,
        details={"fields": [{"field": field, "code": "INVALID", "message": message}]},
    )


def parse_buckets(raw: str) -> tuple[AgeBucketSpec, ...]:
    """Parse ``"7,30"`` into buckets 0-7, 8-30 and over 30 days."""
    try:
        days = [int(p.strip()) for p in raw.split(",")]
    except ValueError as exc:
        raise _invalid("buckets", "buckets must be comma-separated whole days, e.g. 7,30.") from exc
    if not days or any(d < 0 or d > 36_500 for d in days):
        raise _invalid("buckets", "bucket bounds must be between 0 and 36500 days.")
    specs: list[AgeBucketSpec] = []
    prev: int | None = None
    for d in days:
        label = f"0-{d} days" if prev is None else f"{prev + 1}-{d} days"
        specs.append(AgeBucketSpec(label, d))
        prev = d
    specs.append(AgeBucketSpec(f"over {days[-1]} days", None))
    try:
        ageing([], datetime.now().astimezone(), specs)
    except ValueError as exc:
        raise _invalid("buckets", f"invalid buckets: {exc}") from exc
    return tuple(specs)


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
@router.get("/funnel", response_model=FunnelResponse, summary="Success funnel report.")
async def get_funnel(
    session: SessionDep,
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
) -> FunnelResponse:
    for name, value in (("start", start), ("end", end)):
        if value is not None and value.tzinfo is None:
            raise _invalid(name, f"{name} must include a timezone offset.")
    if start is not None and end is not None and start > end:
        raise _invalid("start", "start must not be after end.")
    try:
        report = await ReportsEngine(session).funnel(start=start, end=end)
    except TypeError as exc:  # naive/aware datetime mix
        raise _invalid("start", "start and end must both include a timezone offset.") from exc
    f = report.funnel
    return FunnelResponse(
        stamp=_stamp(report.stamp),
        start=report.start,
        end=report.end,
        total=f.total,
        counts={
            verdict: {stage.value: n for stage, n in stages.items()}
            for verdict, stages in f.counts.items()
        },
        ratios={verdict: _s(r) for verdict, r in f.ratios.items()},
    )


@router.get("/accuracy", response_model=AccuracyResponse, summary="Accuracy over time.")
async def get_accuracy(
    session: SessionDep,
    granularity: Annotated[Literal["monthly", "quarterly"], Query()] = "quarterly",
) -> AccuracyResponse:
    engine_value: Literal["MONTH", "QUARTER"] = "MONTH" if granularity == "monthly" else "QUARTER"
    report = await ReportsEngine(session).accuracy(engine_value)
    return AccuracyResponse(
        stamp=_stamp(report.stamp),
        granularity=granularity,
        periods=[
            AccuracyPeriodOut(
                period=p.period,
                count=p.count,
                mape=_s(p.mape),
                predicted=_s(p.predicted),
                actual=_s(p.actual),
                absolute_error=_s(p.absolute_error),
                model_versions=list(p.model_versions),
            )
            for p in report.periods
        ],
    )


@router.get("/turnaround", response_model=TurnaroundResponse, summary="Turnaround and ageing.")
async def get_turnaround(
    session: SessionDep,
    buckets: Annotated[
        str | None,
        Query(description="Ageing bucket upper bounds in days, e.g. '7,30'."),
    ] = None,
) -> TurnaroundResponse:
    specs = parse_buckets(buckets) if buckets else None
    report = await ReportsEngine(session).turnaround(buckets=specs)
    return TurnaroundResponse(
        stamp=_stamp(report.stamp),
        generated_at=report.generated_at,
        transition_count=report.transition_count,
        coverage_note=TURNAROUND_COVERAGE_NOTE,
        stages=[
            StageStatsOut(
                stage=stage.value,
                count=s.count,
                median_seconds=_s(s.median_seconds),
                p90_seconds=_s(s.p90_seconds),
                min_seconds=_s(s.min_seconds),
                max_seconds=_s(s.max_seconds),
            )
            for stage, s in report.stages.items()
        ],
        ageing=[
            AgeBucketOut(label=b.label, count=b.count, title_ids=list(b.title_ids))
            for b in report.ageing
        ],
    )
