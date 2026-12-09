"""Integration_API engine against real PostgreSQL (task 5.8).

Covers External_ID mapping (15.4), version append (17.4), concurrent identical
submissions (17.6), retention expiry (17.5) and service-identity audit (16.6, 18.3).
Skips when no test database is available (see ``conftest.py``).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.service_auth import ServiceCaller
from app.engines import integration as eng
from app.models.audit_log import AuditLog
from app.models.exchange_rate import ExchangeRate
from app.models.integration import IntegrationRequest, IntegrationTitleMap
from app.models.model_version import ModelVersion
from app.models.title_version import TitleVersion
from app.schemas.integration import IntegrationEvaluationRequest

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module", autouse=True)
def _encryption_key() -> Iterator[None]:
    from cryptography.fernet import Fernet

    from app.core import encryption
    from app.core.config import get_settings

    previous = os.environ.get("CINEROI_ENCRYPTION_KEY")
    os.environ["CINEROI_ENCRYPTION_KEY"] = Fernet.generate_key().decode("utf-8")
    get_settings.cache_clear()
    encryption._build_encryptor.cache_clear()
    yield
    if previous is None:
        os.environ.pop("CINEROI_ENCRYPTION_KEY", None)
    else:
        os.environ["CINEROI_ENCRYPTION_KEY"] = previous
    get_settings.cache_clear()
    encryption._build_encryptor.cache_clear()


@pytest.fixture()
async def factory(postgres_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    url = postgres_url.replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_async_engine(url, future=True)
    maker = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    async with maker() as session:
        await session.execute(update(ModelVersion).values(is_active=False))
        session.add(
            ModelVersion(
                talent_pedigree_weight=Decimal("0.50"),
                narrative_trope_weight=Decimal("0.50"),
                guardrail_params={"cpvh_floor": "0.18"},
                is_active=True,
            )
        )
        for currency, rate in (("INR", "0.012"), ("EUR", "1.08"), ("GBP", "1.27")):
            exists = await session.execute(
                select(ExchangeRate).where(
                    ExchangeRate.from_currency == currency,
                    ExchangeRate.to_currency == "USD",
                    ExchangeRate.rate_date == date.today(),
                )
            )
            if exists.scalars().first() is None:
                session.add(
                    ExchangeRate(
                        from_currency=currency,
                        to_currency="USD",
                        rate=Decimal(rate),
                        rate_date=date.today(),
                    )
                )
        await session.commit()
    try:
        yield maker
    finally:
        await engine.dispose()


def _caller() -> ServiceCaller:
    now = datetime.now(UTC)
    return ServiceCaller(
        name=f"svc-{uuid.uuid4().hex[:10]}", issued_at=now, expires_at=now + timedelta(hours=1)
    )


def _payload(external_id: str, **over: Any) -> IntegrationEvaluationRequest:
    data: dict[str, Any] = {
        "external_id": external_id,
        "title_name": "Moonrise",
        "asset_type": "ORIGINAL_FILM",
        "cost": "5000000",
        "currency": "USD",
    }
    data.update(over)
    return IntegrationEvaluationRequest(**data)


async def _submit(
    maker: async_sessionmaker[AsyncSession],
    caller: ServiceCaller,
    key: str,
    payload: IntegrationEvaluationRequest,
    *,
    now: datetime | None = None,
):
    async with maker() as session:
        return await eng.submit_evaluation(
            session, caller, payload.external_id, key, payload, now=now
        )


async def _versions(maker: async_sessionmaker[AsyncSession], title_id: uuid.UUID):
    async with maker() as session:
        result = await session.execute(
            select(TitleVersion)
            .where(TitleVersion.title_id == title_id)
            .order_by(TitleVersion.version_number)
        )
        return list(result.scalars())


async def test_external_id_maps_to_one_title_across_submissions(factory) -> None:
    caller, ext = _caller(), "EXT-MAP"
    first = await _submit(factory, caller, "k1", _payload(ext))
    second = await _submit(factory, caller, "k2", _payload(ext, programming_total_score="60"))

    assert second.title_id == first.title_id
    async with factory() as session:
        maps = (
            (
                await session.execute(
                    select(IntegrationTitleMap).where(
                        IntegrationTitleMap.service_caller == caller.name
                    )
                )
            )
            .scalars()
            .all()
        )
    assert [(m.external_id, m.title_id) for m in maps] == [(ext, first.title_id)]


async def test_new_request_key_appends_a_version(factory) -> None:
    caller, ext = _caller(), "EXT-VER"
    first = await _submit(factory, caller, "k1", _payload(ext))
    second = await _submit(factory, caller, "k2", _payload(ext, programming_total_score="60"))

    assert (first.title_version, second.title_version) == (1, 2)
    versions = await _versions(factory, first.title_id)
    assert [v.version_number for v in versions] == [1, 2]
    assert [v.is_active for v in versions] == [False, True]


async def test_concurrent_identical_submissions_create_one_version(factory) -> None:
    caller, ext = _caller(), "EXT-RACE"
    payload = _payload(ext)

    results = await asyncio.gather(
        _submit(factory, caller, "same-key", payload),
        _submit(factory, caller, "same-key", payload),
    )

    assert results[0] == results[1]
    versions = await _versions(factory, results[0].title_id)
    assert len(versions) == 1
    async with factory() as session:
        records = (
            (
                await session.execute(
                    select(IntegrationRequest).where(
                        IntegrationRequest.service_caller == caller.name
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(records) == 1


async def test_retention_expiry_reopens_the_key(factory) -> None:
    caller, ext = _caller(), "EXT-EXP"
    start = datetime.now(UTC)
    first = await _submit(factory, caller, "k1", _payload(ext), now=start)
    later = start + timedelta(days=eng.get_settings().idempotency_retention_days + 1)

    reopened = await _submit(factory, caller, "k1", _payload(ext), now=later)

    assert reopened.title_id == first.title_id
    assert reopened.title_version == 2
    async with factory() as session:
        records = (
            (
                await session.execute(
                    select(IntegrationRequest).where(
                        IntegrationRequest.service_caller == caller.name
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(records) == 1
    assert records[0].expires_at > later


async def test_audit_carries_service_identity_and_stays_append_only(factory) -> None:
    caller, ext = _caller(), "EXT-AUD"
    resp = await _submit(factory, caller, "k1", _payload(ext, programming_total_score="60"))

    async with factory() as session:
        entries = (
            (await session.execute(select(AuditLog).where(AuditLog.subject_id == resp.title_id)))
            .scalars()
            .all()
        )
        assert {"integration_evaluation", "companion_inputs"} <= {e.action for e in entries}
        for entry in entries:
            assert entry.actor_id is None
            assert entry.after_value["actor"] == {
                "kind": "SERVICE",
                "service_caller": caller.name,
            }
        with pytest.raises(DBAPIError):
            await session.execute(
                text("UPDATE audit_log SET action = 'TAMPERED' WHERE audit_id = :id"),
                {"id": entries[0].audit_id},
            )
        await session.rollback()
