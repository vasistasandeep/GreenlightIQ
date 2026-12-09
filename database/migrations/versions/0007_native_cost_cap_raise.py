"""Raise the native cost cap to 999,999,999,999.99.

Replaces the CHECK constraint ``ck_titles_acquisition_cost_range`` only
(Requirement 22). No column type and no data change: ``titles.
acquisition_cost_or_budget`` is already NUMERIC(14,2).

The downgrade stops with a descriptive error, changing nothing, when any title
holds a cost above the previous cap of 999,999,999.99.

Revision ID: 0007_native_cost_cap_raise
Revises: 0006_companion_integration
Create Date: 2024-01-01 00:00:06.000000
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic. NOTE: alembic_version.version_num is
# VARCHAR(32); keep this id <= 32 characters.
revision: str = "0007_native_cost_cap_raise"
down_revision: str | None = "0006_companion_integration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT = "ck_titles_acquisition_cost_range"
_OLD_CAP = "999999999.99"
_NEW_CAP = "999999999999.99"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "titles", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "titles",
        f"acquisition_cost_or_budget BETWEEN 0.01 AND {_NEW_CAP}",
    )


def downgrade() -> None:
    bind = op.get_bind()
    over = bind.execute(
        sa.text(
            "SELECT count(*) FROM titles "
            f"WHERE acquisition_cost_or_budget > {_OLD_CAP}"
        )
    ).scalar_one()
    if over:
        raise RuntimeError(
            f"Cannot downgrade 0007_native_cost_cap_raise: {over} title(s) have "
            f"acquisition_cost_or_budget above {_OLD_CAP}. Nothing was changed; "
            "lower or remove those costs, then retry the downgrade."
        )
    op.drop_constraint(_CONSTRAINT, "titles", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "titles",
        f"acquisition_cost_or_budget BETWEEN 0.01 AND {_OLD_CAP}",
    )
