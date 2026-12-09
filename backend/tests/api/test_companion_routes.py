"""Route tests for the Greenlighting Decision Companion (task 3.6).

Drives ``GET /titles/{id}/companion`` and ``POST /titles/{id}/companion/inputs``
through the TestClient with an in-memory session, the real
``TitleVersionRepository.append_version`` and the real ``build_bundle`` engine
over the shared in-memory guardrails fakes (no database).
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.api.companion as companion_api
from app.api import deps
from app.core.security import UserContext, UserRole
from app.engines.companion import build_bundle
from app.main import create_app
from app.models.title import Title
from app.models.title_version import TitleVersion
from app.repositories.titles import TitleVersionRepository
from tests.engines.test_companion_engine import TODAY, _setup


class _Session:
    """Minimal in-memory AsyncSession double (add/get/flush/commit)."""

    def __init__(self, title_id: uuid.UUID) -> None:
        self.titles = {title_id: SimpleNamespace(title_id=title_id, active_version_id=None)}
        self.versions: list[TitleVersion] = []
        self.commits = 0

    async def get(self, model: Any, ident: Any) -> Any:
        return self.titles.get(ident) if model is Title else None

    def add(self, obj: Any) -> None:
        if isinstance(obj, TitleVersion):
            if obj.title_version_id is None:
                obj.title_version_id = uuid.uuid4()
            self.versions.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1


class _Audit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def record(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch):
    collab, title_id, _, _ = _setup()
    session = _Session(title_id)
    first = TitleVersion(
        title_version_id=uuid.uuid4(),
        title_id=title_id,
        version_number=1,
        source_snapshot={"logline": "x"},
        is_active=True,
    )
    session.versions.append(first)
    session.titles[title_id].active_version_id = first.title_version_id
    audit = _Audit()

    async def get_active(self, tid):
        return next((v for v in self.session.versions if v.title_id == tid and v.is_active), None)

    async def latest(self, tid):
        numbers = (v.version_number for v in self.session.versions if v.title_id == tid)
        return max(numbers, default=0)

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

    collab.title_versions = TitleVersionRepository(session)

    async def fake_build(sess, tid, *, title_version_id=None):
        return await build_bundle(
            sess, tid, title_version_id=title_version_id, collaborators=collab, today=TODAY
        )

    monkeypatch.setattr(companion_api, "build_bundle", fake_build)
    return SimpleNamespace(title_id=title_id, session=session, audit=audit, first=first)


def _client(env, role: UserRole = UserRole.CFO) -> TestClient:
    app = create_app()
    actor = UserContext(user_id=uuid.uuid4(), display_name="U", role=role)
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    app.dependency_overrides[deps.get_db_session] = lambda: env.session
    app.dependency_overrides[deps.get_audit_service] = lambda: env.audit
    return TestClient(app, raise_server_exceptions=False)


def _url(env, suffix: str = "") -> str:
    return f"/api/v1/titles/{env.title_id}/companion{suffix}"


def test_get_without_figures_has_no_comparison_and_writes_nothing(env) -> None:
    resp = _client(env, UserRole.DATA_ANALYST).get(_url(env))
    assert resp.status_code == 200
    body = resp.json()
    assert "verdict_comparison" not in body
    assert isinstance(body["benchmark"]["figures"]["cost_usd"], str)
    assert body["title_version"]["version_number"] == 1
    assert len(env.session.versions) == 1
    assert env.audit.entries == []
    assert env.session.commits == 0


def test_post_valid_figures_appends_version_audit_and_returns_comparison(env) -> None:
    resp = _client(env).post(
        _url(env, "/inputs"),
        json={"cost": "6000000", "monthly_margin": "500000", "programming_total_score": "88"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "verdict_comparison" in body
    assert body["category"]["score_source"] == "SUPPLIED"
    assert body["title_version"]["version_number"] == 2

    v1, v2 = env.session.versions
    assert (v1.is_active, v2.is_active) == (False, True)
    assert v2.version_number == 2
    assert v1.source_snapshot == {"logline": "x"}  # earlier version untouched
    assert v2.source_snapshot["logline"] == "x"
    assert v2.source_snapshot["finalised_figures"]["cost"] == "6000000"
    assert v2.source_snapshot["programming_total_score"] == "88"
    assert "programming_total_score" not in v2.source_snapshot["finalised_figures"]
    assert env.session.titles[env.title_id].active_version_id == v2.title_version_id

    assert len(env.audit.entries) == 1
    entry = env.audit.entries[0]
    assert entry["action"] == "companion_inputs"
    assert entry["subject_id"] == env.title_id
    assert entry["before"]["title_version"] == 1 and entry["after"]["title_version"] == 2
    assert entry["before"]["finalised_figures"] is None
    assert entry["after"]["programming_total_score"] == "88"
    assert entry["model_version_id"] is not None
    assert env.session.commits == 1


def test_post_invalid_figures_is_422_with_field_errors_and_persists_nothing(env) -> None:
    resp = _client(env).post(
        _url(env, "/inputs"), json={"cost": "abc", "revenue": "-5", "monthly_margin": "10"}
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["error_code"] == "VALIDATION_FAILED"
    assert {f["field"] for f in body["details"]["fields"]} == {"cost", "revenue"}
    assert len(env.session.versions) == 1
    assert env.audit.entries == []
    assert env.session.commits == 0


def test_post_by_data_analyst_is_forbidden(env) -> None:
    resp = _client(env, UserRole.DATA_ANALYST).post(_url(env, "/inputs"), json={"cost": "1"})
    assert resp.status_code == 403
    assert len(env.session.versions) == 1
    assert env.audit.entries == []


def test_get_pinned_version_returns_earlier_figures(env) -> None:
    client = _client(env)
    assert client.post(_url(env, "/inputs"), json={"cost": "6000000"}).status_code == 200

    active = client.get(_url(env)).json()
    pinned = client.get(_url(env), params={"title_version": "1"}).json()
    by_id = client.get(_url(env), params={"title_version": str(env.first.title_version_id)}).json()

    assert "verdict_comparison" in active
    assert "verdict_comparison" not in pinned
    assert pinned["title_version"]["version_number"] == 1
    assert pinned["title_version"]["is_active"] is False
    assert by_id["title_version"]["version_number"] == 1
    assert len(env.session.versions) == 2  # GETs wrote nothing


def test_unknown_title_and_version_are_404(env) -> None:
    client = _client(env)
    assert client.get(f"/api/v1/titles/{uuid.uuid4()}/companion").status_code == 404
    assert client.get(_url(env), params={"title_version": "99"}).status_code == 404
