"""Add optional daily reminder times to reading plans."""
from alembic import op
import sqlalchemy as sa

revision = "033_devotional_reminders"
down_revision = "032_dashboard_preferences"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("reading_plans", sa.Column("reminder_time", sa.Text))
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (33)")
