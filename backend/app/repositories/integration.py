"""Repositories for the companion integration tables (R15.4, R17.2, R17.5).

``IntegrationRequestRepository`` stores and looks up idempotent responses. The
insert relies on the ``(service_caller, external_id, request_key)`` unique
constraint, so a concurrent duplicate raises ``IntegrityError`` at flush. The
advisory lock that serializes submissions is the caller's concern.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.integration import IntegrationRequest, IntegrationTitleMap
from app.repositories.base import BaseRepository


class IntegrationRequestRepository(BaseRepository[IntegrationRequest]):
    """Async access to ``integration_requests``."""

    model = IntegrationRequest
    pk = IntegrationRequest.request_id

    async def get_unexpired(
        self,
        service_caller: str,
        external_id: str,
        request_key: str,
        *,
        now: datetime | None = None,
    ) -> IntegrationRequest | None:
        """Return the record for the key if ``expires_at`` is in the future."""
        current = now if now is not None else func.now()
        stmt = select(IntegrationRequest).where(
            IntegrationRequest.service_caller == service_caller,
            IntegrationRequest.external_id == external_id,
            IntegrationRequest.request_key == request_key,
            IntegrationRequest.expires_at > current,
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def get_latest(
        self,
        service_caller: str,
        external_id: str,
        *,
        title_version_id: uuid.UUID | None = None,
    ) -> IntegrationRequest | None:
        """Return the newest stored response for the External_ID.

        With ``title_version_id`` the newest record for that title version.
        Expiry is not applied: this is a read of the last evaluation, not a
        key lookup.
        """
        stmt = select(IntegrationRequest).where(
            IntegrationRequest.service_caller == service_caller,
            IntegrationRequest.external_id == external_id,
        )
        if title_version_id is not None:
            stmt = stmt.where(IntegrationRequest.title_version_id == title_version_id)
        stmt = stmt.order_by(IntegrationRequest.created_at.desc()).limit(1)
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def insert(
        self,
        *,
        service_caller: str,
        external_id: str,
        request_key: str,
        payload_hash: str,
        response_json: dict[str, Any],
        expires_at: datetime,
        title_id: uuid.UUID | None = None,
        title_version_id: uuid.UUID | None = None,
    ) -> IntegrationRequest:
        """Insert a record; a duplicate key raises ``IntegrityError`` on flush."""
        return await self.create(
            IntegrationRequest(
                service_caller=service_caller,
                external_id=external_id,
                request_key=request_key,
                payload_hash=payload_hash,
                response_json=response_json,
                expires_at=expires_at,
                title_id=title_id,
                title_version_id=title_version_id,
            )
        )

    async def delete_expired(self, *, now: datetime | None = None) -> int:
        """Delete rows with ``expires_at <= now`` and return the count removed."""
        current = now if now is not None else func.now()
        result = await self.session.execute(
            delete(IntegrationRequest)
            .where(IntegrationRequest.expires_at <= current)
            .execution_options(synchronize_session=False)
        )
        await self.session.flush()
        return result.rowcount or 0


class IntegrationTitleMapRepository:
    """Async access to ``integration_title_map``."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(
        self, service_caller: str, external_id: str
    ) -> IntegrationTitleMap | None:
        """Return the mapping for ``(service_caller, external_id)`` if present."""
        return await self.session.get(IntegrationTitleMap, (service_caller, external_id))

    async def get_or_create(
        self, service_caller: str, external_id: str, title_id: uuid.UUID
    ) -> tuple[IntegrationTitleMap, bool]:
        """Return ``(mapping, created)``; an existing mapping is never changed."""
        stmt = (
            pg_insert(IntegrationTitleMap)
            .values(
                service_caller=service_caller,
                external_id=external_id,
                title_id=title_id,
            )
            .on_conflict_do_nothing(index_elements=["service_caller", "external_id"])
            .returning(IntegrationTitleMap.external_id)
        )
        result = await self.session.execute(stmt)
        created = result.first() is not None
        mapping = await self.session.get(
            IntegrationTitleMap,
            (service_caller, external_id),
            populate_existing=True,
        )
        assert mapping is not None
        return mapping, created
