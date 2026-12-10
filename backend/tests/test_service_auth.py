"""Service credential verifier, mint script and route separation (task 5.2, R16)."""

from __future__ import annotations

import importlib.util
import logging
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import deps
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.rate_limit import RateLimiter
from app.core.security import (
    SERVICE_CLAIM,
    SERVICE_NAME_CLAIM,
    AuthError,
    UserContext,
    UserRole,
)
from app.core.service_auth import (
    ServiceCaller,
    SignedServiceCredentialVerifier,
    build_service_verifier,
)

SECRET = "service-secret-for-tests-0123456789"
NOW = datetime(2025, 1, 1, tzinfo=timezone.utc)


def _token(
    name: str = "workflow-system",
    *,
    exp: timedelta | None = timedelta(days=30),
    iat: datetime = NOW,
    secret: str = SECRET,
    svc: bool = True,
) -> str:
    claims: dict = {"iat": int(iat.timestamp())}
    if svc:
        claims[SERVICE_CLAIM] = True
    if name:
        claims[SERVICE_NAME_CLAIM] = name
    if exp is not None:
        claims["exp"] = int((iat + exp).timestamp())
    return jwt.encode(claims, secret, algorithm="HS256")


def _verifier(**kw) -> SignedServiceCredentialVerifier:
    kw.setdefault("allowed_callers", ["workflow-system"])
    kw.setdefault("clock", lambda: NOW + timedelta(days=1))
    return SignedServiceCredentialVerifier(secret=SECRET, **kw)


def test_valid_credential_returns_caller() -> None:
    caller = _verifier().verify(_token())
    assert caller.name == "workflow-system"
    assert caller.expires_at == NOW + timedelta(days=30)


@pytest.mark.parametrize(
    "token",
    [
        None,
        "",
        "garbage",
        _token(secret="another-secret-another-secret-0000"),
        _token(exp=None),
        _token(svc=False),
        _token(name=""),
        _token(exp=timedelta(days=91)),
    ],
)
def test_rejects_invalid_credentials(token) -> None:
    with pytest.raises(AuthError) as err:
        _verifier().verify(token)
    assert not err.value.revoked_or_expired


def test_rejects_credential_without_iat() -> None:
    token = jwt.encode(
        {
            SERVICE_CLAIM: True,
            SERVICE_NAME_CLAIM: "workflow-system",
            "exp": int((NOW + timedelta(days=5)).timestamp()),
        },
        SECRET,
        algorithm="HS256",
    )
    with pytest.raises(AuthError):
        _verifier().verify(token)


def test_expiry_uses_injected_clock() -> None:
    token = _token(exp=timedelta(days=2))
    _verifier(clock=lambda: NOW + timedelta(days=2) - timedelta(seconds=1)).verify(token)
    with pytest.raises(AuthError) as err:
        _verifier(clock=lambda: NOW + timedelta(days=2)).verify(token)
    assert err.value.revoked_or_expired


def test_lifetime_boundary_is_inclusive() -> None:
    _verifier(max_lifetime=timedelta(days=30)).verify(_token(exp=timedelta(days=30)))
    with pytest.raises(AuthError):
        _verifier(max_lifetime=timedelta(days=30)).verify(
            _token(exp=timedelta(days=30, seconds=1))
        )


def test_allow_list_and_revocation() -> None:
    with pytest.raises(AuthError) as err:
        _verifier(allowed_callers=[]).verify(_token())
    assert not err.value.revoked_or_expired
    with pytest.raises(AuthError) as err:
        _verifier(allowed_callers=["other"]).verify(_token())
    assert not err.value.revoked_or_expired
    with pytest.raises(AuthError) as err:
        _verifier(revoked_callers=["workflow-system"]).verify(_token())
    assert err.value.revoked_or_expired


def test_failed_verification_does_not_log_token_or_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    token = _token(exp=None)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(AuthError):
            _verifier().verify(token)
        with pytest.raises(AuthError):
            _verifier(allowed_callers=[]).verify(_token())
    assert caplog.records
    text = caplog.text + repr(_verifier())
    assert token not in text and _token() not in text
    assert SECRET not in text
    assert token.split(".")[1] not in text


# --- production safety (R16.9) -------------------------------------------- #


