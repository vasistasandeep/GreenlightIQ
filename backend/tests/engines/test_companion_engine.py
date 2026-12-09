"""Focused example tests for ``engines.companion.build_bundle`` (task 3.4).

Uses in-memory fakes for every collaborator (no database). Property tests for
the bundle (Properties 7, 8, 9, 11, 32) are task 3.5.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from app.domain.companion_config import ILLUSTRATIVE_LABEL
from app.domain.verdict_comparison import FinalisedFigures
from app.engines.companion import (
    EXCHANGE_RATE_UNAVAILABLE,
    CompanionCollaborators,
    _WriteForbidden,
    build_bundle,
)
from app.engines.guardrails import Guardrails_Engine, ValuationInputs
from app.repositories.exchange_rates import ExchangeRateRepository
from app.repositories.license_terms import LicenseTermRepository
from app.repositories.model_versions import ModelVersionRepository
from app.repositories.titles import TitleVersionRepository
from tests.engines.test_guardrails_properties import (
    FakeAuditService,
    FakeExchangeRateRepository,
    FakeInputProvider,
    FakeLicenseTermRepository,
    FakeProjectionRepository,
    FakeTelemetryRepository,
    FakeTitle,
    FakeTitleRepository,
    FakeVersioningEngine,
)

COST = Decimal("8000000.00")
TODAY = date(2026, 1, 1)


def _inputs() -> ValuationInputs:
    return ValuationInputs(
        churn_reduction_value=Decimal("2000000"),
        ltv=Decimal("150"),
        watch_time_elasticity=Decimal("0.6"),
        cpm=Decimal("28"),
        ad_impressions=Decimal("100000"),
        churn_reduction_pct=Decimal("2.0"),
        monthly_margin=Decimal("900000"),
        milestone_schedule=[{"month": 1, "amount": Decimal("8000000"), "currency": "USD"}],
    )


class _Versions:
    def __init__(self, snapshot: dict[str, Any] | None = None) -> None:
        self.row = SimpleNamespace(
            title_version_id=uuid.uuid4(),
            title_id=None,
            version_number=1,
            is_active=True,
            source_snapshot=snapshot or {},
        )

    async def get(self, _id: Any) -> Any:
        return self.row

    async def get_active(self, _title_id: Any) -> Any:
        return self.row


class _ModelVersions:
    async def get(self, _id: Any) -> None:
        return None

    async def get_active(self) -> None:
        return None


class _Rates:
    def __init__(self, inr_rate: Decimal | None = None) -> None:
        self.inr_rate = inr_rate

    async def get_rate(self, frm: str, to: str, on: date) -> Any:
        return await self.get_latest_rate(frm, to)

    async def get_latest_rate(self, frm: str, to: str) -> Any:
        if frm == "INR" and self.inr_rate is not None:
            return SimpleNamespace(
                rate=self.inr_rate, rate_date=TODAY, exchange_rate_id=uuid.uuid4()
            )
        return None


def _setup(
    *,
    snapshot: dict[str, Any] | None = None,
    inr_rate: Decimal | None = Decimal("0.012"),
) -> tuple[CompanionCollaborators, uuid.UUID, FakeAuditService, FakeProjectionRepository]:
    title_id = uuid.uuid4()
    title = FakeTitle(
        title_id=title_id,
        acquisition_cost_or_budget=COST,
        projected_viewing_hours=Decimal("2000000"),
    )
    provider = FakeInputProvider(_inputs())
    audit = FakeAuditService()
    projections = FakeProjectionRepository()
    engine = Guardrails_Engine(
        title_repository=FakeTitleRepository(title),
        projection_repository=projections,
        exchange_rate_repository=FakeExchangeRateRepository(),
        license_term_repository=FakeLicenseTermRepository(),
        telemetry_repository=FakeTelemetryRepository(),
        model_versioning_engine=FakeVersioningEngine(),
        audit_service=audit,
        input_provider=provider,
    )
    versions = _Versions(snapshot)
    versions.row.title_id = title_id
    collab = CompanionCollaborators(
        guardrails=engine,
        input_provider=provider,
        title_versions=versions,
        model_versions=_ModelVersions(),
        exchange_rates=_Rates(inr_rate),
        license_terms=FakeLicenseTermRepository(),
    )
    return collab, title_id, audit, projections


def _bundle(collab: CompanionCollaborators, title_id: uuid.UUID, **kw: Any):
    return asyncio.run(
        build_bundle(None, title_id, collaborators=collab, today=TODAY, **kw)
    )


def _scenario(collab: CompanionCollaborators, title_id: uuid.UUID):
    one = Decimal(1)
    return asyncio.run(
        collab.guardrails.evaluate_scenario(
            title_id, cost_multiplier=one, viewership_multiplier=one, churn_multiplier=one
        )
    )


def test_no_finalised_figures_has_no_comparison_and_matches_scenario() -> None:
    collab, tid, _, _ = _setup()
    bundle = _bundle(collab, tid)
    direct = _scenario(collab, tid)

    assert bundle.verdict_comparison is None
    assert "verdict_comparison" not in bundle.to_dict()
    assert bundle.benchmark.verdict == direct["recommendation_status"]
    assert bundle.benchmark.checks == [dict(c) for c in direct["explanation"]["checks"]]
    assert bundle.finance.finalised is None
    assert bundle.finance.variance["cost"].reason_code == "NO_COMPARISON_FIGURE"
    assert bundle.config_source == "DEFAULTS"
    assert bundle.config_applied["label"] == ILLUSTRATIVE_LABEL
    # Category falls back and is always a suggestion with score and thresholds.
    assert bundle.category.score_source == "FALLBACK"
    assert bundle.category.suggestion is True
    assert bundle.figure_sources["programming_total_score"] == "FALLBACK"
    assert bundle.routing_preview.rate_source == "EXCHANGE_RATES"
    assert not bundle.section_errors


def test_finalised_equal_to_modeled_shows_no_change() -> None:
    collab, tid, _, _ = _setup()
    direct = _scenario(collab, tid)
    figs = FinalisedFigures(
        cost=direct["normalized_cost_usd"],
        currency="USD",
        revenue=direct["ltv_total_modeled_value"],
        projected_viewing_hours=direct["inputs_snapshot"]["projected_viewing_hours"],
        churn_reduction_pct=direct["churn_reduction_pct"],
        monthly_margin=Decimal("900000"),
    )
    bundle = _bundle(collab, tid, finalised=figs)

    vc = bundle.verdict_comparison
    assert vc is not None and "verdict_comparison" in bundle.to_dict()
    assert vc["verdict_changed"] is False
    assert vc["benchmark"]["verdict"] == vc["finalised"]["verdict"] == bundle.benchmark.verdict
    assert all(d["delta"] in (None, Decimal(0)) for d in vc["deltas"])
    assert vc["unapplied_figures"] == []
    assert bundle.figure_sources["cost"] == "SUPPLIED"
    assert bundle.finance.variance["cost"].absolute == Decimal("0.00")
    assert bundle.finance.variance["revenue_basis"].absolute == Decimal("0.00")


def test_exchange_rate_miss_is_a_section_error_not_a_failure() -> None:
    collab, tid, _, _ = _setup(inr_rate=None)
    bundle = _bundle(collab, tid)

    assert bundle.routing_preview is None
    assert bundle.section_errors["routing_preview"].code == EXCHANGE_RATE_UNAVAILABLE
    assert bundle.benchmark.verdict in {"GREENLIGHT", "NEGOTIATE_HARD", "PASS"}
    assert bundle.finance is not None and bundle.category is not None


def test_fixed_override_rate_is_used_with_source() -> None:
    collab, tid, _, _ = _setup(inr_rate=None)

    class _MV:
        model_version_id = uuid.uuid4()
        guardrail_params = {
            "companion": {
                "fx_override": {"inr_to_usd_rate": "0.01", "effective_from": "2025-01-01"}
            }
        }

    class _MVs(_ModelVersions):
        async def get_active(self) -> Any:
            return _MV()

    collab.model_versions = _MVs()
    bundle = _bundle(collab, tid)

    assert bundle.config_source == "MODEL_VERSION"
    assert bundle.model_version_stamp == _MV.model_version_id
    assert bundle.routing_preview.rate_source == "FIXED_OVERRIDE"
    assert bundle.routing_preview.inr_amount == COST / Decimal("0.01")


def test_supplied_programming_score_labels_supplied() -> None:
    collab, tid, _, _ = _setup(snapshot={"programming_total_score": "88"})
    bundle = _bundle(collab, tid)
    assert bundle.category.score_source == "SUPPLIED"
    assert bundle.category.score == Decimal("88")
    assert bundle.category.value.value == "A_PLUS"
    assert bundle.figure_sources["programming_total_score"] == "SUPPLIED"


class _RecordingSession:
    """Session double that records every write-ish call."""

    def __init__(self) -> None:
        self.writes: list[str] = []

    async def get(self, *_a: Any, **_k: Any) -> None:
        return None

    async def execute(self, *_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(first=lambda: None, all=lambda: [])
        )

    def add(self, *_a: Any, **_k: Any) -> None:
        self.writes.append("add")

    def add_all(self, *_a: Any, **_k: Any) -> None:
        self.writes.append("add_all")

    async def delete(self, *_a: Any, **_k: Any) -> None:
        self.writes.append("delete")

    async def flush(self, *_a: Any, **_k: Any) -> None:
        self.writes.append("flush")

    async def commit(self, *_a: Any, **_k: Any) -> None:
        self.writes.append("commit")

    async def rollback(self, *_a: Any, **_k: Any) -> None:
        self.writes.append("rollback")


def test_bundle_performs_no_writes_commits_or_audit() -> None:
    collab, tid, audit, projections = _setup()
    session = _RecordingSession()
    # Real read repositories over the recording session; the engine's own write
    # collaborators are the forbidden guards the default wiring uses.
    collab.title_versions = TitleVersionRepository(session)
    collab.model_versions = ModelVersionRepository(session)
    collab.exchange_rates = ExchangeRateRepository(session)
    collab.license_terms = LicenseTermRepository(session)
    collab.guardrails._audit = _WriteForbidden("audit_service")
    collab.guardrails._projections = _WriteForbidden("projection_repository")

    bundle = asyncio.run(
        build_bundle(session, tid, collaborators=collab, today=TODAY)
    )

    assert bundle.benchmark.verdict
    assert session.writes == []
    assert audit.records == []
    assert projections.created is None


def _with_companion_block(collab: CompanionCollaborators, block: dict[str, Any]) -> None:
    class _MV:
        model_version_id = uuid.uuid4()
        guardrail_params = {"companion": block}

    class _MVs(_ModelVersions):
        async def get_active(self) -> Any:
            return _MV()

    collab.model_versions = _MVs()


def test_fallback_negotiate_hard_title_is_capped_at_b_with_raw_a() -> None:
    # The fake title is NEGOTIATE_HARD with fallback score 75.00 (raw A).
    collab, tid, _, _ = _setup()
    bundle = _bundle(collab, tid)
    cat = bundle.category

    assert bundle.benchmark.verdict == "NEGOTIATE_HARD"
    assert cat.score == Decimal("75.00") and cat.score_source == "FALLBACK"
    assert cat.raw_category.value == "A"
    assert cat.applied_cap.value == "B"
    assert cat.value.value == "B"
    assert cat.cap_label == ILLUSTRATIVE_LABEL
    d = bundle.to_dict()["category"]
    assert {"score", "raw_category", "applied_cap", "value", "score_source"} <= set(d)


def test_fallback_pass_cap_and_greenlight_none_via_configured_mapping() -> None:
    collab, tid, _, _ = _setup()
    _with_companion_block(
        collab,
        {"verdict_category_caps": {"GREENLIGHT": None, "NEGOTIATE_HARD": "C", "PASS": "C"}},
    )
    cat = _bundle(collab, tid).category
    assert (cat.raw_category.value, cat.applied_cap.value, cat.value.value) == ("A", "C", "C")
    assert cat.cap_label is None  # not the default mapping

    collab2, tid2, _, _ = _setup()
    _with_companion_block(
        collab2,
        {"verdict_category_caps": {"GREENLIGHT": None, "NEGOTIATE_HARD": None, "PASS": "C"}},
    )
    cat2 = _bundle(collab2, tid2).category
    assert cat2.applied_cap is None and cat2.value == cat2.raw_category


def test_supplied_score_is_never_capped_and_verdict_unchanged() -> None:
    collab, tid, _, _ = _setup(snapshot={"programming_total_score": "88"})
    bundle = _bundle(collab, tid)
    direct = _scenario(collab, tid)
    assert bundle.benchmark.verdict == direct["recommendation_status"] == "NEGOTIATE_HARD"
    assert bundle.category.applied_cap is None
    assert bundle.category.raw_category.value == bundle.category.value.value == "A_PLUS"
