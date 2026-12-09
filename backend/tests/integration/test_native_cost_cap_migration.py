"""Migration ``0007_native_cost_cap_raise`` integration tests (task 5.10).

Requirements: 22.3, 22.5, 22.6, 22.9, 22.11. Runs on a throwaway database
created inside the shared testcontainers/CI server; skipped when none is
available (see ``conftest.postgres_url``).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

try:  # pragma: no cover - import guard
    import psycopg
    from psycopg import errors as pg_errors
except Exception:  # pragma: no cover - import guard
    psycopg = None  # type: ignore[assignment]

from app.domain.companion_config import DEFAULT_ROUTING_TIERS
from app.domain.routing import resolve_tier

pytestmark = pytest.mark.integration

_DATABASE_DIR = Path(__file__).resolve().parents[3] / "database"
_CAP = "999999999999.99"
_OLD_CAP = "999999999.99"

_INSERT = (
    "INSERT INTO titles (title_name, asset_type, acquisition_cost_or_budget, "
    "native_currency, target_territories) "
    "VALUES (%s, 'ORIGINAL_FILM', %s, %s, '[\"IN\"]'::jsonb) "
    "RETURNING acquisition_cost_or_budget"
)


def _async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+psycopg://", 1)


def _cfg(sqlalchemy_url: str):
    from alembic.config import Config

    cfg = Config(str(_DATABASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_DATABASE_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlalchemy_url)
    return cfg


def _check_def(c: psycopg.Connection) -> str:
    row = c.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'ck_titles_acquisition_cost_range'"
    ).fetchone()
    assert row is not None
    return row[0]


@pytest.fixture()
def throwaway(postgres_url: str) -> Iterator[tuple[str, object]]:
    """A fresh empty database on the container, migrated to 0006."""
    from alembic import command

    admin = psycopg.connect(postgres_url, autocommit=True)
    dbname = f"cap_{uuid.uuid4().hex[:12]}"
    admin.execute(f'CREATE DATABASE "{dbname}"')
    base, _, _ = postgres_url.rpartition("/")
    url = f"{base}/{dbname}"
    prev = os.environ.get("CINEROI_DATABASE_URL")
    os.environ["CINEROI_DATABASE_URL"] = _async_url(url)
    try:
        cfg = _cfg(_async_url(url))
        command.upgrade(cfg, "0006_companion_integration")
        yield url, cfg
    finally:
        if prev is None:
            os.environ.pop("CINEROI_DATABASE_URL", None)
        else:
            os.environ["CINEROI_DATABASE_URL"] = prev
        admin.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
        admin.close()


def test_upgrade_downgrade_upgrade_round_trip(throwaway) -> None:
    from alembic import command

    url, cfg = throwaway
    with psycopg.connect(url) as c:
        assert _OLD_CAP in _check_def(c)

    command.upgrade(cfg, "head")
    with psycopg.connect(url) as c:
        assert _CAP in _check_def(c)
        assert c.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            "0007_native_cost_cap_raise"
        )

    command.downgrade(cfg, "0006_companion_integration")
    with psycopg.connect(url) as c:
        d = _check_def(c)
        assert _OLD_CAP in d and _CAP not in d

    command.upgrade(cfg, "head")
    with psycopg.connect(url) as c:
        assert _CAP in _check_def(c)


def test_128_cr_inr_deal_persists_and_routes_to_top_tier(throwaway) -> None:
    from alembic import command

    url, cfg = throwaway
    command.upgrade(cfg, "head")
    with psycopg.connect(url) as c:
        (stored,) = c.execute(_INSERT, ("Big INR Deal", "1280000000.00", "INR")).fetchone()
        c.commit()
        assert stored == Decimal("1280000000.00")
        assert resolve_tier(stored, DEFAULT_ROUTING_TIERS).name == "128_CR_AND_ABOVE"
        with pytest.raises((pg_errors.CheckViolation, pg_errors.NumericValueOutOfRange)):
            c.execute(_INSERT, ("Over cap", "1000000000000.00", "INR"))
        c.rollback()
        with pytest.raises(pg_errors.CheckViolation):
            c.execute(_INSERT, ("Zero", "0.00", "INR"))
        c.rollback()


def test_normalized_cost_column_holds_cap_after_usd_conversion(throwaway) -> None:
    """R22.9: cap * 1.3 (GBP/EUR to USD) fits Numeric(16,2)."""
    url, _ = throwaway
    with psycopg.connect(url) as c:
        precision, scale = c.execute(
            "SELECT numeric_precision, numeric_scale FROM information_schema.columns "
            "WHERE table_name = 'financial_projections' "
            "AND column_name = 'normalized_cost_usd'"
        ).fetchone()
    assert (precision, scale) == (16, 2)
    assert Decimal(_CAP) * Decimal("1.3") < Decimal(10) ** (precision - scale)


def test_downgrade_blocked_when_a_cost_exceeds_the_old_bound(throwaway) -> None:
    from alembic import command

    url, cfg = throwaway
    command.upgrade(cfg, "head")
    with psycopg.connect(url) as c:
        c.execute(_INSERT, ("Too big to downgrade", "5000000000.00", "INR"))
        c.commit()

    with pytest.raises(Exception) as exc:
        command.downgrade(cfg, "0006_companion_integration")
    msg = str(exc.value)
    assert "1 title(s)" in msg and _OLD_CAP in msg

    with psycopg.connect(url) as c:
        assert _CAP in _check_def(c)
        assert c.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            "0007_native_cost_cap_raise"
        )
        assert c.execute("SELECT count(*) FROM titles").fetchone()[0] == 1