def _prod(**kw) -> Settings:
    base = dict(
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


def test_production_requires_distinct_service_secret() -> None:
    assert _prod().production_safety_errors() == []
    assert any(
        "SERVICE_CREDENTIAL_SECRET" in e
        for e in _prod(service_credential_secret=None).production_safety_errors()
    )
    assert any(
        "SERVICE_CREDENTIAL_SECRET" in e
        for e in _prod(service_credential_secret="s" * 40).production_safety_errors()
    )


# --- mint script ---------------------------------------------------------- #


def _load_mint():
    path = Path(__file__).resolve().parent.parent / "scripts" / "mint_service_credential.py"
    spec = importlib.util.spec_from_file_location("mint_service_credential", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def mint_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CINEROI_SERVICE_CREDENTIAL_SECRET", SECRET)
    monkeypatch.setenv("CINEROI_INTEGRATION_ALLOWED_CALLERS", '["workflow-system"]')
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_mint_output_is_accepted_by_verifier(mint_env, capsys) -> None:
    assert _load_mint().main(["--caller", "workflow-system", "--days", "7"]) == 0
    out = capsys.readouterr().out.strip()
    caller = build_service_verifier().verify(out)
    assert caller.name == "workflow-system"
    assert caller.expires_at - caller.issued_at == timedelta(days=7)


def test_mint_rejects_excess_lifetime_and_missing_secret(
    mint_env, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    mint = _load_mint()
    assert mint.main(["--caller", "workflow-system", "--days", "91"]) == 1
    monkeypatch.delenv("CINEROI_SERVICE_CREDENTIAL_SECRET")
    get_settings.cache_clear()
    assert mint.main(["--caller", "workflow-system"]) == 1
    assert capsys.readouterr().out == ""


# --- route separation + dependency ---------------------------------------- #


class _FakeAuthService:
    async def validate(self, credential: str) -> UserContext:
        return UserContext(
            user_id=uuid.uuid4(),
            display_name="Human",
            role=UserRole.DATA_ANALYST,
            authorized_territories=(),
        )


def _mini_app(limit: int = 2) -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/human")
    async def human(user: deps.CurrentUser) -> dict:
        return {"name": user.display_name}

    @app.get("/svc")
    async def svc(caller: deps.ServiceCallerDep) -> dict:
        return {"caller": caller.name}

    verifier = _verifier(clock=lambda: datetime.now(timezone.utc))
    limiter = RateLimiter(limit_per_minute=limit)
    app.dependency_overrides[deps.get_auth_service] = lambda: _FakeAuthService()
    app.dependency_overrides[deps.get_service_verifier] = lambda: verifier
    app.dependency_overrides[deps.get_rate_limiter] = lambda: limiter
    return app


def _fresh_credential() -> str:
    return _token(iat=datetime.now(timezone.utc) - timedelta(minutes=1))


def test_human_route_rejects_service_credential_but_works_without() -> None:
    client = TestClient(_mini_app())
    ok = client.get("/human", headers={"Authorization": "Bearer abc"})
    assert ok.status_code == 200
    denied = client.get(
        "/human",
        headers={"Authorization": "Bearer abc", "X-Service-Credential": _fresh_credential()},
    )
    assert denied.status_code == 403
    body = denied.json()
    assert body["error_code"] == "SERVICE_CREDENTIAL_NOT_PERMITTED"
    assert set(body) == {"error_code", "message", "details"}
    only_service = client.get("/human", headers={"X-Service-Credential": _fresh_credential()})
    assert only_service.status_code == 403


def test_real_app_human_route_rejects_service_credential() -> None:
    from app.main import create_app

    client = TestClient(create_app())
    url = f"/api/v1/titles/{uuid.uuid4()}/deal-stage"
    resp = client.get(url, headers={"X-Service-Credential": "x"})
    assert resp.status_code == 403
    assert resp.json()["error_code"] == "SERVICE_CREDENTIAL_NOT_PERMITTED"


def test_service_route_accepts_only_service_credential() -> None:
    client = TestClient(_mini_app())
    assert client.get("/svc").status_code == 401
    assert client.get("/svc", headers={"Authorization": "Bearer abc"}).status_code == 401
    mixed = client.get(
        "/svc",
        headers={"Authorization": "Bearer abc", "X-Service-Credential": _fresh_credential()},
    )
    assert mixed.status_code == 401
    ok = client.get("/svc", headers={"X-Service-Credential": _fresh_credential()})
    assert ok.status_code == 200 and ok.json() == {"caller": "workflow-system"}


def test_service_route_error_mapping_and_rate_limit() -> None:
    client = TestClient(_mini_app(limit=2))
    bad = client.get("/svc", headers={"X-Service-Credential": "nope"})
    assert bad.status_code == 401 and bad.json()["error_code"] == "UNAUTHENTICATED"
    expired = client.get(
        "/svc",
        headers={"X-Service-Credential": _token(iat=NOW, exp=timedelta(days=1))},
    )
    assert expired.status_code == 401
    assert expired.json()["error_code"] == "CREDENTIAL_EXPIRED"

    headers = {"X-Service-Credential": _fresh_credential()}
    # Failed attempts above did not consume budget.
    assert client.get("/svc", headers=headers).status_code == 200
    assert client.get("/svc", headers=headers).status_code == 200
    limited = client.get("/svc", headers=headers)
    assert limited.status_code == 429
    assert limited.json()["error_code"] == "RATE_LIMITED"
    assert 1 <= int(limited.headers["Retry-After"]) <= 60


def test_service_caller_is_dataclass_value() -> None:
    c = ServiceCaller(name="a", issued_at=NOW, expires_at=NOW)
    assert c == ServiceCaller(name="a", issued_at=NOW, expires_at=NOW)
    assert Depends  # keep import used
