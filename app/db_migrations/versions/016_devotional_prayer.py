"""Add optional family reading plans, private notes and prayer requests."""
from alembic import op
import sqlalchemy as sa

revision = "016_devotional_prayer"
down_revision = "015_household_budget"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "devotional_entries",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("scripture_reference", sa.Text, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("visibility", sa.Text, nullable=False),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("archived_at", sa.Text),
        sa.CheckConstraint("visibility IN ('family','private')"),
    )
    op.create_index("devotional_entries_visible", "devotional_entries", ["household_id", "visibility", "created_by", "archived_at"])
    op.create_table(
        "reading_plans",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("visibility", sa.Text, nullable=False),
        sa.Column("start_on", sa.Text, nullable=False),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("archived_at", sa.Text),
        sa.CheckConstraint("visibility IN ('family','private')"),
    )
    op.create_index("reading_plans_visible", "reading_plans", ["household_id", "visibility", "created_by", "archived_at"])
    op.create_table(
        "reading_plan_days",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plan_id", sa.Text, sa.ForeignKey("reading_plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day_number", sa.Integer, nullable=False),
        sa.Column("scripture_reference", sa.Text, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.CheckConstraint("day_number BETWEEN 1 AND 365"),
        sa.UniqueConstraint("household_id", "plan_id", "day_number", name="reading_plan_day_unique"),
    )
    op.create_index("reading_plan_days_ordered", "reading_plan_days", ["household_id", "plan_id", "day_number"])
    op.create_table(
        "reading_progress",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plan_id", sa.Text, sa.ForeignKey("reading_plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("member_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day_number", sa.Integer, nullable=False),
        sa.Column("completed_at", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.CheckConstraint("day_number BETWEEN 1 AND 365"),
        sa.UniqueConstraint("household_id", "plan_id", "member_id", "day_number", name="reading_progress_member_day_unique"),
    )
    op.create_index("reading_progress_by_plan", "reading_progress", ["household_id", "plan_id", "member_id"])
    op.create_table(
        "prayer_requests",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("details", sa.Text, nullable=False),
        sa.Column("visibility", sa.Text, nullable=False),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("answered_on", sa.Text),
        sa.Column("answer_note", sa.Text, nullable=False, server_default=""),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("archived_at", sa.Text),
        sa.CheckConstraint("visibility IN ('family','private')"),
    )
    op.create_index("prayers_visible", "prayer_requests", ["household_id", "visibility", "created_by", "archived_at"])
    op.create_table(
        "devotional_notes",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("member_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("devotional_id", sa.Text, sa.ForeignKey("devotional_entries.id", ondelete="CASCADE")),
        sa.Column("plan_day_id", sa.Text, sa.ForeignKey("reading_plan_days.id", ondelete="CASCADE")),
        sa.Column("note", sa.Text, nullable=False),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.CheckConstraint("(devotional_id IS NULL) <> (plan_day_id IS NULL)"),
    )
    op.create_index("devotional_notes_by_member", "devotional_notes", ["household_id", "member_id", "updated_at"])
    op.create_index("devotional_note_entry_unique", "devotional_notes", ["household_id", "member_id", "devotional_id"],
                    unique=True, sqlite_where=sa.text("devotional_id IS NOT NULL"))
    op.create_index("devotional_note_day_unique", "devotional_notes", ["household_id", "member_id", "plan_day_id"],
                    unique=True, sqlite_where=sa.text("plan_day_id IS NOT NULL"))
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (16)")
