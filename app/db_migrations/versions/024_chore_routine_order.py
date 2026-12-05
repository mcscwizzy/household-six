"""Add household-scoped configurable chore routine ordering."""
from alembic import op
import sqlalchemy as sa

revision = "024_chore_routine_order"
down_revision = "023_habit_achievements"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "household_chore_preferences",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("routine_order", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("version > 0"),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (24)")
