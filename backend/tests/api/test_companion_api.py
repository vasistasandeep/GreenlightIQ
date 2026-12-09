"""API-level invariance and versioning tests for the Decision Companion (task 3.8).

Drives the real routes (``GET /titles/{id}/companion`` and
``POST /titles/{id}/companion/inputs``) through the TestClient with an in-memory
session, the real ``TitleVersionRepository.append_version``, the real
``build_bundle`` engine and the real ``Guardrails_Engine`` over in-memory fakes.
No database is used.

The five canonical seeded titles (names and verdicts read from
``database/seed/generate_seed_sql.py``) are modelled the way
``tests/api/test_driver_input_capture.py`` models them: benign valuation inputs
tuned per seeded verdict so the real engine lands on the seeded recommendation.

Validates: Requirements 4.5, 4.6, 4.10, 4.11, 6.4, 18.4, 18.6, 20.1
"""

from __future__ import annotations

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import app.api.companion as companion_api
from app.core.security import UserRole
from app.engines.approvals import Approval_Workflow
from app.engines.companion import (
    CompanionCollaborators,
    _WriteForbidden,
    build_bundle,
)
from app.engines.guardrails import Guardrails_Engine, ValuationInputs
from app.engines.model_versioning import ModelVersioningEngine
from app.models.model_version import ModelVersion
from app.models.title_version import TitleVersion
from app.repositories.titles import TitleVersionRepository
from tests.api.test_companion_routes import _Audit, _client, _Session, _url
from tests.engines.test_companion_engine import TODAY, _ModelVersions, _Rates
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

# --------------------------------------------------------------------------- #
# Canonical seeded titles (bound to the seed generator, not hard-coded)
# --------------------------------------------------------------------------- #


