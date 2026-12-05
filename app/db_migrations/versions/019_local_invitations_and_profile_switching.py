"""Add one-use local invitations and explicit managed-profile session switching."""
from alembic import op
import sqlalchemy as sa

revision = "019_local_invites_profile_switch"
down_revision = "018_documents"
branch_labels = None
depends_on = None


def upgrade():
    # SQLite accepts a nullable REFERENCES column through ALTER TABLE, while
    # Alembic's generic add_column path tries to add the FK as a separate
    # constraint (which SQLite cannot do without rebuilding the table).
    op.get_bind().exec_driver_sql(
        "ALTER TABLE sessions ADD COLUMN parent_user_id TEXT REFERENCES users(id) ON DELETE CASCADE"
    )
    op.create_index("sessions_parent_user", "sessions", ["parent_user_id"])
    op.create_table(
        "household_invitations",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.Text, nullable=False),
        sa.Column("code_hash", sa.Text, nullable=False, unique=True),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.Column("expires_at", sa.Text, nullable=False),
        sa.Column("consumed_at", sa.Text),
        sa.Column("revoked_at", sa.Text),
        sa.CheckConstraint("role IN ('adult','child','display')"),
    )
    op.create_index("invitations_by_household", "household_invitations",
                    ["household_id", "created_at"])
    op.create_table(
        "parent_pin_attempts",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("failed_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("window_started", sa.Text, nullable=False),
        sa.Column("blocked_until", sa.Text),
        sa.CheckConstraint("failed_count BETWEEN 0 AND 5"),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (19)")
