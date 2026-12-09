"""Example and integration tests for the Assurance report routes (task 7.3).

Drives ``/api/v1/reports/{funnel,accuracy,turnaround}`` through the TestClient
against a real PostgreSQL 16 + pgvector database (the repository uses
``DISTINCT ON``, which only Postgres supports). The database is a throwaway
database created inside the shared testcontainers server (or the externally
provided test server), migrated with Alembic and loaded with the 15 demo titles
from ``database/seed``. Skips cleanly when no database is available.

Validates: Requirements 12.6, 13.5, 13.6, 14.6, 20.2
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api import deps
from app.core import db as core_db
from app.core.security import UserContext, UserRole
from app.domain.deal_stage import DealStage
from app.domain.mape import compute_mape
from app.engines.backtesting import Backtesting_Module
from app.main import create_app
from app.repositories.reports import ReportsRepository

# Reuse the shared Postgres provisioning fixture (testcontainers / env URL).
from tests.integration.conftest import (  # noqa: F401
    _run_migrations,
    postgres_url,
)

try:  # pragma: no cover - import guard
    import psycopg
except Exception:  # pragma: no cover
    psycopg = None  # type: ignore[assignment]

pytestmark = pytest.mark.integration

_SEED_DIR = Path(__file__).resolve().parents[3] / "database" / "seed"
_BASE = "/api/v1/reports"

ANALYST = UserContext(
    user_id=uuid.uuid4(),
    display_name="Ana Analyst",
    role=UserRole.DATA_ANALYST,
    authorized_territories=(),
)

_STAGES = tuple(s.value for s in DealStage)


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def seeded_url(postgres_url: str) -> Iterator[str]:  # noqa: F811
    """A throwaway migrated database holding the 15 demo titles (SQLAlchemy URL)."""
    admin = psycopg.connect(postgres_url, autocommit=True)
    dbname = f"reports_{uuid.uuid4().hex[:12]}"
    admin.execute(f'CREATE DATABASE "{dbname}"')
    base, _, _ = postgres_url.rpartition("/")
    url = f"{base}/{dbname}"
    previous = os.environ.get("CINEROI_DATABASE_URL")
    try:
        _run_migrations(url.replace("postgresql://", "postgresql+psycopg://", 1))
        with psycopg.connect(url, autocommit=True) as conn:
            for name in ("01_schema.sql", "02_seed_data.sql"):
                conn.execute((_SEED_DIR / name).read_text(encoding="utf-8"))
        yield url.replace("postgresql://", "postgresql+psycopg://", 1)
    finally:
        if previous is None:
            os.environ.pop("CINEROI_DATABASE_URL", None)
        else:
            os.environ["CINEROI_DATABASE_URL"] = previous
        admin.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
        admin.close()


@pytest.fixture()
async def engine(seeded_url: str):
    eng = create_async_engine(seeded_url, future=True, poolclass=NullPool)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest.fixture()
def statements(engine) -> list[str]:
    """Every SQL statement the app engine executes (for the read-only checks)."""
    seen: list[str] = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        seen.append(statement)

    return seen


@pytest.fixture()
def factory(engine):
    return async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


@pytest.fixture()
def client(factory, statements) -> TestClient:
    app = create_app()

    async def _db() -> AsyncIterator:
        async with factory() as session:
            yield session

    app.dependency_overrides[deps.get_db_session] = _db
    app.dependency_overrides[core_db.get_db_session] = _db
    app.dependency_overrides[deps.get_current_user] = lambda: ANALYST
    return TestClient(app, raise_server_exceptions=True)


@pytest.fixture()
def service_client(factory) -> TestClient:
    """A client with real auth resolution (no user override)."""
    app = create_app()

    async def _db() -> AsyncIterator:
        async with factory() as session:
            yield session

    app.dependency_overrides[deps.get_db_session] = _db
    app.dependency_overrides[core_db.get_db_session] = _db
    return TestClient(app, raise_server_exceptions=False)


async def _table_counts(factory) -> dict[str, int]:
    from sqlalchemy import text

    tables = (
        "titles",
        "financial_projections",
        "historical_ground_truth",
        "model_versions",
        "audit_log",
        "jobs",
        "users",
    )
    async with factory() as session:
        return {
            t: (await session.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one()  # noqa: S608
            for t in tables
        }


# --------------------------------------------------------------------------- #
# Funnel (R12)
# --------------------------------------------------------------------------- #
async def test_funnel_sums_to_15_and_matches_dashboard_split(client: TestClient) -> None:
    funnel = client.get(f"{_BASE}/funnel")
    assert funnel.status_code == 200
    body = funnel.json()
    assert body["total"] == 15
    per_verdict = {v: sum(stages.values()) for v, stages in body["counts"].items()}
    assert sum(per_verdict.values()) == 15
    assert per_verdict == {"GREENLIGHT": 7, "NEGOTIATE_HARD": 3, "PASS": 5}
    for stages in body["counts"].values():
        assert set(stages) <= set(_STAGES)
    assert body["stamp"]["model_version_stamp"] is not None
    assert body["stamp"]["config_applied"]["values"]

    dash = client.get("/api/v1/dashboard/summary").json()["titles"]
    split: dict[str, int] = {}
    for row in dash:
        split[row["recommendation_status"]] = split.get(row["recommendation_status"], 0) + 1
    assert split == per_verdict

    # Each title's stage in the funnel agrees with the dashboard grid.
    by_stage: dict[tuple[str, str], int] = {}
    for row in dash:
        key = (row["recommendation_status"], row["deal_stage"])
        by_stage[key] = by_stage.get(key, 0) + 1
    flat = {
        (v, s): n for v, stages in body["counts"].items() for s, n in stages.items() if n
    }
    assert flat == by_stage


async def test_funnel_period_filter_excludes_everything_outside_window(
    client: TestClient,
) -> None:
    resp = client.get(f"{_BASE}/funnel", params={"start": "2001-01-01T00:00:00Z",
                                                  "end": "2001-12-31T00:00:00Z"})
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


@pytest.mark.parametrize(
    ("route", "params"),
    [
        ("funnel", {"start": "2030-01-02T00:00:00Z", "end": "2030-01-01T00:00:00Z"}),
        ("funnel", {"start": "2030-01-01T00:00:00", "end": "2030-01-02T00:00:00Z"}),
        ("accuracy", {"granularity": "weekly"}),
        ("turnaround", {"buckets": "abc"}),
        ("turnaround", {"buckets": "30,7"}),
        ("turnaround", {"buckets": "-1,5"}),
    ],
)
async def test_validation_errors_are_422(client: TestClient, route: str, params: dict) -> None:
    resp = client.get(f"{_BASE}/{route}", params=params)
    assert resp.status_code in (400, 422), resp.text


# --------------------------------------------------------------------------- #
# Accuracy (R13)
# --------------------------------------------------------------------------- #
async def test_accuracy_mape_equals_existing_accuracy_function(
    client: TestClient, factory
) -> None:
    resp = client.get(f"{_BASE}/accuracy", params={"granularity": "quarterly"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["granularity"] == "quarterly"
    populated = [p for p in body["periods"] if p["count"] > 0]
    assert populated, "seeded historical titles should yield at least one period"

    # Recompute with the existing backtest path, grouped by the ground-truth period.
    from sqlalchemy import select

    from app.models.historical_ground_truth import HistoricalGroundTruth

    async with factory() as session:
        rows = (
            await session.execute(
                select(
                    HistoricalGroundTruth.title_id,
                    HistoricalGroundTruth.metric_name,
                    HistoricalGroundTruth.recorded_at,
                )
            )
        ).all()
        latest: dict[tuple[uuid.UUID, str], object] = {}
        for tid, metric, at in rows:
            if (tid, metric) not in latest or at > latest[(tid, metric)]:
                latest[(tid, metric)] = at
        module = Backtesting_Module(session)
        expected: dict[str, list[tuple[Decimal, Decimal]]] = {}
        for tid in dict.fromkeys(t for t, _ in latest):
            card = await module.audit(tid)
            for m in card["metrics"]:
                at = latest[(tid, m["metric"])]
                period = f"{at.year}-Q{(at.month - 1) // 3 + 1}"
                expected.setdefault(period, []).append((m["actual"], m["predicted"]))

    got = {p["period"]: p for p in populated}
    assert set(got) == set(expected)
    for period, pairs in expected.items():
        want = compute_mape(pairs)
        assert got[period]["count"] == len(pairs)
        if want is None:
            assert got[period]["mape"] is None
        else:
            assert Decimal(got[period]["mape"]) == Decimal(want)


async def test_accuracy_monthly_granularity(client: TestClient) -> None:
    resp = client.get(f"{_BASE}/accuracy", params={"granularity": "monthly"})
    assert resp.status_code == 200
    assert resp.json()["granularity"] == "monthly"


# --------------------------------------------------------------------------- #
# Turnaround (R14)
# --------------------------------------------------------------------------- #
async def test_turnaround_reports_coverage_note_and_buckets(client: TestClient) -> None:
    resp = client.get(f"{_BASE}/turnaround", params={"buckets": "7,30"})
    assert resp.status_code == 200
    body = resp.json()
    assert "deal_stage_transition" in body["coverage_note"]
    assert [b["label"] for b in body["ageing"]] == ["0-7 days", "8-30 days", "over 30 days"]


# --------------------------------------------------------------------------- #
# Read-only / unchanged outputs (R13.5, R14.6)
# --------------------------------------------------------------------------- #
async def test_reports_perform_no_writes_and_leave_other_outputs_unchanged(
    client: TestClient, factory, statements: list[str]
) -> None:
    dashboard_before = client.get("/api/v1/dashboard/summary").json()
    async with factory() as session:
        titles = [r.title_id for r in await ReportsRepository(session).latest_projections()]
        module = Backtesting_Module(session)
        truth_ids = [
            t for t in titles if await _has_truth(session, t)
        ]
        audits_before = [_card(await module.audit(t)) for t in truth_ids]
    counts_before = await _table_counts(factory)
    statements.clear()

    for path in (
        f"{_BASE}/funnel",
        f"{_BASE}/accuracy?granularity=monthly",
        f"{_BASE}/accuracy",
        f"{_BASE}/turnaround",
        f"{_BASE}/turnaround?buckets=7,30",
    ):
        assert client.get(path).status_code == 200

    assert statements, "the report handlers should have queried the database"
    for sql in statements:
        head = sql.lstrip().split(None, 1)[0].upper()
        assert head in {"SELECT", "WITH", "SHOW"}, f"non-read statement: {sql[:80]}"

    assert await _table_counts(factory) == counts_before
    assert client.get("/api/v1/dashboard/summary").json() == dashboard_before
    async with factory() as session:
        module = Backtesting_Module(session)
        assert [_card(await module.audit(t)) for t in truth_ids] == audits_before


async def _has_truth(session, title_id) -> bool:
    from sqlalchemy import select

    from app.models.historical_ground_truth import HistoricalGroundTruth

    row = await session.execute(
        select(HistoricalGroundTruth.ground_truth_id)
        .where(HistoricalGroundTruth.title_id == title_id)
        .limit(1)
    )
    return row.first() is not None


def _card(card) -> tuple:
    return (
        card["mape"],
        tuple((m["metric"], m["predicted"], m["actual"], m["excluded"]) for m in card["metrics"]),
    )


# --------------------------------------------------------------------------- #
# Access control (R20.2)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("route", ["funnel", "accuracy", "turnaround"])
async def test_service_credential_is_forbidden(service_client: TestClient, route: str) -> None:
    resp = service_client.get(
        f"{_BASE}/{route}", headers={"X-Service-Credential": "svc-anything"}
    )
    assert resp.status_code == 403


@pytest.mark.parametrize("route", ["funnel", "accuracy", "turnaround"])
async def test_missing_credential_is_unauthenticated(
    service_client: TestClient, route: str
) -> None:
    assert service_client.get(f"{_BASE}/{route}").status_code == 401
