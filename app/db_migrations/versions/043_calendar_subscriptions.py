"""Add opt-in read-only household calendar feed subscriptions."""
from alembic import op
import sqlalchemy as sa

revision = "043_calendar_subscriptions"
down_revision = "042_mcp_http_rate_limits"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "calendar_subscriptions",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("calendar_id", sa.Text, sa.ForeignKey("calendars.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("source_url", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("safe_error_code", sa.Text),
        sa.Column("etag", sa.Text),
        sa.Column("last_modified", sa.Text),
        sa.Column("last_sync_at", sa.Text),
        sa.Column("next_sync_at", sa.Text, nullable=False),
        sa.Column("failure_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("archived_at", sa.Text),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 80", name="calendar_subscription_name_length"),
        sa.CheckConstraint("length(source_url) BETWEEN 1 AND 2048", name="calendar_subscription_url_length"),
        sa.CheckConstraint("status IN ('pending','synced','error')", name="calendar_subscription_status"),
        sa.CheckConstraint("safe_error_code IS NULL OR safe_error_code IN ('invalid_url','unsafe_destination','dns_error','network_error','redirect','invalid_status','too_large','invalid_response','parse_error')", name="calendar_subscription_safe_error"),
        sa.CheckConstraint("failure_count BETWEEN 0 AND 12", name="calendar_subscription_failures"),
    )
    op.create_index("calendar_subscriptions_due", "calendar_subscriptions",
                    ["archived_at", "next_sync_at", "household_id"])
    op.create_index("calendar_subscriptions_calendar", "calendar_subscriptions",
                    ["household_id", "calendar_id", "archived_at"])
    op.create_table(
        "calendar_subscription_events",
        sa.Column("subscription_id", sa.Text,
                  sa.ForeignKey("calendar_subscriptions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("household_id", sa.Text,
                  sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("external_uid", sa.Text, nullable=False),
        sa.Column("recurrence_id", sa.Text, nullable=False, server_default=""),
        sa.Column("event_id", sa.Text, sa.ForeignKey("calendar_events.item_id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("last_seen_at", sa.Text, nullable=False),
        sa.PrimaryKeyConstraint("subscription_id", "external_uid", "recurrence_id",
                                name="calendar_subscription_external_event_unique"),
        sa.CheckConstraint("length(external_uid) BETWEEN 1 AND 255", name="calendar_subscription_uid_length"),
        sa.CheckConstraint("length(recurrence_id) <= 64", name="calendar_subscription_recurrence_id_length"),
    )
    op.create_index("calendar_subscription_events_household", "calendar_subscription_events",
                    ["household_id", "subscription_id"])
    connection = op.get_bind()
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_calendar_insert
        BEFORE INSERT ON calendar_subscriptions
        WHEN NOT EXISTS (SELECT 1 FROM calendars WHERE id=NEW.calendar_id AND household_id=NEW.household_id)
        BEGIN SELECT RAISE(ABORT,'calendar subscription household mismatch'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_calendar_update
        BEFORE UPDATE OF household_id,calendar_id ON calendar_subscriptions
        WHEN NOT EXISTS (SELECT 1 FROM calendars WHERE id=NEW.calendar_id AND household_id=NEW.household_id)
        BEGIN SELECT RAISE(ABORT,'calendar subscription household mismatch'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_event_insert
        BEFORE INSERT ON calendar_subscription_events
        WHEN NOT EXISTS (
            SELECT 1 FROM calendar_subscriptions s JOIN calendar_events e
              ON e.item_id=NEW.event_id AND e.household_id=s.household_id
            WHERE s.id=NEW.subscription_id AND s.household_id=NEW.household_id
        ) BEGIN SELECT RAISE(ABORT,'calendar subscription event household mismatch'); END""")
    for action, source in (("insert", "NEW"), ("update", "NEW"), ("delete", "OLD")):
        connection.exec_driver_sql(f'''CREATE TRIGGER household_revision_calendar_subscriptions_{action}
            AFTER {action.upper()} ON calendar_subscriptions WHEN {source}.household_id IS NOT NULL BEGIN
            INSERT INTO household_revisions(household_id,revision) VALUES({source}.household_id,1)
            ON CONFLICT(household_id) DO UPDATE SET revision=revision+1;
            END''')
    connection.exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (43)")


def downgrade():
    connection = op.get_bind()
    connection.exec_driver_sql("DELETE FROM schema_migrations WHERE version=43")
    for trigger in (
        "calendar_subscription_calendar_insert", "calendar_subscription_calendar_update",
        "calendar_subscription_event_insert", "household_revision_calendar_subscriptions_insert",
        "household_revision_calendar_subscriptions_update", "household_revision_calendar_subscriptions_delete",
    ):
        connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS "{trigger}"')
    op.drop_table("calendar_subscription_events")
    op.drop_index("calendar_subscriptions_calendar", table_name="calendar_subscriptions")
    op.drop_index("calendar_subscriptions_due", table_name="calendar_subscriptions")
    op.drop_table("calendar_subscriptions")
