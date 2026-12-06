"""Add recurring allowance credit schedules without rewriting the ledger."""
from alembic import op
import sqlalchemy as sa

revision = "031_allowance_schedules"
down_revision = "030_custom_habit_intervals"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "allowance_schedules",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("member_id", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("note", sa.Text, nullable=False),
        sa.Column("recurrence", sa.Text, nullable=False),
        sa.Column("anchor_date", sa.Text, nullable=False),
        sa.Column("anchor_day", sa.Integer, nullable=False),
        sa.Column("next_due", sa.Text, nullable=False),
        sa.Column("state", sa.Text, nullable=False, server_default="active"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("amount_cents BETWEEN 1 AND 9999999"),
        sa.CheckConstraint("recurrence IN ('weekly','monthly')"),
        sa.CheckConstraint("anchor_day BETWEEN 1 AND 31"),
        sa.CheckConstraint("state IN ('active','cancelled')"),
        sa.CheckConstraint("version > 0"),
    )
    op.create_index("allowance_schedules_due", "allowance_schedules", ["state", "next_due", "id"])
    op.create_index("allowance_schedules_member", "allowance_schedules", ["household_id", "member_id", "state"])
    op.create_table(
        "allowance_schedule_runs",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("schedule_id", sa.Text, sa.ForeignKey("allowance_schedules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scheduled_for", sa.Text, nullable=False),
        sa.Column("ledger_entry_id", sa.Text, sa.ForeignKey("allowance_entries.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("schedule_id", "scheduled_for", name="allowance_schedule_run_once"),
        sa.UniqueConstraint("ledger_entry_id", name="allowance_schedule_run_ledger_once"),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (31)")
