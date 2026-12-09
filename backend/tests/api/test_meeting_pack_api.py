"""Route tests for ``GET /titles/{id}/meeting-pack`` (task 9.3).

In-memory session/audit doubles (no database), the real companion engine and the
real deck renderer; the rendered bytes are opened with python-pptx.

Validates: Requirements 9.1, 9.8, 9.9, 18.2
"""

from __future__ import annotations

import io
import uuid

from fastapi.testclient import TestClient
from pptx import Presentation

from app.api import deps
from app.main import create_app
from tests.api.test_companion_routes import _client, env  # noqa: F401

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def _url(env) -> str:  # noqa: F811
    return f"/api/v1/titles/{env.title_id}/meeting-pack"


def test_download_returns_openable_pptx_with_headers_and_audit(env) -> None:  # noqa: F811
    resp = _client(env).get(_url(env))
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == PPTX
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("attachment;") and ".pptx" in disposition

    prs = Presentation(io.BytesIO(resp.content))
    assert len(prs.slides) > 0

    assert len(env.audit.entries) == 1
    entry = env.audit.entries[0]
    assert entry["action"] == "meeting_pack_generated"
    assert entry["subject_id"] == env.title_id
    assert entry["actor"] is not None
    assert entry["after"]["title_version"] == 1
    assert entry["after"]["title_version_id"] == str(env.first.title_version_id)
    assert entry["model_version_id"] is not None
    assert entry["after"]["model_version_stamp"] == str(entry["model_version_id"])
    assert env.session.commits == 1


def test_unknown_title_is_404_with_no_file_and_no_audit(env) -> None:  # noqa: F811
    resp = _client(env).get(f"/api/v1/titles/{uuid.uuid4()}/meeting-pack")
    assert resp.status_code == 404
    assert resp.json()["error_code"] == "TITLE_NOT_FOUND"
    assert resp.headers["content-type"].startswith("application/json")
    assert env.audit.entries == []


def test_title_without_completed_valuation_is_descriptive_error(env) -> None:  # noqa: F811
    env.session.versions.clear()  # no title version -> nothing was valued
    resp = _client(env).get(_url(env))
    assert resp.status_code == 409
    body = resp.json()
    assert body["error_code"] == "VALUATION_NOT_COMPLETED"
    assert "no completed valuation" in body["message"]
    assert resp.headers["content-type"].startswith("application/json")
    assert env.audit.entries == []
    assert env.session.commits == 0


def test_service_credential_is_forbidden(env) -> None:  # noqa: F811
    app = create_app()
    app.dependency_overrides[deps.get_db_session] = lambda: env.session
    app.dependency_overrides[deps.get_audit_service] = lambda: env.audit
    resp = TestClient(app, raise_server_exceptions=False).get(
        _url(env), headers={"X-Service-Credential": "abc"}
    )
    assert resp.status_code == 403
    assert resp.json()["error_code"] == "SERVICE_CREDENTIAL_NOT_PERMITTED"
    assert env.audit.entries == []
