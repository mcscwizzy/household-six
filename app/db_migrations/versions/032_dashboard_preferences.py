"""Store versioned per-member Today section visibility."""
from alembic import op
import sqlalchemy as sa

revision = "032_dashboard_preferences"
down_revision = "031_allowance_schedules"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dashboard_preferences",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("member_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("visible_sections", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.PrimaryKeyConstraint("household_id", "member_id", name="dashboard_preferences_member"),
        sa.CheckConstraint("version > 0"),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (32)")
