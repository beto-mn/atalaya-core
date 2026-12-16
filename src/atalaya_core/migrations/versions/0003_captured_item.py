"""captured item

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "captured_item",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("platform", sa.String(), nullable=False),
        sa.Column("market", sa.String(), nullable=True),
        sa.Column("account", sa.String(), nullable=True),
        sa.Column("url", sa.String(), nullable=False),
        sa.Column("url_normalized", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("excerpt", sa.String(), nullable=True),
        sa.Column("format", sa.String(), nullable=True),
        sa.Column("approx_traffic", sa.String(), nullable=True),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("language", sa.String(), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("captured_at", sa.DateTime(), nullable=False),
        sa.Column("views", sa.Integer(), nullable=True),
        sa.Column("likes", sa.Integer(), nullable=True),
        sa.Column("comments", sa.Integer(), nullable=True),
        sa.Column("metrics_read_at", sa.DateTime(), nullable=True),
        sa.Column("outlier_ratio", sa.Float(), nullable=True),
        sa.Column("origin", sa.String(), nullable=False),
        # No length limit here: the API validates the size of the note.
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("state", sa.String(), nullable=False, server_default="unreviewed"),
        sa.Column("state_changed_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("url_normalized", name="uq_captured_item_url_normalized"),
        sa.CheckConstraint(
            "platform IN ('youtube', 'web', 'google_trends', 'instagram', 'tiktok', "
            "'linkedin', 'x', 'creative_center')",
            name="ck_captured_item_platform",
        ),
        sa.CheckConstraint(
            "market IS NULL OR market IN ('us', 'cn', 'mx')", name="ck_captured_item_market"
        ),
        sa.CheckConstraint(
            "format IS NULL OR format IN ('long_video', 'short', 'article', 'podcast', "
            "'post', 'carousel', 'trend')",
            name="ck_captured_item_format",
        ),
        sa.CheckConstraint("origin IN ('auto', 'manual')", name="ck_captured_item_origin"),
        sa.CheckConstraint(
            "state IN ('unreviewed', 'idea', 'discarded')", name="ck_captured_item_state"
        ),
    )
    op.create_index("ix_captured_item_state", "captured_item", ["state"])
    op.create_index("ix_captured_item_outlier_ratio_id", "captured_item", ["outlier_ratio", "id"])
    # The API lists by publication date, or by capture date when the source gives none.
    op.create_index(
        "ix_captured_item_recent_id",
        "captured_item",
        [sa.text("COALESCE(published_at, captured_at)"), "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_captured_item_recent_id", table_name="captured_item")
    op.drop_index("ix_captured_item_outlier_ratio_id", table_name="captured_item")
    op.drop_index("ix_captured_item_state", table_name="captured_item")
    op.drop_table("captured_item")
