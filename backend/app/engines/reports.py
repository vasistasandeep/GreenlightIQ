"""Assurance reports engine (Requirements 12-14, 18.1).

Composes the ``SELECT``-only :class:`~app.repositories.reports.ReportsRepository`
with the pure ``app.domain.reports`` functions and stamps every report with the
model version and companion configuration applied (R18.1). The configuration is
read from ``model_versions.guardrail_params["companion"]`` through
``resolve_companion_config``, exactly as the companion bundle does.

Read-only guarantee: no method here writes to the database, flushes, commits or
records an audit entry (R14.6). Accuracy pairs come from
:meth:`Backtesting_Module.audit`, the same path the backtest scorecard uses, so
each period's MAPE equals the existing accuracy function over the same titles
(R13.1, R13.6) and existing backtest, calibration and dashboard outputs are not
touched (R13.5).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.companion_config import (
    CompanionConfig,
    ResolvedCompanionConfig,
    config_to_dict,
    resolve_companion_config,
)
from app.domain.deal_stage import DealStage
from app.domain.reports import (
    AgeBucket,
    AgeBucketSpec,
    AgeingTitle,
    Funnel,
    Granularity,
    PeriodAccuracy,
    PredictionPair,
    StageStats,
    StageTransition,
    TitleProjection,
    accuracy_series,
    ageing,
    stage_intervals,
    success_funnel,
    turnaround_stats,
)
from app.engines.backtesting import Backtesting_Module
from app.repositories.model_versions import ModelVersionRepository
from app.repositories.reports import ReportsRepository, TransitionRow

__all__ = [
    "AccuracyReport",
    "FunnelReport",
    "ReportStamp",
    "ReportsEngine",
    "TurnaroundReport",
]


@dataclass(frozen=True)
class ReportStamp:
    """Model version and configuration applied to a report (R18.1)."""

    model_version_stamp: uuid.UUID | None
    config_source: str
    config_applied: dict[str, Any]


@dataclass(frozen=True)
class FunnelReport:
    stamp: ReportStamp
    funnel: Funnel
    start: datetime | None = None
    end: datetime | None = None


@dataclass(frozen=True)
class AccuracyReport:
    stamp: ReportStamp
    granularity: Granularity
    periods: list[PeriodAccuracy]


@dataclass(frozen=True)
class TurnaroundReport:
    stamp: ReportStamp
    generated_at: datetime
    stages: dict[DealStage, StageStats]
    ageing: list[AgeBucket]
    #: Number of ``deal_stage_transition`` audit entries the report was built from.
    transition_count: int = 0
    note: str = field(
        default="Turnaround is derived from deal_stage_transition audit entries only."
    )


def _parse_transitions(rows: list[TransitionRow]) -> list[StageTransition]:
    """Map audit rows to domain transitions, skipping malformed entries."""
    out: list[StageTransition] = []
    for row in rows:
        try:
            before = (row.before_value or {})["deal_stage"]
            after = (row.after_value or {})["deal_stage"]
            out.append(
                StageTransition(
                    title_id=str(row.title_id),
                    from_stage=DealStage(before),
                    to_stage=DealStage(after),
                    at=row.created_at,
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return out


class ReportsEngine:
    """Builds the funnel, accuracy and turnaround reports (read-only)."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        repository: ReportsRepository | None = None,
        model_versions: ModelVersionRepository | None = None,
        backtesting: Backtesting_Module | None = None,
    ) -> None:
        self.session = session
        self.repository = repository or ReportsRepository(session)
        self.model_versions = model_versions or ModelVersionRepository(session)
        self.backtesting = backtesting or Backtesting_Module(session)

    async def _resolve(
        self, model_version_id: uuid.UUID | None
    ) -> tuple[ReportStamp, CompanionConfig]:
        if model_version_id is not None:
            mv = await self.model_versions.get(model_version_id)
        else:
            mv = await self.model_versions.get_active()
        resolved: ResolvedCompanionConfig = resolve_companion_config(
            getattr(mv, "guardrail_params", None)
        )
        stamp = ReportStamp(
            model_version_stamp=getattr(mv, "model_version_id", None),
            config_source=resolved.source,
            config_applied={
                "source": resolved.source,
                "label": resolved.label,
                "values": config_to_dict(resolved.config),
            },
        )
        return stamp, resolved.config

    async def funnel(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        model_version_id: uuid.UUID | None = None,
    ) -> FunnelReport:
        """Success funnel over each title's latest projection (R12)."""
        stamp, _ = await self._resolve(model_version_id)
        rows = await self.repository.latest_projections()
        projections = [
            TitleProjection(
                title_id=str(r.title_id),
                verdict=r.verdict,
                stage=DealStage(r.deal_stage),
                valued_at=r.valued_at,
            )
            for r in rows
        ]
        return FunnelReport(
            stamp=stamp,
            funnel=success_funnel(projections, start=start, end=end),
            start=start,
            end=end,
        )

    async def accuracy(
        self,
        granularity: Granularity = "QUARTER",
        *,
        model_version_id: uuid.UUID | None = None,
    ) -> AccuracyReport:
        """Predicted-versus-actual accuracy per period (R13).

        Pairs are produced by ``Backtesting_Module.audit`` so the pairing and
        zero-actual rules are the backtest scorecard's own.
        """
        stamp, _ = await self._resolve(model_version_id)
        dates = await self.repository.ground_truth_dates()
        versions = {
            str(r.title_id): str(r.model_version_id)
            for r in await self.repository.latest_projections()
        }
        recorded = {(d.title_id, d.metric_name): d.recorded_at for d in dates}

        pairs: list[PredictionPair] = []
        for title_id in dict.fromkeys(d.title_id for d in dates):
            scorecard = await self.backtesting.audit(title_id)
            for metric in scorecard["metrics"]:
                observed_at = recorded.get((title_id, metric["metric"]))
                if observed_at is None:
                    continue
                pairs.append(
                    PredictionPair(
                        title_id=str(title_id),
                        observed_at=observed_at,
                        actual=metric["actual"],
                        predicted=metric["predicted"],
                        model_version=versions.get(str(title_id)),
                    )
                )
        return AccuracyReport(
            stamp=stamp, granularity=granularity, periods=accuracy_series(pairs, granularity)
        )

    async def turnaround(
        self,
        *,
        now: datetime | None = None,
        buckets: tuple[AgeBucketSpec, ...] | None = None,
        model_version_id: uuid.UUID | None = None,
    ) -> TurnaroundReport:
        """Per-stage turnaround statistics and ageing buckets (R14).

        ``buckets`` overrides the configured ageing buckets (which default to
        0-7, 8-30 and over 30 days).
        """
        stamp, config = await self._resolve(model_version_id)
        now = now or datetime.now(UTC)
        rows = await self.repository.deal_stage_transitions()
        transitions = _parse_transitions(rows)

        latest: dict[str, datetime] = {}
        for t in transitions:
            if t.title_id not in latest or t.at > latest[t.title_id]:
                latest[t.title_id] = t.at
        titles = [
            AgeingTitle(
                title_id=str(t.title_id),
                stage=DealStage(t.deal_stage),
                since=latest.get(str(t.title_id), t.created_at),
            )
            for t in await self.repository.title_stages()
        ]
        return TurnaroundReport(
            stamp=stamp,
            generated_at=now,
            stages=turnaround_stats(stage_intervals(transitions)),
            ageing=ageing(titles, now, buckets or config.ageing_buckets),
            transition_count=len(transitions),
        )
