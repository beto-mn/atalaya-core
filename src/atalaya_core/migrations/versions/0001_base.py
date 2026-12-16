"""base

Revision ID: 0001
Revises:
Create Date: 2026-12-15
"""

from collections.abc import Sequence

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Intentionally empty: each module adds its own tables in its own migration.
    pass


def downgrade() -> None:
    pass
