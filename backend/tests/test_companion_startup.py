"""Startup validation, fail-closed handler, set_companion_config (R5.5, R6.4, R7.8, R8.7)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.errors import register_exception_handlers
from app.domain.companion_config import CompanionConfigError
from app.main import lifespan, validate_companion_startup_config

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "set_companion_config.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("set_companion_config", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["set_companion_config"] = mod
    spec.loader.exec_module(mod)
    return mod


async def _params(value):
    return value


def _fetcher(value):
    async def fetch():
        return value

    return fetch


async def test_startup_with_defaults_and_no_active_version() -> None:
    await validate_companion_startup_config(_fetcher(None))


async def test_startup_with_valid_active_block() -> None:
    await validate_companion_startup_config(
        _fetcher({"companion": {"irr_horizon_months": 48}, "other": 1})
    )


async def test_startup_refuses_invalid_active_block() -> None:
    with pytest.raises(CompanionConfigError):
        await validate_companion_startup_config(
            _fetcher({"companion": {"irr_horizon_months": 0}})
        )


async def test_startup_unreachable_db_warns_and_continues() -> None:
    async def boom():
        raise ConnectionRefusedError("no db")

    await validate_companion_startup_config(boom)


async def test_startup_slow_db_times_out_and_continues() -> None:
    import asyncio

    async def slow():
        await asyncio.sleep(5)

    await validate_companion_startup_config(slow, timeout=0.05)


def test_invalid_gate_mode_rejected_at_settings_load() -> None:
    with pytest.raises(ValueError, match="GATE_MODE"):
        Settings(gate_mode="NOPE")


async def test_startup_refuses_invalid_gate_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import gate

    monkeypatch.setattr(gate, "get_settings", lambda: Settings.model_construct(gate_mode="NOPE"))
    with pytest.raises(ValueError, match="Gate_Mode"):
        await validate_companion_startup_config(_fetcher(None))


def test_lifespan_refuses_start_on_invalid_block(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.main as main

    monkeypatch.setattr(
        main, "_fetch_active_guardrail_params", _fetcher({"companion": {"bogus": 1}})
    )
    with pytest.raises(CompanionConfigError):
        with TestClient(FastAPI(lifespan=lifespan)):
            pass


def test_handler_maps_config_error_to_500_envelope() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/boom")
    async def boom() -> None:
        raise CompanionConfigError("irr_horizon_months must be between 1 and 600, got 0")

    resp = TestClient(app).get("/boom")
    assert resp.status_code == 500
    body = resp.json()
    assert body["error_code"] == "COMPANION_CONFIG_INVALID"
    assert "irr_horizon_months" in body["details"]["reason"]
    assert body["message"]


# --- script validation path (no database) ---------------------------------- #


def _write(tmp_path: Path, data) -> Path:
    p = tmp_path / "block.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_script_dry_run_valid_prints_diff(tmp_path, monkeypatch, capsys) -> None:
    script = _load_script()
    monkeypatch.setattr(script, "_read_active_params", lambda: _params(None))
    monkeypatch.setattr(
        script, "_create_version", lambda b: pytest.fail("dry-run must not write")
    )
    rc = script.main([str(_write(tmp_path, {"irr_horizon_months": 48})), "--dry-run"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "irr_horizon_months" in out and "48" in out
    assert "nothing written" in out


def test_script_dry_run_invalid_rejected(tmp_path, capsys) -> None:
    script = _load_script()
    rc = script.main([str(_write(tmp_path, {"irr_horizon_months": 0})), "--dry-run"])
    assert rc == 1
    assert "INVALID" in capsys.readouterr().err


def test_script_unknown_key_and_bad_json_rejected(tmp_path, capsys) -> None:
    script = _load_script()
    assert script.main([str(_write(tmp_path, {"typo": 1})), "--dry-run"]) == 1
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    assert script.main([str(bad), "--dry-run"]) == 1
    assert script.main([str(tmp_path / "missing.json"), "--dry-run"]) == 1


def test_script_write_forks_via_create_version(tmp_path, monkeypatch, capsys) -> None:
    script = _load_script()
    seen = {}

    async def fake_create(block):
        seen["block"] = block
        return "new-id", "old-id"

    monkeypatch.setattr(script, "_read_active_params", lambda: _params({"churn_model": {}}))
    monkeypatch.setattr(script, "_create_version", fake_create)
    rc = script.main([str(_write(tmp_path, {"ageing_bucket_days": [5, 20]}))])
    assert rc == 0
    assert seen["block"] == {"ageing_bucket_days": [5, 20]}
    assert "new-id" in capsys.readouterr().out
