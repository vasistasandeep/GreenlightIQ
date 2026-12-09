"""Migration ``0006_companion_integration`` schema and repository tests (task 5.1).

Requirements: 15.4, 17.2, 17.5, 20.5, 20.6
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

try:  # pragma: no cover - import guard
    import psycopg
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )
except Exception:  # pragma: no cover - import guard
    psycopg = None  # type: ignore[assignment]

from app.models.title import Title
from app.repositories.integration import (
    IntegrationRequestRepository,
    IntegrationTitleMapRepository,
)

pytestmark = pytest.mark.integration

_DATABASE_DIR = Path(__file__).resolve().parents[3] / "database"
_NEW_TABLES = {"integration_requests", "integration_title_map"}


def _async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+psycopg://", 1)


def _columns(conn: psycopg.Connection) -> dict[str, list[tuple]]:
    rows = conn.execute(
        """
        SELECT table_name, column_name, data_type, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
        """
    ).fetchall()
    out: dict[str, list[tuple]] = {}
    for table, *rest in rows:
        out.setdefault(table, []).append(tuple(rest))
    return out


def _alembic_cfg(sqlalchemy_url: str):
    from alembic.config import Config

    cfg = Config(str(_DATABASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_DATABASE_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlalchemy_url)
    return cfg


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #
def test_revision_id_fits_alembic_version_column() -> None:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(_alembic_cfg("postgresql+psycopg://x/x"))
    assert script.get_current_head() == "0007_native_cost_cap_raise"
    assert all(len(r.revision) <= 32 for r in script.walk_revisions())
    assert script.get_revision("0006_companion_integration").down_revision == (
        "0005_content_eval_drivers"
    )


def test_tables_constraints_and_index_exist(conn: psycopg.Connection) -> None:
    cols = _columns(conn)
    assert {c[0] for c in cols["integration_requests"]} == {
        "request_id", "service_caller", "external_id", "request_key",
        "payload_hash", "title_id", "title_version_id", "response_json",
        "created_at", "expires_at",
    }
    assert {c[0] for c in cols["integration_title_map"]} == {
        "service_caller", "external_id", "title_id", "created_at",
    }
    uniques = conn.execute(
        """
        SELECT c.conname, array_agg(a.attname ORDER BY k.ord)
        FROM pg_constraint c
        JOIN LATERAL unnest(c.conkey) WITH ORDINALITY k(attnum, ord) ON true
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
        WHERE c.conrelid = %s::regclass AND c.contype = %s
        GROUP BY c.conname
        """,
        ("integration_requests", "u"),
    ).fetchall()
    assert uniques == [
        (
            "uq_integration_requests_caller_external_key",
            ["service_caller", "external_id", "request_key"],
        )
    ]
    pk = conn.execute(
        """
        SELECT array_agg(a.attname ORDER BY k.ord)
        FROM pg_constraint c
        JOIN LATERAL unnest(c.conkey) WITH ORDINALITY k(attnum, ord) ON true
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
        WHERE c.conrelid = 'integration_title_map'::regclass AND c.contype = 'p'
        """
    ).fetchone()[0]
    assert pk == ["service_caller", "external_id"]
    idx = conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE indexname = %s",
        ("ix_integration_requests_expires_at",),
    ).fetchone()
    assert idx is not None and "(expires_at)" in idx[0]


def test_upgrade_downgrade_round_trip_leaves_existing_tables_unchanged(
    postgres_url: str,
) -> None:
    """Isolated DB: 0005 -> 0006 adds only the two tables; downgrade restores."""
    from alembic import command

    admin = psycopg.connect(postgres_url, autocommit=True)
    dbname = f"rt_{uuid.uuid4().hex[:12]}"
    admin.execute(f'CREATE DATABASE "{dbname}"')
    base, _, _ = postgres_url.rpartition("/")
    rt_url = f"{base}/{dbname}"
    prev_env = os.environ.get("CINEROI_DATABASE_URL")
    os.environ["CINEROI_DATABASE_URL"] = _async_url(rt_url)
    try:
        cfg = _alembic_cfg(_async_url(rt_url))
        command.upgrade(cfg, "0005_content_eval_drivers")
        with psycopg.connect(rt_url) as c:
            before = _columns(c)
        assert not _NEW_TABLES & set(before)

        command.upgrade(cfg, "0006_companion_integration")
        with psycopg.connect(rt_url) as c:
            after = _columns(c)
            assert c.execute(
                "SELECT version_num FROM alembic_version"
            ).fetchone()[0] == "0006_companion_integration"
        assert _NEW_TABLES <= set(after)
        assert {t: v for t, v in after.items() if t not in _NEW_TABLES} == before

        command.downgrade(cfg, "0005_content_eval_drivers")
        with psycopg.connect(rt_url) as c:
            assert _columns(c) == before
    finally:
        if prev_env is None:
            os.environ.pop("CINEROI_DATABASE_URL", None)
        else:
            os.environ["CINEROI_DATABASE_URL"] = prev_env
        admin.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
        admin.close()


# --------------------------------------------------------------------------- #
# Repositories
# --------------------------------------------------------------------------- #
@pytest.fixture()
async def session_factory(postgres_url: str) -> AsyncIterator[async_sessionmaker]:
    engine = create_async_engine(_async_url(postgres_url), future=True)
    try:
        yield async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    finally:
        await engine.dispose()


def _uid() -> str:
    return uuid.uuid4().hex


async def _make_title(session: AsyncSession) -> uuid.UUID:
    title = Title(
        title_name="Integration Test Title",
        asset_type="ORIGINAL_FILM",
        acquisition_cost_or_budget=Decimal("1000000.00"),
        native_currency="USD",
        target_territories=["US"],
    )
    session.add(title)
    await session.flush()
    return title.title_id


async def test_lookup_returns_unexpired_only(session_factory) -> None:
    caller, ext = _uid(), _uid()
    now = datetime.now(UTC)
    async with session_factory() as s:
        repo = IntegrationRequestRepository(s)
        await repo.insert(
            service_caller=caller, external_id=ext, request_key="live",
            payload_hash="h1", response_json={"ok": True},
            expires_at=now + timedelta(days=1),
        )
        await repo.insert(
            service_caller=caller, external_id=ext, request_key="old",
            payload_hash="h2", response_json={"ok": False},
            expires_at=now - timedelta(seconds=1),
        )
        found = await repo.get_unexpired(caller, ext, "live")
        assert found is not None
        assert found.payload_hash == "h1"
        assert found.response_json == {"ok": True}
        assert await repo.get_unexpired(caller, ext, "old") is None
        assert await repo.get_unexpired(caller, ext, "missing") is None
        await s.rollback()


async def test_duplicate_insert_raises_integrity_error(session_factory) -> None:
    caller, ext = _uid(), _uid()
    kwargs = dict(
        service_caller=caller, external_id=ext, request_key="k",
        payload_hash="h", response_json={}, 
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    async with session_factory() as s:
        repo = IntegrationRequestRepository(s)
        await repo.insert(**kwargs)
        with pytest.raises(IntegrityError):
            await repo.insert(**kwargs)
        await s.rollback()


async def test_title_map_get_or_create_is_idempotent(session_factory) -> None:
    caller, ext = _uid(), _uid()
    async with session_factory() as s:
        repo = IntegrationTitleMapRepository(s)
        first_title = await _make_title(s)
        second_title = await _make_title(s)
        assert await repo.get(caller, ext) is None
        m1, created1 = await repo.get_or_create(caller, ext, first_title)
        m2, created2 = await repo.get_or_create(caller, ext, second_title)
        assert (created1, created2) == (True, False)
        assert m1.title_id == m2.title_id == first_title
        assert (await repo.get(caller, ext)).title_id == first_title
        await s.rollback()


async def test_cleanup_deletes_only_expired_rows(session_factory) -> None:
    caller, ext = _uid(), _uid()
    now = datetime.now(UTC)
    async with session_factory() as s:
        repo = IntegrationRequestRepository(s)
        await repo.insert(
            service_caller=caller, external_id=ext, request_key="live",
            payload_hash="h", response_json={}, expires_at=now + timedelta(days=1),
        )
        await repo.insert(
            service_caller=caller, external_id=ext, request_key="old",
            payload_hash="h", response_json={}, expires_at=now - timedelta(days=1),
        )
        deleted = await repo.delete_expired()
        assert deleted >= 1
        assert await repo.get_unexpired(caller, ext, "live") is not None
        remaining = await s.execute(
            text(
                "SELECT request_key FROM integration_requests "
                "WHERE service_caller = :c"
            ),
            {"c": caller},
        )
        assert [r[0] for r in remaining] == ["live"]
        await s.rollback()
