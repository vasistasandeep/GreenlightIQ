"""ORM models for the companion integration tables (R15.4, R17.2, R17.5).

``integration_requests`` stores the response for each idempotent submission,
unique on ``(service_caller, external_id, request_key)``. ``integration_title_map``
maps ``(service_caller, external_id)`` to a title.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import UUID as SAUUID
from sqlalchemy import DateTime, ForeignKey, Index, PrimaryKeyConstraint, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, created_at_column, uuid_pk


class IntegrationRequest(Base):
    """A stored Integration_Response keyed for idempotent replay (R17.2, R17.5)."""

    __tablename__ = "integration_requests"
    __table_args__ = (
        UniqueConstraint(
            "service_caller",
            "external_id",
            "request_key",
            name="uq_integration_requests_caller_external_key",
        ),
        Index("ix_integration_requests_expires_at", "expires_at"),
    )

    request_id: Mapped[uuid.UUID] = uuid_pk()
    service_caller: Mapped[str] = mapped_column(Text, nullable=False)
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    request_key: Mapped[str] = mapped_column(Text, nullable=False)
    payload_hash: Mapped[str] = mapped_column(Text, nullable=False)
    title_id: Mapped[uuid.UUID | None] = mapped_column(
        SAUUID(as_uuid=True),
        ForeignKey("titles.title_id", ondelete="SET NULL"),
        nullable=True,
    )
    title_version_id: Mapped[uuid.UUID | None] = mapped_column(
        SAUUID(as_uuid=True),
        ForeignKey("title_versions.title_version_id", ondelete="SET NULL"),
        nullable=True,
    )
    response_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IntegrationTitleMap(Base):
    """Maps an external identifier to the title created for it (R15.4)."""

    __tablename__ = "integration_title_map"
    __table_args__ = (
        PrimaryKeyConstraint(
            "service_caller", "external_id", name="pk_integration_title_map"
        ),
    )

    service_caller: Mapped[str] = mapped_column(Text, nullable=False)
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    title_id: Mapped[uuid.UUID] = mapped_column(
        SAUUID(as_uuid=True),
        ForeignKey("titles.title_id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = created_at_column()
