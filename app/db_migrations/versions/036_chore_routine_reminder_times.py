"""Add household-configurable local reminder times for chore routines."""
from alembic import op
import sqlalchemy as sa

revision = "036_chore_routine_reminder_times"
down_revision = "035_local_photo_albums"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("household_chore_preferences", sa.Column(
        "morning_reminder_time", sa.Text, nullable=False, server_default="08:00"))
    op.add_column("household_chore_preferences", sa.Column(
        "anytime_reminder_time", sa.Text, nullable=False, server_default="09:00"))
    op.add_column("household_chore_preferences", sa.Column(
        "bedtime_reminder_time", sa.Text, nullable=False, server_default="19:00"))
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (36)")
