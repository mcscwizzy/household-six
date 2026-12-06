"""Add durable reminders and per-member in-app notifications."""
from alembic import op
import sqlalchemy as sa

revision = "020_reminders_notifications"
down_revision = "019_local_invites_profile_switch"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "scheduled_reminders",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False, server_default=""),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("due_at", sa.Text, nullable=False),
        sa.Column("recurrence", sa.Text, nullable=False, server_default="once"),
        sa.Column("interval_count", sa.Integer, nullable=False, server_default="1"),
        sa.Column("member_ids", sa.Text, nullable=False),
        sa.Column("state", sa.Text, nullable=False, server_default="active"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("retry_at", sa.Text),
        sa.Column("last_error", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("category IN ('calendar','chore','routine','habit','meal','inventory.expiration','inventory.low_stock','maintenance','vehicle','reward.approval','announcement')"),
        sa.CheckConstraint("recurrence IN ('once','daily','weekly','monthly','yearly')"),
        sa.CheckConstraint("interval_count BETWEEN 1 AND 52"),
        sa.CheckConstraint("state IN ('active','complete','cancelled','dead')"),
        sa.CheckConstraint("attempts BETWEEN 0 AND 5"),
    )
    op.create_index("reminders_due", "scheduled_reminders", ["state", "due_at"])
    op.create_index("reminders_household", "scheduled_reminders", ["household_id", "state", "created_at"])
    op.create_table(
        "notification_preferences",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("quiet_start", sa.Text),
        sa.Column("quiet_end", sa.Text),
        sa.Column("timezone", sa.Text),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_table(
        "notifications",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reminder_id", sa.Text, sa.ForeignKey("scheduled_reminders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("occurrence_at", sa.Text, nullable=False),
        sa.Column("available_at", sa.Text, nullable=False),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False, server_default=""),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("read_at", sa.Text),
        sa.UniqueConstraint("reminder_id", "user_id", "occurrence_at", name="notification_occurrence_unique"),
    )
    op.create_index("notifications_member_inbox", "notifications", ["household_id", "user_id", "available_at", "created_at"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (20)")
