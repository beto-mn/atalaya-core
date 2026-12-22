"""item judgment

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # `item_id` has no foreign key: a judgment must outlive its item, which retention may
    # erase. Rows are only added, so a new prompt version keeps the earlier judgments.
    op.create_table(
        "item_judgment",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("relevance", sa.Float(), nullable=False),
        sa.Column("pillar", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("prompt_version", sa.String(), nullable=False),
        sa.Column("judged_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("relevance >= 0 AND relevance <= 1", name="ck_item_judgment_relevance"),
    )
    # Finds the latest judgment of an item, and the ones it already has.
    op.create_index(
        "ix_item_judgment_item_id_judged_at_id", "item_judgment", ["item_id", "judged_at", "id"]
    )


def downgrade() -> None:
    op.drop_index("ix_item_judgment_item_id_judged_at_id", table_name="item_judgment")
    op.drop_table("item_judgment")
