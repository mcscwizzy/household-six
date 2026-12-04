"""Retain same-origin CalDAV resource identifiers and entity tags."""
from alembic import op
import sqlalchemy as sa


revision = "049_caldav_resource_metadata"
down_revision = "048_meal_leftovers"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("calendar_subscription_events", sa.Column("remote_href", sa.Text))
    op.add_column("calendar_subscription_events", sa.Column("remote_etag", sa.Text))
    connection = op.get_bind()
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_remote_metadata_insert
        BEFORE INSERT ON calendar_subscription_events
        WHEN (NEW.remote_href IS NOT NULL AND length(NEW.remote_href) NOT BETWEEN 1 AND 2048)
          OR (NEW.remote_etag IS NOT NULL AND length(NEW.remote_etag) NOT BETWEEN 1 AND 512)
        BEGIN SELECT RAISE(ABORT,'invalid calendar remote metadata'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_remote_metadata_update
        BEFORE UPDATE OF remote_href,remote_etag ON calendar_subscription_events
        WHEN (NEW.remote_href IS NOT NULL AND length(NEW.remote_href) NOT BETWEEN 1 AND 2048)
          OR (NEW.remote_etag IS NOT NULL AND length(NEW.remote_etag) NOT BETWEEN 1 AND 512)
        BEGIN SELECT RAISE(ABORT,'invalid calendar remote metadata'); END""")
    connection.exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (49)")


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql("""SELECT 1 FROM calendar_subscription_events
        WHERE remote_href IS NOT NULL OR remote_etag IS NOT NULL LIMIT 1""").first():
        raise RuntimeError("Cannot remove CalDAV resource metadata while it is in use.")
    connection.exec_driver_sql("DELETE FROM schema_migrations WHERE version=49")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS calendar_subscription_remote_metadata_insert")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS calendar_subscription_remote_metadata_update")
    connection.exec_driver_sql("ALTER TABLE calendar_subscription_events DROP COLUMN remote_etag")
    connection.exec_driver_sql("ALTER TABLE calendar_subscription_events DROP COLUMN remote_href")
