"""Add schedule-versioned chore steps and per-occurrence checklist snapshots."""
from alembic import op
import sqlalchemy as sa

revision = "021_chore_checklists"
down_revision = "020_reminders_notifications"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chore_checklist_steps",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chore_id", sa.Text, sa.ForeignKey("chores.id", ondelete="CASCADE"), nullable=False),
        sa.Column("schedule_version", sa.Integer, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.UniqueConstraint("chore_id", "schedule_version", "position", name="chore_step_order_unique"),
        sa.CheckConstraint("schedule_version > 0"),
        sa.CheckConstraint("position BETWEEN 0 AND 19"),
    )
    op.create_index("chore_steps_version", "chore_checklist_steps",
                    ["household_id", "chore_id", "schedule_version", "position"])
    op.create_table(
        "chore_checklist_progress",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("occurrence_id", sa.Text, nullable=False, primary_key=True),
        sa.Column("chore_id", sa.Text, sa.ForeignKey("chores.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_id", sa.Text, sa.ForeignKey("chore_checklist_steps.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("checked", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("checked_by", sa.Text, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("position BETWEEN 0 AND 19"),
        sa.CheckConstraint("version > 0"),
    )
    op.create_index("chore_steps_occurrence", "chore_checklist_progress",
                    ["household_id", "occurrence_id", "position"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (21)")
