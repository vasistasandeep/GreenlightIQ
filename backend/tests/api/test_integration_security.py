"""Integration_API security and contract tests (task 5.9).

Covers companion R15.1, R15.9, R16.1, R16.5, R16.8, R16.9, R20.3 and R20.6:

* the OpenAPI document is an additive-only superset of a committed snapshot of
  the integration contract, and no pre-existing human operation was removed;
* a service credential is refused (403) on every human route;
* a bearer token is refused (401) on integration routes, a missing credential
  is 401, and the per-caller rate limit returns 429 with ``Retry-After``;
* ``production_safety_errors`` flags a missing or reused service secret;
* migration 0006 only adds tables and indexes (drops only in ``downgrade``).

Regenerate the snapshot (only for a deliberate, additive contract change)::

    $env:UPDATE_OPENAPI_SNAPSHOT=1; pytest tests/api/test_integration_security.py
"""

from __future__ import annotations

import ast
import json
import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient

from app.api import deps
from app.core.config import Settings
from app.core.db import get_db_session
from app.core.rate_limit import RateLimiter
from app.core.security import SERVICE_CLAIM, SERVICE_NAME_CLAIM
from app.core.service_auth import SignedServiceCredentialVerifier
from app.main import create_app

SECRET = "service-secret-for-tests-0123456789"
INTEGRATION_PREFIX = "/api/v1/integration/v1"
BASE = f"{INTEGRATION_PREFIX}/titles"
SNAPSHOT_PATH = Path(__file__).parent / "snapshots" / "integration_openapi_v1.json"
MIGRATION_PATH = (
    Path(__file__).resolve().parents[3]
    / "database"
    / "migrations"
    / "versions"
    / "0006_companion_integration.py"
)
ROOT_SCHEMAS = ("IntegrationEvaluationRequest", "IntegrationResponse")
INTEGRATION_PATHS = (
    f"{BASE}/{{external_id}}/evaluations",
    f"{BASE}/{{external_id}}/evaluation",
)
_DOC_KEYS = {"description", "title", "summary", "example", "examples", "operationId"}

#: Human routes that are legitimately reachable without ``get_current_user``
#: (they never authenticate a user), so a service credential is not refused.
EXEMPT_HUMAN_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/health"): "public readiness probe; no user authentication",
    ("POST", "/api/v1/auth/login"): "public SSO assertion exchange; issues the session",
    ("GET", "/api/v1/dashboard/summary"): (
        "read-only portfolio aggregate, intentionally unauthenticated (app/api/dashboard.py)"
    ),
    ("POST", "/api/v1/auth/logout"): (
        "reads only the bearer session token it revokes; a service credential alone "
        "is refused with 401 (asserted in test_logout_refuses_service_credential)"
    ),
}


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


@pytest.fixture()
def app_client():
    app = create_app()
    verifier = SignedServiceCredentialVerifier(secret=SECRET, allowed_callers=["workflow-system"])
    limiter = RateLimiter(limit_per_minute=100)
    app.dependency_overrides[deps.get_service_verifier] = lambda: verifier
    app.dependency_overrides[deps.get_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_db_session] = lambda: object()
    return app, TestClient(app, raise_server_exceptions=False)


# --------------------------------------------------------------------------- #
# OpenAPI snapshot (R15.1, R15.9, R20.3)
# --------------------------------------------------------------------------- #


def _strip(node: Any) -> Any:
    """Drop documentation-only keys so wording edits are not contract changes."""
    if isinstance(node, dict):
        return {
            k: _strip(v) for k, v in node.items() if k not in _DOC_KEYS or not isinstance(v, str)
        }
    if isinstance(node, list):
        return [_strip(v) for v in node]
    return node


def _refs(node: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str):
                found.add(v.rsplit("/", 1)[-1])
            else:
                found |= _refs(v)
    elif isinstance(node, list):
        for v in node:
            found |= _refs(v)
    return found


def _human_operations(spec: dict[str, Any]) -> list[str]:
    ops = []
    for path, item in spec["paths"].items():
        if path.startswith(INTEGRATION_PREFIX):
            continue
        for method in item:
            if method in {"get", "post", "put", "patch", "delete"}:
                ops.append(f"{method.upper()} {path}")
    return sorted(ops)


def _build_snapshot(spec: dict[str, Any]) -> dict[str, Any]:
    paths = {p: _strip(spec["paths"][p]) for p in INTEGRATION_PATHS}
    schemas_all = spec["components"]["schemas"]
    needed: set[str] = set(ROOT_SCHEMAS)
    frontier = set(needed) | _refs(paths)
    while frontier:
        name = frontier.pop()
        needed.add(name)
        for ref in _refs(schemas_all[name]):
            if ref not in needed:
                frontier.add(ref)
    return {
        "paths": paths,
        "schemas": {n: _strip(schemas_all[n]) for n in sorted(needed)},
        "human_operations": _human_operations(spec),
    }


