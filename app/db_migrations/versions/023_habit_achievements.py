"""Persist consecutive scheduled-check-in habit milestones."""
from alembic import op
import sqlalchemy as sa

revision = "023_habit_achievements"
down_revision = "022_habit_schedules"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "habit_achievements",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("habit_id", sa.Text, sa.ForeignKey("habits.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("milestone", sa.Integer, primary_key=True),
        sa.Column("unlocked_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("milestone IN (7,30,100)"),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (23)")
