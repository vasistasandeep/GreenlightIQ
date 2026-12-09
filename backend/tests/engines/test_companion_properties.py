"""Property tests for the companion bundle (task 3.5).

Properties 8, 9, 11 and 32 of the greenlighting-decision-companion design.
The async engine is driven with ``asyncio.run`` from sync tests and every fake
is built inside the test body (Hypothesis rejects function-scoped fixtures).
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.domain.verdict_comparison import FinalisedFigures
from app.engines.companion import (
    CompanionCollaborators,
    _WriteForbidden,
    build_bundle,
)
from app.engines.guardrails import Guardrails_Engine, ValuationInputs
from app.repositories.exchange_rates import ExchangeRateRepository
from app.repositories.license_terms import LicenseTermRepository
from app.repositories.model_versions import ModelVersionRepository
from app.repositories.titles import TitleVersionRepository
from tests.engines.test_companion_engine import (
    TODAY,
    _ModelVersions,
    _RecordingSession,
    _Rates,
    _Versions,
)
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

PBT = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

# --------------------------------------------------------------------------- #
# Strategies (realistic bounded values)
# --------------------------------------------------------------------------- #


def _dec(lo: str, hi: str, places: int = 2) -> st.SearchStrategy[Decimal]:
    return st.decimals(
        min_value=Decimal(lo), max_value=Decimal(hi), places=places, allow_nan=False
    )


_milestones = st.lists(
    st.builds(
        lambda m, a: {"month": m, "amount": a, "currency": "USD"},
        st.integers(1, 24),
        _dec("100000", "20000000"),
    ),
    min_size=1,
    max_size=4,
)

_title_inputs = st.fixed_dictionaries(
    {
        "cost": _dec("500000", "50000000"),
        "hours": _dec("100000", "20000000"),
        "ltv": _dec("20", "400"),
        "cpm": _dec("5", "60"),
        "impressions": _dec("10000", "5000000"),
        "churn_pct": _dec("0.1", "8.0"),
        "margin": _dec("100000", "3000000"),
        "milestones": _milestones,
    }
)

_finalised = st.builds(
    FinalisedFigures,
    cost=st.one_of(st.none(), _dec("500000", "50000000")),
    currency=st.just("USD"),
    revenue=st.one_of(st.none(), _dec("100000", "100000000")),
    projected_viewing_hours=st.one_of(st.none(), _dec("100000", "20000000")),
    churn_reduction_pct=st.one_of(st.none(), _dec("0.1", "8.0")),
    monthly_margin=st.one_of(st.none(), _dec("100000", "3000000")),
)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _setup(p: dict[str, Any]) -> tuple[CompanionCollaborators, uuid.UUID, Any, Any]:
    title_id = uuid.uuid4()
    title = FakeTitle(
        title_id=title_id,
        acquisition_cost_or_budget=p["cost"],
        projected_viewing_hours=p["hours"],
    )
    inputs = ValuationInputs(
        churn_reduction_value=Decimal("2000000"),
        ltv=p["ltv"],
        watch_time_elasticity=Decimal("0.6"),
        cpm=p["cpm"],
        ad_impressions=p["impressions"],
        churn_reduction_pct=p["churn_pct"],
        monthly_margin=p["margin"],
        milestone_schedule=list(p["milestones"]),
    )
    provider = FakeInputProvider(inputs)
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
    versions = _Versions()
    versions.row.title_id = title_id
    collab = CompanionCollaborators(
        guardrails=engine,
        input_provider=provider,
        title_versions=versions,
        model_versions=_ModelVersions(),
        exchange_rates=_Rates(Decimal("0.012")),
        license_terms=FakeLicenseTermRepository(),
    )
    return collab, title_id, audit, projections


def _bundle(collab: CompanionCollaborators, title_id: uuid.UUID, **kw: Any) -> Any:
    return asyncio.run(
        build_bundle(None, title_id, collaborators=collab, today=TODAY, **kw)
    )


def _scenario(collab: CompanionCollaborators, title_id: uuid.UUID) -> Any:
    one = Decimal(1)
    return asyncio.run(
        collab.guardrails.evaluate_scenario(
            title_id, cost_multiplier=one, viewership_multiplier=one, churn_multiplier=one
        )
    )


# --------------------------------------------------------------------------- #
# Properties
# --------------------------------------------------------------------------- #


# Feature: greenlighting-decision-companion, Property 8: Benchmark verdict is preserved
# **Validates: Requirements 4.1, 4.5, 4.8, 20.7**
@PBT
@given(p=_title_inputs, figs=_finalised)
def test_property_8_benchmark_preserved_regardless_of_finalised(
    p: dict[str, Any], figs: FinalisedFigures
) -> None:
    collab, tid, _, _ = _setup(p)
    direct = _scenario(collab, tid)
    plain = _bundle(collab, tid)
    with_figs = _bundle(collab, tid, finalised=figs)

    expected_checks = [dict(c) for c in direct["explanation"]["checks"]]
    for bundle in (plain, with_figs):
        assert bundle.benchmark.verdict == direct["recommendation_status"]
        assert bundle.benchmark.checks == expected_checks
    assert with_figs.benchmark == plain.benchmark
    if with_figs.verdict_comparison is not None:
        assert with_figs.verdict_comparison["benchmark"]["verdict"] == (
            direct["recommendation_status"]
        )


# Feature: greenlighting-decision-companion, Property 9: Supplying the modeled values
# yields an identical verdict
# **Validates: Requirements 4.9**
@PBT
@given(p=_title_inputs)
def test_property_9_modeled_values_yield_identical_verdict(p: dict[str, Any]) -> None:
    collab, tid, _, _ = _setup(p)
    direct = _scenario(collab, tid)

    without = _bundle(collab, tid)
    assert without.verdict_comparison is None
    assert "verdict_comparison" not in without.to_dict()

    figs = FinalisedFigures(
        cost=direct["normalized_cost_usd"],
        currency="USD",
        revenue=direct["ltv_total_modeled_value"],
        projected_viewing_hours=direct["inputs_snapshot"]["projected_viewing_hours"],
        churn_reduction_pct=direct["churn_reduction_pct"],
        monthly_margin=p["margin"],
    )
    bundle = _bundle(collab, tid, finalised=figs)
    vc = bundle.verdict_comparison
    assert vc is not None and "verdict_comparison" in bundle.to_dict()
    assert vc["verdict_changed"] is False
    # Identical views apart from the side label (BENCHMARK vs FINALISED).
    assert {k: v for k, v in vc["benchmark"].items() if k != "source"} == {
        k: v for k, v in vc["finalised"].items() if k != "source"
    }
    assert vc["benchmark"]["verdict"] == direct["recommendation_status"]
    assert all(d["delta"] in (None, Decimal(0)) for d in vc["deltas"])


# Feature: greenlighting-decision-companion, Property 11: Computing the comparison is
# read-only
# **Validates: Requirements 4.6**
@PBT
@given(p=_title_inputs, figs=_finalised)
def test_property_11_comparison_is_read_only(
    p: dict[str, Any], figs: FinalisedFigures
) -> None:
    collab, tid, audit, projections = _setup(p)
    session = _RecordingSession()
    collab.title_versions = TitleVersionRepository(session)
    collab.model_versions = ModelVersionRepository(session)
    collab.exchange_rates = ExchangeRateRepository(session)
    collab.license_terms = LicenseTermRepository(session)
    collab.guardrails._audit = _WriteForbidden("audit_service")
    collab.guardrails._projections = _WriteForbidden("projection_repository")
    audit_before = len(audit.records)

    bundle = asyncio.run(
        build_bundle(session, tid, collaborators=collab, today=TODAY, finalised=figs)
    )

    assert bundle.benchmark.verdict
    assert session.writes == []
    assert len(audit.records) == audit_before
    assert projections.created is None


# Feature: greenlighting-decision-companion, Property 32: Outputs are reproducible and
# stamped
# **Validates: Requirements 6.3, 18.1, 18.5**
@PBT
@given(p=_title_inputs, figs=st.one_of(st.none(), _finalised))
def test_property_32_reproducible_and_stamped(
    p: dict[str, Any], figs: FinalisedFigures | None
) -> None:
    collab, tid, _, _ = _setup(p)
    first = _bundle(collab, tid, finalised=figs)
    second = _bundle(collab, tid, finalised=figs)

    assert first == second
    assert first.to_dict() == second.to_dict()
    assert isinstance(first.model_version_stamp, uuid.UUID)
    assert first.config_applied["values"] and first.config_applied["label"]
    assert first.config_source in {"DEFAULTS", "MODEL_VERSION"}
    assert first.title_version["version_number"] == 1
    assert first.title_version["title_version_id"] is not None
