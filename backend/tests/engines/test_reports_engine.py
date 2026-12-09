"""Unit tests for the reports engine using in-memory read doubles."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.domain.deal_stage import DealStage
from app.engines.reports import ReportsEngine
from app.repositories.reports import (
    GroundTruthDate,
    LatestProjectionRow,
    TitleStageRow,
    TransitionRow,
)

T1, T2 = uuid.uuid4(), uuid.uuid4()
MV = uuid.uuid4()


def _at(month: int, day: int = 1) -> datetime:
    return datetime(2025, month, day, tzinfo=UTC)


class FakeRepo:
    async def latest_projections(self):
        return [
            LatestProjectionRow(T1, "GREENLIGHT", "APPROVED", _at(1), MV),
            LatestProjectionRow(T2, "PASS", "EVALUATED", _at(2), MV),
        ]

    async def ground_truth_dates(self):
        return [GroundTruthDate(T1, "cpvh", _at(1, 5)), GroundTruthDate(T1, "ltv_to_cost", _at(5))]

    async def deal_stage_transitions(self):
        return [
            TransitionRow(T1, {"deal_stage": "SCREENING"}, {"deal_stage": "EVALUATED"}, _at(1)),
            TransitionRow(T1, {"deal_stage": "EVALUATED"}, {"deal_stage": "APPROVED"}, _at(1, 11)),
            TransitionRow(T1, {"bad": 1}, None, _at(1, 12)),
        ]

    async def title_stages(self):
        return [TitleStageRow(T1, "APPROVED", _at(1)), TitleStageRow(T2, "EVALUATED", _at(2))]


class FakeModelVersions:
    async def get_active(self):
        return SimpleNamespace(
            model_version_id=MV, guardrail_params={"companion": {"ageing_bucket_days": [10]}}
        )

    async def get(self, _id):
        return await self.get_active()


class FakeBacktesting:
    async def audit(self, title_id):
        return {
            "title_id": title_id,
            "metrics": [
                {"metric": "cpvh", "predicted": Decimal("9"), "actual": Decimal("10"),
                 "excluded": False},
                {"metric": "ltv_to_cost", "predicted": Decimal("2"), "actual": Decimal("4"),
                 "excluded": False},
            ],
            "mape": None,
            "no_eligible_metrics": False,
        }


def _engine() -> ReportsEngine:
    return ReportsEngine(
        None,  # type: ignore[arg-type]
        repository=FakeRepo(),  # type: ignore[arg-type]
        model_versions=FakeModelVersions(),  # type: ignore[arg-type]
        backtesting=FakeBacktesting(),  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_funnel_counts_and_stamp() -> None:
    report = await _engine().funnel()
    assert report.funnel.total == 2
    assert report.funnel.counts["GREENLIGHT"][DealStage.APPROVED] == 1
    assert report.funnel.ratios["GREENLIGHT"] == Decimal("1.00")
    assert report.stamp.model_version_stamp == MV
    assert report.stamp.config_source == "MODEL_VERSION"


@pytest.mark.asyncio
async def test_accuracy_quarterly_periods_with_gap() -> None:
    report = await _engine().accuracy()
    assert [p.period for p in report.periods] == ["2025-Q1", "2025-Q2"]
    assert report.periods[0].mape == Decimal("10.00")
    assert report.periods[1].mape == Decimal("50.00")
    assert report.periods[0].model_versions == (str(MV),)


@pytest.mark.asyncio
async def test_turnaround_skips_malformed_and_uses_configured_buckets() -> None:
    report = await _engine().turnaround(now=_at(3))
    assert report.transition_count == 2
    assert report.stages[DealStage.EVALUATED].count == 1
    assert report.stages[DealStage.EVALUATED].median_seconds == Decimal(10 * 86400)
    assert [b.label for b in report.ageing] == ["0-10 days", "over 10 days"]
    # T1 aged from its last transition (Jan 11), T2 from creation (Feb 1); both > 10 days.
    assert set(report.ageing[1].title_ids) == {str(T1), str(T2)}
    assert report.ageing[0].count == 0
