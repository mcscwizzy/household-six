"""Add opt-in CalDAV write modes and a durable conditional-write outbox."""
from alembic import op
import sqlalchemy as sa


revision = "050_caldav_bidirectional_jobs"
down_revision = "049_caldav_resource_metadata"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    op.add_column("calendar_subscriptions", sa.Column(
        "sync_mode", sa.Text, nullable=False, server_default="read_only",
    ))
    op.add_column("calendar_subscription_events", sa.Column(
        "origin", sa.Text, nullable=False, server_default="remote",
    ))
    op.create_table(
        "calendar_outbound_jobs",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("subscription_id", sa.Text,
                  sa.ForeignKey("calendar_subscriptions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("household_id", sa.Text,
                  sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_id", sa.Text, sa.ForeignKey("items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("external_uid", sa.Text, nullable=False),
        sa.Column("operation", sa.Text, nullable=False),
        sa.Column("resource_href", sa.Text, nullable=False),
        sa.Column("expected_etag", sa.Text),
        sa.Column("payload", sa.LargeBinary),
        sa.Column("remote_payload", sa.LargeBinary),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("safe_error_code", sa.Text),
        sa.Column("last_remote_etag", sa.Text),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("subscription_id", "external_uid", name="calendar_outbound_resource_unique"),
        sa.CheckConstraint("operation IN ('put','delete')", name="calendar_outbound_operation"),
        sa.CheckConstraint("status IN ('pending','retrying','conflict','error','complete')",
                           name="calendar_outbound_status"),
        sa.CheckConstraint("attempt_count BETWEEN 0 AND 12", name="calendar_outbound_attempts"),
        sa.CheckConstraint("length(external_uid) BETWEEN 1 AND 255", name="calendar_outbound_uid_length"),
        sa.CheckConstraint("length(resource_href) BETWEEN 1 AND 2048", name="calendar_outbound_href_length"),
        sa.CheckConstraint("expected_etag IS NULL OR length(expected_etag) BETWEEN 1 AND 512",
                           name="calendar_outbound_etag_length"),
        sa.CheckConstraint("payload IS NULL OR length(payload) BETWEEN 1 AND 524288",
                           name="calendar_outbound_payload_length"),
        sa.CheckConstraint("remote_payload IS NULL OR length(remote_payload) BETWEEN 1 AND 524288",
                           name="calendar_outbound_remote_payload_length"),
        sa.CheckConstraint("last_remote_etag IS NULL OR length(last_remote_etag) BETWEEN 1 AND 512",
                           name="calendar_outbound_result_etag_length"),
        sa.CheckConstraint("safe_error_code IS NULL OR safe_error_code IN "
                           "('network_error','precondition_failed','remote_missing','invalid_status',"
                           "'credentials_unavailable')", name="calendar_outbound_error"),
        sa.CheckConstraint("(operation='put' AND payload IS NOT NULL) OR "
                           "(operation='delete' AND payload IS NULL)",
                           name="calendar_outbound_payload_operation"),
    )
    op.create_index("calendar_outbound_due", "calendar_outbound_jobs",
                    ["status", "next_attempt_at", "household_id"])
    op.create_index("calendar_outbound_event", "calendar_outbound_jobs",
                    ["household_id", "event_id", "status"])
    op.create_index("calendar_one_active_bidirectional_source", "calendar_subscriptions",
                    ["household_id", "calendar_id"], unique=True,
                    sqlite_where=sa.text("source_type='caldav' AND sync_mode='bidirectional' AND archived_at IS NULL"))

    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_sync_mode_insert
        BEFORE INSERT ON calendar_subscriptions
        WHEN NEW.sync_mode NOT IN ('read_only','bidirectional')
          OR (NEW.sync_mode='bidirectional' AND NEW.source_type<>'caldav')
        BEGIN SELECT RAISE(ABORT,'invalid calendar subscription sync mode'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_sync_mode_update
        BEFORE UPDATE OF sync_mode,source_type ON calendar_subscriptions
        WHEN NEW.sync_mode NOT IN ('read_only','bidirectional')
          OR (NEW.sync_mode='bidirectional' AND NEW.source_type<>'caldav')
        BEGIN SELECT RAISE(ABORT,'invalid calendar subscription sync mode'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_event_origin_insert
        BEFORE INSERT ON calendar_subscription_events
        WHEN NEW.origin NOT IN ('remote','local')
          OR (NEW.origin='local' AND NOT EXISTS (
              SELECT 1 FROM calendar_subscriptions s
              WHERE s.id=NEW.subscription_id AND s.household_id=NEW.household_id
                AND s.source_type='caldav' AND s.sync_mode='bidirectional'))
        BEGIN SELECT RAISE(ABORT,'invalid calendar event origin'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_event_origin_update
        BEFORE UPDATE OF origin,subscription_id,household_id ON calendar_subscription_events
        WHEN NEW.origin NOT IN ('remote','local')
          OR (NEW.origin='local' AND NOT EXISTS (
              SELECT 1 FROM calendar_subscriptions s
              WHERE s.id=NEW.subscription_id AND s.household_id=NEW.household_id
                AND s.source_type='caldav' AND s.sync_mode='bidirectional'))
        BEGIN SELECT RAISE(ABORT,'invalid calendar event origin'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_outbound_job_insert
        BEFORE INSERT ON calendar_outbound_jobs
        WHEN NOT EXISTS (
            SELECT 1 FROM calendar_subscriptions s
            JOIN items i ON i.id=NEW.event_id AND i.household_id=s.household_id AND i.kind='event'
            JOIN calendar_events e ON e.item_id=i.id AND e.household_id=i.household_id
            WHERE s.id=NEW.subscription_id AND s.household_id=NEW.household_id
              AND s.source_type='caldav' AND s.sync_mode='bidirectional'
              AND COALESCE(NULLIF(e.ics_uid,''),e.item_id || '@household-six.local')=NEW.external_uid)
        BEGIN SELECT RAISE(ABORT,'calendar outbound job scope mismatch'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_outbound_job_update
        BEFORE UPDATE OF subscription_id,household_id,event_id,external_uid,operation,resource_href,
            expected_etag,payload,status,attempt_count,next_attempt_at,safe_error_code,last_remote_etag
        ON calendar_outbound_jobs
        WHEN NOT EXISTS (
            SELECT 1 FROM calendar_subscriptions s
            JOIN items i ON i.id=NEW.event_id AND i.household_id=s.household_id AND i.kind='event'
            JOIN calendar_events e ON e.item_id=i.id AND e.household_id=i.household_id
            WHERE s.id=NEW.subscription_id AND s.household_id=NEW.household_id
              AND s.source_type='caldav' AND s.sync_mode='bidirectional'
              AND COALESCE(NULLIF(e.ics_uid,''),e.item_id || '@household-six.local')=NEW.external_uid)
        BEGIN SELECT RAISE(ABORT,'calendar outbound job scope mismatch'); END""")
    for action, source in (("insert", "NEW"), ("update", "NEW"), ("delete", "OLD")):
        connection.exec_driver_sql(f'''CREATE TRIGGER household_revision_calendar_outbound_{action}
            AFTER {action.upper()} ON calendar_outbound_jobs WHEN {source}.household_id IS NOT NULL BEGIN
            INSERT INTO household_revisions(household_id,revision) VALUES({source}.household_id,1)
            ON CONFLICT(household_id) DO UPDATE SET revision=revision+1;
            END''')
    connection.exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (50)")


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql("""SELECT 1 FROM calendar_subscriptions WHERE sync_mode='bidirectional'
        UNION ALL SELECT 1 FROM calendar_subscription_events WHERE origin='local'
        UNION ALL SELECT 1 FROM calendar_outbound_jobs LIMIT 1""").first():
        raise RuntimeError("Cannot remove CalDAV write support while outbound calendar state exists.")
    connection.exec_driver_sql("DELETE FROM schema_migrations WHERE version=50")
    for name in (
        "calendar_subscription_sync_mode_insert", "calendar_subscription_sync_mode_update",
        "calendar_subscription_event_origin_insert", "calendar_subscription_event_origin_update",
        "calendar_outbound_job_insert", "calendar_outbound_job_update",
        "household_revision_calendar_outbound_insert", "household_revision_calendar_outbound_update",
        "household_revision_calendar_outbound_delete",
    ):
        connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS "{name}"')
    op.drop_index("calendar_outbound_event", table_name="calendar_outbound_jobs")
    op.drop_index("calendar_outbound_due", table_name="calendar_outbound_jobs")
    op.drop_index("calendar_one_active_bidirectional_source", table_name="calendar_subscriptions")
    op.drop_table("calendar_outbound_jobs")
    op.drop_column("calendar_subscription_events", "origin")
    op.drop_column("calendar_subscriptions", "sync_mode")