def _assert_superset(snap: Any, live: Any, where: str) -> None:
    """``live`` must contain everything in ``snap`` (additive-only changes)."""
    if isinstance(snap, dict):
        assert isinstance(live, dict), f"{where}: type changed"
        for key, value in snap.items():
            assert key in live, f"{where}: '{key}' was removed"
            if key == "required":
                continue  # handled by _check_required
            _assert_superset(value, live[key], f"{where}.{key}")
    elif isinstance(snap, list):
        assert isinstance(live, list), f"{where}: type changed"
        for item in snap:
            assert item in live, f"{where}: {item!r} was removed or changed"
    else:
        assert snap == live, f"{where}: changed {snap!r} -> {live!r}"


def _check_required(snap: dict[str, Any], live: dict[str, Any], schema: str) -> None:
    old = set(snap.get("required", []))
    new = set(live.get("required", []))
    if schema == "IntegrationEvaluationRequest":
        assert new <= old, f"{schema}: new required request fields {sorted(new - old)}"
    else:
        assert old <= new, f"{schema}: required response fields removed {sorted(old - new)}"


def test_openapi_additive_only_against_snapshot(app_client) -> None:
    _, client = app_client
    spec = client.get("/api/v1/openapi.json").json()
    if os.environ.get("UPDATE_OPENAPI_SNAPSHOT") == "1":
        SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT_PATH.write_text(
            json.dumps(_build_snapshot(spec), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    live_paths = {p: _strip(spec["paths"][p]) for p in INTEGRATION_PATHS}
    for path, item in snapshot["paths"].items():
        assert path in spec["paths"], f"integration path removed: {path}"
        _assert_superset(item, live_paths[path], path)
    live_schemas = spec["components"]["schemas"]
    for name, schema in snapshot["schemas"].items():
        assert name in live_schemas, f"schema removed: {name}"
        live = _strip(live_schemas[name])
        _assert_superset(schema, live, name)
        _check_required(schema, live, name)


def test_openapi_contains_integration_paths_and_schemas(app_client) -> None:
    _, client = app_client
    spec = client.get("/api/v1/openapi.json").json()
    assert set(INTEGRATION_PATHS) <= set(spec["paths"])
    assert set(ROOT_SCHEMAS) <= set(spec["components"]["schemas"])


def test_integration_response_schema_is_typed(app_client) -> None:
    """The integrating team must see the real response fields in the OpenAPI document."""
    _, client = app_client
    schemas = client.get("/api/v1/openapi.json").json()["components"]["schemas"]
    resp = schemas["IntegrationResponse"]
    assert resp.get("additionalProperties") is not True
    props = resp["properties"]
    for key in (
        "api_version", "external_id", "title_id", "title_version", "model_version_stamp",
        "benchmark_verdict", "finance", "category", "routing_preview", "links", "gate",
    ):
        assert key in props, key
    assert "benchmark_verdict" in resp["required"]
    assert {"irr", "gross_margin_pct", "cost_usd", "variance"} <= set(
        schemas["FinanceOut"]["properties"]
    )
    assert {"raw_category", "applied_cap", "cap_label"} <= set(
        schemas["CategoryOut"]["properties"]
    )
    assert schemas["FigureOut"]["properties"]["value"]  # money typed (string)


def test_no_human_operation_removed(app_client) -> None:
    _, client = app_client
    spec = client.get("/api/v1/openapi.json").json()
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    removed = set(snapshot["human_operations"]) - set(_human_operations(spec))
    assert not removed, f"human API operations removed: {sorted(removed)}"
    assert snapshot["human_operations"], "snapshot must list human operations"


# --------------------------------------------------------------------------- #
# Service credential refused on human routes (R16.5)
# --------------------------------------------------------------------------- #

_NOT_HUMAN = ("/openapi.json", "/docs", "/redoc")


def _human_routes(client: TestClient) -> list[tuple[str, str]]:
    """Every human operation, enumerated from the live OpenAPI document.

    FastAPI nests included routers, so ``app.routes`` is not a flat list;
    the OpenAPI document is the authoritative flat view of the served routes.
    """
    spec = client.get("/api/v1/openapi.json").json()
    out: list[tuple[str, str]] = []
    for path, item in spec["paths"].items():
        if path.startswith(INTEGRATION_PREFIX) or path.endswith(_NOT_HUMAN):
            continue
        for method in sorted(item):
            if method in {"get", "post", "put", "patch", "delete"}:
                out.append((method.upper(), path))
    return out


def test_service_credential_refused_on_every_human_route(app_client) -> None:
    _, client = app_client
    routes = _human_routes(client)
    assert len(routes) > 10
    headers = {"X-Service-Credential": _credential()}
    failures: list[str] = []
    for method, path in routes:
        if (method, path) in EXEMPT_HUMAN_ROUTES:
            continue
        url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
        kwargs: dict[str, Any] = {"headers": headers}
        if method in {"POST", "PUT", "PATCH"}:
            kwargs["json"] = {}
        resp = client.request(method, url, **kwargs)
        if resp.status_code != 403:
            failures.append(f"{method} {path} -> {resp.status_code}")
            continue
        body = resp.json()
        if body.get("error_code") != "SERVICE_CREDENTIAL_NOT_PERMITTED":
            failures.append(f"{method} {path} -> 403 {body.get('error_code')}")
    assert not failures, "\n".join(failures)
    served = set(routes)
    assert set(EXEMPT_HUMAN_ROUTES) <= served, "stale exemption entries"


def test_logout_refuses_service_credential(app_client) -> None:
    _, client = app_client
    resp = client.post("/api/v1/auth/logout", headers={"X-Service-Credential": _credential()})
    assert resp.status_code == 401
    assert resp.json()["error_code"] == "UNAUTHENTICATED"


# --------------------------------------------------------------------------- #
# Integration route authentication and rate limiting (R16.1, R16.5, R16.8)
# --------------------------------------------------------------------------- #


def test_bearer_token_rejected_on_integration_routes(app_client) -> None:
    _, client = app_client
    headers = {"Authorization": "Bearer some-user-session-token", "Idempotency-Key": "k"}
    post = client.post(f"{BASE}/EXT-1/evaluations", json={}, headers=headers)
    get = client.get(f"{BASE}/EXT-1/evaluation", headers=headers)
    assert post.status_code == 401
    assert get.status_code == 401
    assert get.json()["error_code"] == "UNAUTHENTICATED"


def test_missing_credential_is_401(app_client) -> None:
    _, client = app_client
    post = client.post(f"{BASE}/EXT-1/evaluations", json={}, headers={"Idempotency-Key": "k"})
    get = client.get(f"{BASE}/EXT-1/evaluation")
    assert post.status_code == 401
    assert get.status_code == 401


def test_rate_limit_returns_429_with_retry_after(app_client) -> None:
    app, client = app_client
    limiter = RateLimiter(limit_per_minute=1)
    app.dependency_overrides[deps.get_rate_limiter] = lambda: limiter
    headers = {"X-Service-Credential": _credential()}
    # The first call passes auth and the limiter (outcome of the handler is irrelevant).
    assert client.get(f"{BASE}/EXT-1/evaluation", headers=headers).status_code != 429
    limited = client.get(f"{BASE}/EXT-1/evaluation", headers=headers)
    assert limited.status_code == 429
    assert limited.json()["error_code"] == "RATE_LIMITED"
    assert int(limited.headers["Retry-After"]) >= 1


# --------------------------------------------------------------------------- #
# Production safety (R16.9)
# --------------------------------------------------------------------------- #


def _prod(**kw: Any) -> Settings:
    base: dict[str, Any] = dict(
        environment="production",
        debug=False,
        secret_key="s" * 40,
        service_credential_secret="t" * 40,
        encryption_key="k",
        encryption_required=True,
        database_url="postgresql+asyncpg://u:p@db.internal/app",
        trusted_hosts=["example.com"],
        sso_audience="aud",
    )
    base.update(kw)
    return Settings(_env_file=None, **base)


def test_production_flags_unset_service_secret() -> None:
    assert _prod().production_safety_errors() == []
    errors = _prod(service_credential_secret=None).production_safety_errors()
    assert any("SERVICE_CREDENTIAL_SECRET must be set" in e for e in errors)


def test_production_flags_service_secret_equal_to_secret_key() -> None:
    errors = _prod(service_credential_secret="s" * 40).production_safety_errors()
    assert any("must differ from" in e for e in errors)


# --------------------------------------------------------------------------- #
# Migration 0006 is additive (R20.6)
# --------------------------------------------------------------------------- #


def _op_calls(func: ast.FunctionDef) -> list[str]:
    names = []
    for node in ast.walk(func):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "op"
        ):
            names.append(node.func.attr)
    return names


def test_migration_0006_is_additive_only() -> None:
    tree = ast.parse(MIGRATION_PATH.read_text(encoding="utf-8"))
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    upgrade = _op_calls(funcs["upgrade"])
    downgrade = _op_calls(funcs["downgrade"])
    assert upgrade, "upgrade() must contain operations"
    assert set(upgrade) <= {"create_table", "create_index"}, upgrade
    assert downgrade and set(downgrade) <= {"drop_table", "drop_index"}, downgrade
