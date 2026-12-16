"""priority score

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Plain ADD COLUMN, not `batch_alter_table`: SQLite adds the columns in place, so the
    # table is not recreated from its reflection and the constraints and indexes of the
    # previous revision stay as they are. Existing rows get `pending_judgment`.
    op.add_column("captured_item", sa.Column("performance_score", sa.Float(), nullable=True))
    op.add_column("captured_item", sa.Column("priority_score", sa.Float(), nullable=True))
    op.add_column(
        "captured_item",
        sa.Column(
            "priority_status",
            sa.String(),
            sa.CheckConstraint(
                "priority_status IN ('ok', 'no_performance_data', 'pending_judgment')",
                name="ck_captured_item_priority_status",
            ),
            nullable=False,
            server_default="pending_judgment",
        ),
    )
    op.add_column("captured_item", sa.Column("priority_computed_at", sa.DateTime(), nullable=True))
    op.create_index("ix_captured_item_priority_score_id", "captured_item", ["priority_score", "id"])


def downgrade() -> None:
    # SQLite cannot drop a column that an index uses, so the index goes first. The CHECK of
    # `priority_status` is a column constraint and goes with its column.
    op.drop_index("ix_captured_item_priority_score_id", table_name="captured_item")
    op.drop_column("captured_item", "priority_computed_at")
    op.drop_column("captured_item", "priority_status")
    op.drop_column("captured_item", "priority_score")
    op.drop_column("captured_item", "performance_score")
