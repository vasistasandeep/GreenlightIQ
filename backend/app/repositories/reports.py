"""Read-only queries for the Assurance reports (Requirements 12-14, 18.1).

Every method is a ``SELECT``: this repository never adds, updates or deletes a
row and never touches the audit trail, so a report request cannot change state
(R14.6). Rows come back as small frozen records; aggregation lives in the pure
``app.domain.reports`` module and is composed by ``app.engines.reports``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_log import AuditLog
from app.models.financial_projection import FinancialProjection
from app.models.historical_ground_truth import HistoricalGroundTruth
from app.models.title import Title

__all__ = [
    "DEAL_STAGE_TRANSITION_ACTION",
    "GroundTruthDate",
    "LatestProjectionRow",
    "ReportsRepository",
    "TitleStageRow",
    "TransitionRow",
]

#: Audit action written by ``PATCH /titles/{id}/deal-stage`` (see ``api/titles.py``).
DEAL_STAGE_TRANSITION_ACTION = "deal_stage_transition"


@dataclass(frozen=True)
class LatestProjectionRow:
    """A title's latest projection with its current deal stage."""

    title_id: uuid.UUID
    verdict: str
    deal_stage: str
    valued_at: datetime
    model_version_id: uuid.UUID


@dataclass(frozen=True)
class GroundTruthDate:
    """The most recent ground-truth submission time for one (title, metric)."""

    title_id: uuid.UUID
    metric_name: str
    recorded_at: datetime


@dataclass(frozen=True)
class TransitionRow:
    """A ``deal_stage_transition`` audit entry (``created_at`` is the event time)."""

    title_id: uuid.UUID
    before_value: dict[str, Any] | None
    after_value: dict[str, Any] | None
    created_at: datetime


@dataclass(frozen=True)
class TitleStageRow:
    """A title's current stage and creation time (ageing fallback)."""

    title_id: uuid.UUID
    deal_stage: str
    created_at: datetime


class ReportsRepository:
    """``SELECT``-only access used by the reports engine."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def latest_projections(self) -> list[LatestProjectionRow]:
        """Latest projection per title joined to the title's current deal stage.

        Titles without a projection, or whose latest projection has no verdict,
        are omitted (they have no Verdict to count).
        """
        stmt = (
            select(
                FinancialProjection.title_id,
                FinancialProjection.recommendation_status,
                Title.deal_stage,
                FinancialProjection.created_at,
                FinancialProjection.model_version_id,
            )
            .join(Title, Title.title_id == FinancialProjection.title_id)
            .distinct(FinancialProjection.title_id)
            .order_by(
                FinancialProjection.title_id,
                FinancialProjection.created_at.desc(),
                FinancialProjection.projection_id.desc(),
            )
        )
        result = await self.session.execute(stmt)
        return [
            LatestProjectionRow(
                title_id=row.title_id,
                verdict=row.recommendation_status,
                deal_stage=row.deal_stage,
                valued_at=row.created_at,
                model_version_id=row.model_version_id,
            )
            for row in result.all()
            if row.recommendation_status is not None
        ]

    async def ground_truth_dates(self) -> list[GroundTruthDate]:
        """Latest ``recorded_at`` per (title, metric) over all ground truth."""
        stmt = (
            select(
                HistoricalGroundTruth.title_id,
                HistoricalGroundTruth.metric_name,
                func.max(HistoricalGroundTruth.recorded_at).label("recorded_at"),
            )
            .group_by(HistoricalGroundTruth.title_id, HistoricalGroundTruth.metric_name)
            .order_by(HistoricalGroundTruth.title_id, HistoricalGroundTruth.metric_name)
        )
        result = await self.session.execute(stmt)
        return [
            GroundTruthDate(row.title_id, row.metric_name, row.recorded_at)
            for row in result.all()
        ]

    async def deal_stage_transitions(self) -> list[TransitionRow]:
        """All ``deal_stage_transition`` audit entries, oldest first."""
        stmt = (
            select(
                AuditLog.subject_id,
                AuditLog.before_value,
                AuditLog.after_value,
                AuditLog.created_at,
            )
            .where(AuditLog.action == DEAL_STAGE_TRANSITION_ACTION)
            .order_by(AuditLog.created_at, AuditLog.audit_id)
        )
        result = await self.session.execute(stmt)
        return [
            TransitionRow(row.subject_id, row.before_value, row.after_value, row.created_at)
            for row in result.all()
        ]

    async def title_stages(self) -> list[TitleStageRow]:
        """Every title's current deal stage and creation time."""
        stmt = select(Title.title_id, Title.deal_stage, Title.created_at).order_by(
            Title.title_id
        )
        result = await self.session.execute(stmt)
        return [TitleStageRow(r.title_id, r.deal_stage, r.created_at) for r in result.all()]