def _load_seed() -> Any:
    path = Path(__file__).resolve().parents[3] / "database" / "seed" / "generate_seed_sql.py"
    spec = importlib.util.spec_from_file_location("generate_seed_sql_for_companion_api", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_SEED = _load_seed()
_BY_LABEL = {row[0]: row for row in _SEED.TITLES}

_CANONICAL = (
    ("title-aurora", "Aurora Protocol", "GREENLIGHT"),
    ("title-monsoon", "Monsoon Lanes", "GREENLIGHT"),
    ("title-echoes", "Echoes of 2019", "GREENLIGHT"),
    ("title-ledger", "The Ledger", "NEGOTIATE_HARD"),
    ("title-reruns", "Vintage Reruns Vol. 7", "PASS"),
)

_COST = Decimal("1000.00")
_MARGIN = Decimal("1000")


def _churn_and_milestones(verdict: str) -> tuple[Decimal, list[dict[str, Any]]]:
    """Churn % and milestone schedule that make the engine land on ``verdict``."""
    if verdict == "GREENLIGHT":
        return Decimal("2.0"), [{"month": 1, "amount": Decimal("1"), "currency": "USD"}]
    if verdict == "NEGOTIATE_HARD":  # lone correctable breach: payback 15 months
        return Decimal("2.0"), [
            {"month": 1, "amount": _MARGIN * Decimal(14), "currency": "USD"}
        ]
    if verdict == "PASS":  # non-correctable breach: churn below the 1.5 hurdle
        return Decimal("0.90"), [{"month": 1, "amount": Decimal("1"), "currency": "USD"}]
    raise AssertionError(verdict)


def _inputs_for(verdict: str) -> ValuationInputs:
    churn, milestones = _churn_and_milestones(verdict)
    return ValuationInputs(
        churn_reduction_value=Decimal("1"),
        ltv=Decimal("100"),
        watch_time_elasticity=Decimal("1"),
        cpm=Decimal("10"),
        ad_impressions=Decimal("1000"),
        churn_reduction_pct=churn,
        monthly_margin=_MARGIN,
        milestone_schedule=milestones,
    )


def _finalised_body(verdict: str) -> dict[str, str]:
    """Finalised figures equal to the benchmark figures (verdict must not move)."""
    churn, _ = _churn_and_milestones(verdict)
    return {
        "cost": str(_COST),
        "currency": "USD",
        "monthly_margin": str(_MARGIN),
        "churn_reduction_pct": str(churn),
    }


class _MemModelVersionRepo:
    """In-memory ``ModelVersionRepository`` double for ``ModelVersioningEngine``."""

    def __init__(self, initial_params: dict[str, Any] | None = None) -> None:
        self.rows: list[Any] = []
        self.add(
            ModelVersion(
                talent_pedigree_weight=Decimal("0.60"),
                narrative_trope_weight=Decimal("0.40"),
                guardrail_params=initial_params or {},
                supersedes_id=None,
                is_active=True,
            )
        )

    def add(self, row: Any) -> Any:
        row.model_version_id = uuid.uuid4()
        self.rows.append(row)
        return row

    async def get_active(self) -> Any:
        return next((r for r in self.rows if r.is_active), None)

    async def get(self, version_id: uuid.UUID) -> Any:
        return next((r for r in self.rows if r.model_version_id == version_id), None)

    async def update(self, row: Any, **values: Any) -> Any:
        for key, value in values.items():
            setattr(row, key, value)
        return row

    async def create(self, row: Any) -> Any:
        return self.add(row)


def _make_env(monkeypatch: pytest.MonkeyPatch, verdict: str, *, model_versions: Any = None):
    """Wire the routes to the real engine over in-memory collaborators."""
    title_id = uuid.uuid4()
    title = FakeTitle(
        title_id=title_id,
        acquisition_cost_or_budget=_COST,
        projected_viewing_hours=Decimal("1000000"),
    )
    provider = FakeInputProvider(_inputs_for(verdict))
    engine_audit = FakeAuditService()
    projections = FakeProjectionRepository()
    engine = Guardrails_Engine(
        title_repository=FakeTitleRepository(title),
        projection_repository=projections,
        exchange_rate_repository=FakeExchangeRateRepository(),
        license_term_repository=FakeLicenseTermRepository(),
        telemetry_repository=FakeTelemetryRepository(),
        model_versioning_engine=FakeVersioningEngine(),
        audit_service=engine_audit,
        input_provider=provider,
    )
    session = _Session(title_id)
    first = TitleVersion(
        title_version_id=uuid.uuid4(),
        title_id=title_id,
        version_number=1,
        source_snapshot={"logline": "seed"},
        is_active=True,
    )
    session.versions.append(first)
    session.titles[title_id].active_version_id = first.title_version_id

    async def get_active(self, tid):
        return next((v for v in self.session.versions if v.title_id == tid and v.is_active), None)

    async def latest(self, tid):
        return max((v.version_number for v in self.session.versions if v.title_id == tid), default=0)

    async def list_for(self, tid):
        return sorted(
            (v for v in self.session.versions if v.title_id == tid), key=lambda v: v.version_number
        )

    async def get(self, vid):
        return next((v for v in self.session.versions if v.title_version_id == vid), None)

    monkeypatch.setattr(TitleVersionRepository, "get_active", get_active)
    monkeypatch.setattr(TitleVersionRepository, "latest_version_number", latest)
    monkeypatch.setattr(TitleVersionRepository, "list_for_title", list_for)
    monkeypatch.setattr(TitleVersionRepository, "get", get)

    collab = CompanionCollaborators(
        guardrails=engine,
        input_provider=provider,
        title_versions=TitleVersionRepository(session),
        model_versions=model_versions or _ModelVersions(),
        exchange_rates=_Rates(Decimal("0.012")),
        license_terms=FakeLicenseTermRepository(),
    )

    async def fake_build(sess, tid, *, title_version_id=None):
        return await build_bundle(
            sess, tid, title_version_id=title_version_id, collaborators=collab, today=TODAY
        )

    monkeypatch.setattr(companion_api, "build_bundle", fake_build)
    return SimpleNamespace(
        title_id=title_id,
        session=session,
        audit=_Audit(),
        first=first,
        collab=collab,
        engine=engine,
        engine_audit=engine_audit,
        projections=projections,
    )


async def _direct_verdict(env: Any) -> tuple[str, list[dict[str, Any]], Decimal]:
    """The engine's own no-override verdict, checks and normalized cost."""
    one = Decimal(1)
    result = await env.engine.evaluate_scenario(
        env.title_id, cost_multiplier=one, viewership_multiplier=one, churn_multiplier=one
    )
    return (
        result["recommendation_status"],
        [dict(c) for c in result["explanation"]["checks"]],
        result["normalized_cost_usd"],
    )


# --------------------------------------------------------------------------- #
# Five canonical verdicts: identical with/without figures and after the routes
# --------------------------------------------------------------------------- #


def test_canonical_set_matches_seed_generator() -> None:
    """Names and verdicts used below are exactly the seed generator's."""
    for label, name, verdict in _CANONICAL:
        assert _BY_LABEL[label][1] == name
        assert _BY_LABEL[label][-1] == verdict


@pytest.mark.parametrize(("label", "name", "verdict"), _CANONICAL, ids=[c[1] for c in _CANONICAL])
async def test_canonical_verdict_identical_with_and_without_figures_and_after_routes(
    label: str, name: str, verdict: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Validates: Requirements 4.5, 4.6, 20.1

    The Benchmark_Verdict from the companion route equals the seeded verdict
    (and the engine's own verdict) before figures exist, after finalised figures
    are POSTed, and after further companion GET/POST calls. The finalised
    verdict (same figures as the benchmark) also equals it, and the
    ``verdict_comparison`` key appears only once figures exist.
    """
    seeded = _BY_LABEL[label][-1]
    assert seeded == verdict
    env = _make_env(monkeypatch, seeded)
    client = _client(env, UserRole.CFO)

    direct_verdict, direct_checks, _ = await _direct_verdict(env)
    assert direct_verdict == seeded

    before = client.get(_url(env))
    assert before.status_code == 200, before.text
    before_body = before.json()
    assert "verdict_comparison" not in before_body
    assert before_body["benchmark"]["verdict"] == seeded
    assert before_body["benchmark"]["checks"] == _jsonable(direct_checks)

    posted = client.post(_url(env, "/inputs"), json=_finalised_body(seeded))
    assert posted.status_code == 200, posted.text
    post_body = posted.json()
    assert post_body["benchmark"]["verdict"] == seeded
    assert post_body["verdict_comparison"]["benchmark"]["verdict"] == seeded
    assert post_body["verdict_comparison"]["finalised"]["verdict"] == seeded
    assert post_body["verdict_comparison"]["verdict_changed"] is False

    after = client.get(_url(env))
    assert after.json()["benchmark"] == before_body["benchmark"]
    assert after.json()["benchmark"]["verdict"] == seeded
    # The engine itself is unaffected by the companion calls.
    after_verdict, after_checks, _ = await _direct_verdict(env)
    assert (after_verdict, after_checks) == (seeded, direct_checks)
    # Pinning the pre-figures version still reproduces the same benchmark.
    pinned = client.get(_url(env), params={"title_version": "1"}).json()
    assert pinned["benchmark"] == before_body["benchmark"]
    assert "verdict_comparison" not in pinned
    # Nothing was persisted through the engine's projection or audit paths.
    assert env.projections.created is None
    assert env.engine_audit.records == []


def _jsonable(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return companion_api.to_json(checks)


# --------------------------------------------------------------------------- #
# Comparison route: no writes; Built_In_Gate unchanged (R4.6)
# --------------------------------------------------------------------------- #


async def test_comparison_route_writes_nothing_and_leaves_gate_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validates: Requirements 4.6, 20.1

    With a finalised figure that would flip the verdict (churn 0.5 -> PASS), the
    GET route returns the comparison but performs no writes (no version, audit,
    commit, projection) and the Built_In_Gate decision, computed from the
    Benchmark_Verdict and cost, is the same before and after.
    """
    env = _make_env(monkeypatch, "GREENLIGHT")
    client = _client(env, UserRole.CFO)
    body = {**_finalised_body("GREENLIGHT"), "churn_reduction_pct": "0.5"}
    assert client.post(_url(env, "/inputs"), json=body).status_code == 200

    versions_before = len(env.session.versions)
    audit_before = len(env.audit.entries)
    commits_before = env.session.commits
    _, _, cost_before = await _direct_verdict(env)
    gate_before = Approval_Workflow.requires_sign_off("GREENLIGHT", cost_before)

    for _ in range(2):
        resp = client.get(_url(env))
        assert resp.status_code == 200
        comp = resp.json()["verdict_comparison"]
        assert comp["benchmark"]["verdict"] == "GREENLIGHT"
        assert comp["finalised"]["verdict"] == "PASS"
        assert comp["verdict_changed"] is True
        assert "comparison only" in comp["label"]

    assert len(env.session.versions) == versions_before
    assert len(env.audit.entries) == audit_before
    assert env.session.commits == commits_before
    assert env.projections.created is None
    assert env.engine_audit.records == []

    verdict_after, _, cost_after = await _direct_verdict(env)
    assert verdict_after == "GREENLIGHT"  # recommendation_status never changes
    assert cost_after == cost_before
    assert Approval_Workflow.requires_sign_off(verdict_after, cost_after) is gate_before
    # The gate threshold is strict greater-than, and keyed on the benchmark verdict.
    assert Approval_Workflow.requires_sign_off("GREENLIGHT", Decimal("25000000")) is False
    assert Approval_Workflow.requires_sign_off("GREENLIGHT", Decimal("25000000.01")) is True
    assert Approval_Workflow.requires_sign_off("PASS", Decimal("30000000")) is False


async def test_bundle_build_uses_write_forbidden_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validates: Requirements 4.6

    Swapping the engine's write collaborators for guards that raise on any use
    does not break the GET route, proving the read path never touches them.
    """
    env = _make_env(monkeypatch, "GREENLIGHT")
    env.engine._audit = _WriteForbidden("audit_service")
    env.engine._projections = _WriteForbidden("projection_repository")
    resp = _client(env, UserRole.DATA_ANALYST).get(_url(env))
    assert resp.status_code == 200, resp.text


def test_verdict_comparison_key_absent_without_figures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validates: Requirements 4.5

    The key is absent (not null or empty) for a pre-figure version, while the
    Benchmark_Verdict is still returned.
    """
    env = _make_env(monkeypatch, "NEGOTIATE_HARD")
    body = _client(env).get(_url(env)).json()
    assert "verdict_comparison" not in body
    assert body["benchmark"]["verdict"] == "NEGOTIATE_HARD"


def test_score_only_post_does_not_create_a_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    """Validates: Requirements 4.5

    A Programming Total Score alone is not a guardrail figure, so no
    ``verdict_comparison`` block is emitted.
    """
    env = _make_env(monkeypatch, "GREENLIGHT")
    resp = _client(env).post(_url(env, "/inputs"), json={"programming_total_score": "88"})
    assert resp.status_code == 200, resp.text
    assert "verdict_comparison" not in resp.json()
    assert resp.json()["category"]["score_source"] == "SUPPLIED"


# --------------------------------------------------------------------------- #
# Inputs route appends versions; retrieval by version reproduces figures
# --------------------------------------------------------------------------- #


def test_inputs_route_appends_version_and_preserves_earlier_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validates: Requirements 4.10, 18.4

    Two POSTs append versions 2 and 3; every earlier version keeps its own
    snapshot unchanged, only the newest is active, and each POST writes exactly
    one ``companion_inputs`` audit entry.
    """
    env = _make_env(monkeypatch, "GREENLIGHT")
    client = _client(env)
    assert client.post(_url(env, "/inputs"), json={"cost": "1500"}).status_code == 200
    v2_snapshot = dict(env.session.versions[1].source_snapshot)
    assert client.post(_url(env, "/inputs"), json={"cost": "2500"}).status_code == 200

    v1, v2, v3 = env.session.versions
    assert [v.version_number for v in (v1, v2, v3)] == [1, 2, 3]
    assert [v.is_active for v in (v1, v2, v3)] == [False, False, True]
    assert v1.source_snapshot == {"logline": "seed"}
    assert v2.source_snapshot == v2_snapshot
    assert v2.source_snapshot["finalised_figures"]["cost"] == "1500"
    assert v3.source_snapshot["finalised_figures"]["cost"] == "2500"
    assert v3.source_snapshot["logline"] == "seed"
    assert env.session.titles[env.title_id].active_version_id == v3.title_version_id
    assert [e["action"] for e in env.audit.entries] == ["companion_inputs"] * 2
    assert env.audit.entries[1]["before"]["finalised_figures"]["cost"] == "1500"
    assert env.audit.entries[1]["after"]["finalised_figures"]["cost"] == "2500"


def test_retrieval_by_title_version_reproduces_earlier_figures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validates: Requirements 18.4, 18.6

    A GET pinned to an earlier title version (by number or by id) returns exactly
    the bundle the POST returned for that version, even after later versions
    exist; the unfigured first version still has no comparison.
    """
    env = _make_env(monkeypatch, "GREENLIGHT")
    client = _client(env)
    first_get = client.get(_url(env)).json()
    post1 = client.post(_url(env, "/inputs"), json={"cost": "1500"}).json()
    post2 = client.post(_url(env, "/inputs"), json={"cost": "2500"}).json()
    assert post1["finance"]["finalised"]["cost_usd"] != post2["finance"]["finalised"]["cost_usd"]

    v1, v2, v3 = env.session.versions
    by_number_2 = client.get(_url(env), params={"title_version": "2"}).json()
    by_id_2 = client.get(_url(env), params={"title_version": str(v2.title_version_id)}).json()
    by_number_1 = client.get(_url(env), params={"title_version": "1"}).json()
    latest = client.get(_url(env)).json()

    def comparable(body: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in body.items() if k != "title_version"}
        return out

    assert comparable(by_number_2) == comparable(post1)
    assert comparable(by_id_2) == comparable(post1)
    assert by_number_2["title_version"]["version_number"] == 2
    assert by_number_2["title_version"]["is_active"] is False
    assert comparable(latest) == comparable(post2)
    assert comparable(by_number_1) == comparable(first_get)
    assert "verdict_comparison" not in by_number_1
    assert len(env.session.versions) == 3  # retrieval wrote nothing
    assert v3.is_active


# --------------------------------------------------------------------------- #
# A new model version applies to later outputs only (R6.4)
# --------------------------------------------------------------------------- #


async def test_new_model_version_companion_block_applies_to_later_outputs_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validates: Requirements 6.4

    Forking a model version through ``ModelVersioningEngine.create_version`` with
    a new ``companion`` block changes the configuration (and stamp) of outputs
    produced afterwards. An earlier output keeps its stamp and config, the prior
    model-version row is not mutated (only deactivated), and re-reading the
    earlier output by its stamped model version reproduces the old config.
    """
    repo = _MemModelVersionRepo({"guardrail_params_marker": "v1"})

    class _MV:
        async def get(self, version_id: Any) -> Any:
            return await repo.get(version_id)

        async def get_active(self) -> Any:
            return await repo.get_active()

    env = _make_env(monkeypatch, "GREENLIGHT", model_versions=_MV())
    client = _client(env)
    assert client.post(_url(env, "/inputs"), json={"cost": "1000"}).status_code == 200

    old = client.get(_url(env)).json()
    old_row = repo.rows[0]
    old_params_snapshot = dict(old_row.guardrail_params)
    assert old["config_source"] == "DEFAULTS"
    assert old["model_version_stamp"] == str(old_row.model_version_id)
    assert old["config_applied"]["values"]["irr_horizon_months"] != 48

    new_block = {"irr_horizon_months": 48, "category_thresholds": {"a_plus_min": 90, "a_min": 75, "b_min": 60}}
    new_row = await ModelVersioningEngine(repo).create_version(  # type: ignore[arg-type]
        talent_pedigree_weight=old_row.talent_pedigree_weight,
        narrative_trope_weight=old_row.narrative_trope_weight,
        guardrail_params={**old_row.guardrail_params, "companion": new_block},
    )
    assert new_row.supersedes_id == old_row.model_version_id

    # The prior row is only deactivated; its parameters are untouched.
    assert old_row.is_active is False
    assert old_row.guardrail_params == old_params_snapshot
    assert "companion" not in old_row.guardrail_params

    # Later output: new stamp + new config.
    later = client.get(_url(env)).json()
    assert later["config_source"] == "MODEL_VERSION"
    assert later["model_version_stamp"] == str(new_row.model_version_id)
    assert later["config_applied"]["values"]["irr_horizon_months"] == 48
    assert later["config_applied"]["values"]["category_thresholds"]["a_plus_min"] == "90"
    # The benchmark verdict is not affected by the companion block.
    assert later["benchmark"] == old["benchmark"]

    # Earlier stamped output keeps its old config; reproducible by its stamp.
    assert old["config_applied"]["values"]["irr_horizon_months"] != 48
    reproduced = await build_bundle(
        None,
        env.title_id,
        model_version_id=old_row.model_version_id,
        collaborators=env.collab,
        today=TODAY,
    )
    assert reproduced.model_version_stamp == old_row.model_version_id
    assert reproduced.config_source == "DEFAULTS"
    assert companion_api.to_json(reproduced.config_applied) == old["config_applied"]
