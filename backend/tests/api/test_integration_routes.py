"""Integration_API route tests (task 5.7, companion R15.1, R15.5, R16, R17.1).

The engine functions are replaced with an in-memory fake so the tests exercise
the router, auth, rate limiting, error envelope and OpenAPI only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient

from app.api import deps
from app.api import integration as route_module
from app.core.db import get_db_session
from app.core.errors import IdempotencyConflictError, TitleNotFoundError
from app.core.rate_limit import RateLimiter
from app.core.security import SERVICE_CLAIM, SERVICE_NAME_CLAIM
from app.core.service_auth import SignedServiceCredentialVerifier
from app.main import create_app
from app.schemas.integration import IntegrationResponse

SECRET = "service-secret-for-tests-0123456789"
BASE = "/api/v1/integration/v1/titles"
TITLE_ID = uuid.uuid4()
VERSION_IDS = {1: uuid.uuid4(), 2: uuid.uuid4()}


def _credential() -> str:
    iat = datetime.now(UTC) - timedelta(minutes=1)
    return jwt.encode(
        {
            "iat": int(iat.timestamp()),
            "exp": int((iat + timedelta(days=30)).timestamp()),
            SERVICE_CLAIM: True,
            SERVICE_NAME_CLAIM: "workflow-system",
        },
        SECRET,
        algorithm="HS256",
    )


def _body(**over: Any) -> dict[str, Any]:
    body = {
        "external_id": "EXT-1",
        "title_name": "Night Train",
        "asset_type": "ORIGINAL_FILM",
        "cost": "12 Cr",
    }
    body.update(over)
    return body


def _response(external_id: str, version: int) -> IntegrationResponse:
    return IntegrationResponse.model_validate(
        {
            "external_id": external_id,
            "title_id": str(TITLE_ID),
            "title_version": version,
            "title_version_id": str(VERSION_IDS[version]),
            "model_version_stamp": str(uuid.uuid4()),
            "benchmark_verdict": {
                "verdict": "GREENLIGHT",
                "target_purchase_ceiling_usd": "1234567.80",
            },
        }
    )


class _FakeEngine:
    def __init__(self) -> None:
        self.stored: dict[tuple[str, str], tuple[dict, IntegrationResponse]] = {}
        self.versions: dict[str, list[IntegrationResponse]] = {}
        self.calls: list[tuple[str, str]] = []

    async def submit(self, session, caller, external_id, key, payload):
        self.calls.append((external_id, key))
        dumped = payload.model_dump(mode="json")
        prior = self.stored.get((external_id, key))
        if prior is not None:
            if prior[0] != dumped:
                raise IdempotencyConflictError("different payload")
            return prior[1]
        history = self.versions.setdefault(external_id, [])
        resp = _response(external_id, len(history) + 1)
        history.append(resp)
        self.stored[(external_id, key)] = (dumped, resp)
        return resp

    async def latest(self, session, caller, external_id, *, title_version=None):
        history = self.versions.get(external_id)
        if not history:
            raise TitleNotFoundError("none")
        if title_version is None:
            return history[-1]
        for item in history:
            if title_version in (item.title_version, item.title_version_id):
                return item
        raise TitleNotFoundError("no such version")


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    engine = _FakeEngine()
    monkeypatch.setattr(route_module, "submit_evaluation", engine.submit)
    monkeypatch.setattr(route_module, "get_latest_evaluation", engine.latest)
    app = create_app()
    verifier = SignedServiceCredentialVerifier(secret=SECRET, allowed_callers=["workflow-system"])
    limiter = RateLimiter(limit_per_minute=100)
    app.dependency_overrides[deps.get_service_verifier] = lambda: verifier
    app.dependency_overrides[deps.get_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_db_session] = lambda: object()
    client = TestClient(app, raise_server_exceptions=False)
    headers = {"X-Service-Credential": _credential(), "Idempotency-Key": "k1"}
    return client, engine, headers, app


def test_post_returns_response_and_replay_is_identical(env) -> None:
    client, engine, headers, _ = env
    first = client.post(f"{BASE}/EXT-1/evaluations", json=_body(), headers=headers)
    assert first.status_code == 200
    data = first.json()
    assert data["api_version"] == "1"
    assert data["benchmark_verdict"]["target_purchase_ceiling_usd"] == "1234567.80"
    replay = client.post(f"{BASE}/EXT-1/evaluations", json=_body(), headers=headers)
    assert replay.status_code == 200
    assert replay.json() == data
    assert engine.calls == [("EXT-1", "k1"), ("EXT-1", "k1")]


def test_conflict_returns_409_envelope(env) -> None:
    client, _, headers, _ = env
    client.post(f"{BASE}/EXT-1/evaluations", json=_body(), headers=headers)
    resp = client.post(f"{BASE}/EXT-1/evaluations", json=_body(title_name="Other"), headers=headers)
    assert resp.status_code == 409
    assert resp.json()["error_code"] == "IDEMPOTENCY_CONFLICT"


def test_invalid_body_returns_field_level_422(env) -> None:
    client, _, headers, _ = env
    resp = client.post(f"{BASE}/EXT-1/evaluations", json=_body(asset_type="NOPE"), headers=headers)
    assert resp.status_code == 422
    payload = resp.json()
    assert payload["error_code"] == "VALIDATION_FAILED"
    fields = payload["details"]["fields"]
    assert any(f["field"] == "asset_type" for f in fields)
    assert "detail" not in payload


def test_missing_body_field_and_bad_json_are_422(env) -> None:
    client, _, headers, _ = env
    body = _body()
    del body["cost"]
    resp = client.post(f"{BASE}/EXT-1/evaluations", json=body, headers=headers)
    assert resp.status_code == 422
    assert any(f["field"] == "cost" for f in resp.json()["details"]["fields"])
    bad = client.post(
        f"{BASE}/EXT-1/evaluations",
        content=b"{not json",
        headers={**headers, "Content-Type": "application/json"},
    )
    assert bad.status_code == 422
    assert bad.json()["error_code"] == "VALIDATION_FAILED"


def test_missing_idempotency_key_is_422_naming_header(env) -> None:
    client, _, headers, _ = env
    headers = {"X-Service-Credential": headers["X-Service-Credential"]}
    resp = client.post(f"{BASE}/EXT-1/evaluations", json=_body(), headers=headers)
    assert resp.status_code == 422
    body = resp.json()
    assert body["error_code"] == "VALIDATION_FAILED"
    assert body["details"]["fields"][0]["field"] == "Idempotency-Key"


def test_auth_failures_are_401(env) -> None:
    client, _, headers, _ = env
    no_cred = {"Idempotency-Key": "k1"}
    url = f"{BASE}/EXT-1/evaluations"
    assert client.post(url, json=_body(), headers=no_cred).status_code == 401
    bad = {**headers, "X-Service-Credential": "garbage"}
    assert client.post(url, json=_body(), headers=bad).status_code == 401
    assert client.get(f"{BASE}/EXT-1/evaluation").status_code == 401
    human = {"Authorization": "Bearer abc", "Idempotency-Key": "k1"}
    resp = client.post(f"{BASE}/EXT-1/evaluations", json=_body(), headers=human)
    assert resp.status_code == 401
    assert resp.json()["error_code"] == "UNAUTHENTICATED"


def test_service_credential_on_human_route_is_403(env) -> None:
    client, _, headers, _ = env
    resp = client.get(
        f"/api/v1/titles/{uuid.uuid4()}/companion",
        headers={"X-Service-Credential": headers["X-Service-Credential"]},
    )
    assert resp.status_code == 403


def test_rate_limit_returns_429_with_retry_after(env) -> None:
    client, _, headers, app = env
    limiter = RateLimiter(limit_per_minute=1)
    app.dependency_overrides[deps.get_rate_limiter] = lambda: limiter
    assert client.get(f"{BASE}/EXT-1/evaluation", headers=headers).status_code != 429
    limited = client.get(f"{BASE}/EXT-1/evaluation", headers=headers)
    assert limited.status_code == 429
    assert limited.json()["error_code"] == "RATE_LIMITED"
    assert 1 <= int(limited.headers["Retry-After"]) <= 60


def test_get_latest_and_title_version(env) -> None:
    client, _, headers, _ = env
    client.post(f"{BASE}/EXT-1/evaluations", json=_body(), headers=headers)
    client.post(
        f"{BASE}/EXT-1/evaluations",
        json=_body(title_name="v2"),
        headers={**headers, "Idempotency-Key": "k2"},
    )
    latest = client.get(f"{BASE}/EXT-1/evaluation", headers=headers)
    assert latest.status_code == 200
    assert latest.json()["title_version"] == 2
    v1 = client.get(f"{BASE}/EXT-1/evaluation?title_version=1", headers=headers)
    assert v1.json()["title_version"] == 1
    by_id = client.get(f"{BASE}/EXT-1/evaluation?title_version={VERSION_IDS[1]}", headers=headers)
    assert by_id.json()["title_version"] == 1
    bad = client.get(f"{BASE}/EXT-1/evaluation?title_version=abc", headers=headers)
    assert bad.status_code == 422
    assert bad.json()["details"]["fields"][0]["field"] == "title_version"
    missing = client.get(f"{BASE}/NOPE/evaluation", headers=headers)
    assert missing.status_code == 404


def test_openapi_documents_paths_and_schemas(env) -> None:
    client, _, _, _ = env
    spec = client.get("/api/v1/openapi.json").json()
    post = spec["paths"][f"{BASE}/{{external_id}}/evaluations"]["post"]
    get = spec["paths"][f"{BASE}/{{external_id}}/evaluation"]["get"]
    assert {"401", "409", "422", "429", "200"} <= set(post["responses"])
    assert {"401", "422", "429", "200"} <= set(get["responses"])
    assert any(p["name"] == "Idempotency-Key" and p["required"] for p in post["parameters"])
    assert "IntegrationEvaluationRequest" in spec["components"]["schemas"]
    assert "IntegrationResponse" in spec["components"]["schemas"]
