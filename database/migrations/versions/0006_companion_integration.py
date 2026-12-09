"""Companion integration: idempotency records and external-id title map.

Creates two NEW tables only (R20.5, R20.6); no existing table or column is
altered or dropped and no rows are backfilled.

- ``integration_requests``: one stored Integration_Response per
  ``(service_caller, external_id, request_key)`` for idempotent replay
  (R17.2, R17.5). ``expires_at`` drives retention and cleanup.
- ``integration_title_map``: maps ``(service_caller, external_id)`` to the
  ``titles`` row created for it (R15.4).

Revision ID: 0006_companion_integration
Revises: 0005_content_eval_drivers
Create Date: 2024-01-01 00:00:05.000000
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic. NOTE: alembic_version.version_num is
# VARCHAR(32); keep this id <= 32 characters.
revision: str = "0006_companion_integration"
down_revision: str | None = "0005_content_eval_drivers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "integration_requests",
        sa.Column(
            "request_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("service_caller", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("request_key", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.Text(), nullable=False),
        sa.Column(
            "title_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("titles.title_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "title_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("title_versions.title_version_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("response_json", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "service_caller",
            "external_id",
            "request_key",
            name="uq_integration_requests_caller_external_key",
        ),
    )
    op.create_index(
        "ix_integration_requests_expires_at",
        "integration_requests",
        ["expires_at"],
    )

    op.create_table(
        "integration_title_map",
        sa.Column("service_caller", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column(
            "title_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("titles.title_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint(
            "service_caller", "external_id", name="pk_integration_title_map"
        ),
    )


def downgrade() -> None:
    op.drop_table("integration_title_map")
    op.drop_index("ix_integration_requests_expires_at", table_name="integration_requests")
    op.drop_table("integration_requests")
