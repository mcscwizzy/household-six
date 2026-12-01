"""Store one versioned household wall display configuration."""
from alembic import op
import sqlalchemy as sa

revision = "034_wall_display_preferences"
down_revision = "033_devotional_reminders"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "wall_display_preferences",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("enabled_widgets", sa.Text, nullable=False),
        sa.Column("show_clock", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("show_calendar", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("screensaver_enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("display_start", sa.Text),
        sa.Column("display_end", sa.Text),
        sa.Column("quiet_start", sa.Text),
        sa.Column("quiet_end", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("version > 0"),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (34)")
