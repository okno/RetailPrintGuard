"""Store per-printer beeper settings and one short-lived test request per printer."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from retailprintguard.db.types import UTCDateTime, UUIDBinary

revision: str = "6d2a19c84b0e"
down_revision: str | None = "5f9a2c7d1e84"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "beeper_profiles",
        sa.Column("device_id", sa.String(64), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("on_ms", sa.Integer(), nullable=False),
        sa.Column("off_ms", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("test_id", UUIDBinary()),
        sa.Column("test_requested_at", UTCDateTime()),
        sa.Column("test_pattern", sa.JSON(none_as_null=True)),
        sa.Column("test_status", sa.String(16)),
        sa.CheckConstraint("count BETWEEN 1 AND 63", name="count_range"),
        sa.CheckConstraint("on_ms BETWEEN 0 AND 25500 AND on_ms % 100 = 0", name="on_range"),
        sa.CheckConstraint("off_ms BETWEEN 0 AND 25500 AND off_ms % 100 = 0", name="off_range"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def downgrade() -> None:
    op.drop_table("beeper_profiles")
