"""Add encrypted credentials and provider type for read-only CalDAV sources."""
from alembic import op
import sqlalchemy as sa


revision = "046_caldav_read_only_sources"
down_revision = "045_budget_record_management"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("calendar_subscriptions", sa.Column(
        "source_type", sa.Text, nullable=False, server_default="ics"))
    op.add_column("calendar_subscriptions", sa.Column("credentials_ciphertext", sa.LargeBinary))
    connection = op.get_bind()
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_provider_insert
        BEFORE INSERT ON calendar_subscriptions
        WHEN NEW.source_type NOT IN ('ics','caldav')
          OR (NEW.source_type='ics' AND NEW.credentials_ciphertext IS NOT NULL)
          OR (NEW.source_type='caldav' AND NEW.credentials_ciphertext IS NULL)
        BEGIN SELECT RAISE(ABORT,'invalid calendar subscription provider data'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_provider_update
        BEFORE UPDATE OF source_type,credentials_ciphertext ON calendar_subscriptions
        WHEN NEW.source_type NOT IN ('ics','caldav')
          OR (NEW.source_type='ics' AND NEW.credentials_ciphertext IS NOT NULL)
          OR (NEW.source_type='caldav' AND NEW.credentials_ciphertext IS NULL)
        BEGIN SELECT RAISE(ABORT,'invalid calendar subscription provider data'); END""")
    connection.exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (46)")


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql(
        "SELECT 1 FROM calendar_subscriptions WHERE source_type='caldav' LIMIT 1"
    ).first():
        raise RuntimeError("Cannot remove CalDAV support while CalDAV subscriptions exist.")
    connection.exec_driver_sql("DELETE FROM schema_migrations WHERE version=46")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS calendar_subscription_provider_insert")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS calendar_subscription_provider_update")
    # SQLite's table-copy downgrade temporarily renames this table. The existing
    # source-event trigger on calendar_subscription_events references its name,
    # so use SQLite's in-place column drop to preserve every existing trigger.
    connection.exec_driver_sql("ALTER TABLE calendar_subscriptions DROP COLUMN credentials_ciphertext")
    connection.exec_driver_sql("ALTER TABLE calendar_subscriptions DROP COLUMN source_type")
