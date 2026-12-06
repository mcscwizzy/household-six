"""Persist bounded, hashed authentication rate-limit buckets."""
from alembic import op
import sqlalchemy as sa

revision = "029_persistent_auth_rate_limits"
down_revision = "028_inventory_reminder_sources"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "auth_rate_limits",
        sa.Column("bucket_hash", sa.String(length=64), primary_key=True),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        sa.Column("window_started", sa.Float(), nullable=False),
        sa.Column("blocked_until", sa.Float(), nullable=False, server_default="0"),
        sa.CheckConstraint("failure_count > 0", name="ck_auth_rate_limits_failure_count"),
    )
    op.create_index("auth_rate_limits_window", "auth_rate_limits", ["window_started"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (29)")
