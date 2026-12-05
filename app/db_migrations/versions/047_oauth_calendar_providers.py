"""Add optional encrypted OAuth connections for read-only calendar providers."""
from alembic import op
import sqlalchemy as sa


revision = "047_oauth_calendar_providers"
down_revision = "046_caldav_read_only_sources"
branch_labels = None
depends_on = None


def _provider_triggers(connection):
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_provider_insert
        BEFORE INSERT ON calendar_subscriptions
        WHEN NEW.source_type NOT IN ('ics','caldav','google','microsoft')
          OR (NEW.source_type='ics' AND (NEW.credentials_ciphertext IS NOT NULL
              OR NEW.provider_account_id IS NOT NULL OR NEW.external_calendar_id IS NOT NULL))
          OR (NEW.source_type='caldav' AND (NEW.credentials_ciphertext IS NULL
              OR NEW.provider_account_id IS NOT NULL OR NEW.external_calendar_id IS NOT NULL))
          OR (NEW.source_type IN ('google','microsoft') AND (NEW.credentials_ciphertext IS NOT NULL
              OR NEW.provider_account_id IS NULL OR NEW.external_calendar_id IS NULL
              OR NOT EXISTS (SELECT 1 FROM calendar_provider_accounts a
                  WHERE a.id=NEW.provider_account_id AND a.household_id=NEW.household_id
                    AND a.provider=NEW.source_type)))
        BEGIN SELECT RAISE(ABORT,'invalid calendar subscription provider data'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_subscription_provider_update
        BEFORE UPDATE OF source_type,credentials_ciphertext,provider_account_id,external_calendar_id,household_id
        ON calendar_subscriptions
        WHEN NEW.source_type NOT IN ('ics','caldav','google','microsoft')
          OR (NEW.source_type='ics' AND (NEW.credentials_ciphertext IS NOT NULL
              OR NEW.provider_account_id IS NOT NULL OR NEW.external_calendar_id IS NOT NULL))
          OR (NEW.source_type='caldav' AND (NEW.credentials_ciphertext IS NULL
              OR NEW.provider_account_id IS NOT NULL OR NEW.external_calendar_id IS NOT NULL))
          OR (NEW.source_type IN ('google','microsoft') AND (NEW.credentials_ciphertext IS NOT NULL
              OR NEW.provider_account_id IS NULL OR NEW.external_calendar_id IS NULL
              OR NOT EXISTS (SELECT 1 FROM calendar_provider_accounts a
                  WHERE a.id=NEW.provider_account_id AND a.household_id=NEW.household_id
                    AND a.provider=NEW.source_type)))
        BEGIN SELECT RAISE(ABORT,'invalid calendar subscription provider data'); END""")


def upgrade():
    connection = op.get_bind()
    op.create_table(
        "calendar_provider_accounts",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.Text, nullable=False),
        sa.Column("display_name", sa.Text, nullable=False),
        sa.Column("token_ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("expires_at", sa.Text, nullable=False),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.UniqueConstraint("id", "household_id", name="calendar_provider_account_household_unique"),
        sa.UniqueConstraint("household_id", "provider", name="calendar_provider_household_unique"),
        sa.CheckConstraint("provider IN ('google','microsoft')", name="calendar_provider_account_provider"),
        sa.CheckConstraint("length(display_name) BETWEEN 1 AND 120", name="calendar_provider_account_name"),
        sa.CheckConstraint("length(token_ciphertext) BETWEEN 29 AND 65536", name="calendar_provider_token_size"),
        sa.CheckConstraint("version > 0", name="calendar_provider_account_version"),
    )
    op.create_table(
        "calendar_oauth_states",
        sa.Column("state_hash", sa.Text, primary_key=True),
        sa.Column("provider", sa.Text, nullable=False),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id_hash", sa.Text, nullable=False),
        sa.Column("verifier_ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("expires_at", sa.Text, nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("provider IN ('google','microsoft')", name="calendar_oauth_state_provider"),
        sa.CheckConstraint("length(state_hash)=64", name="calendar_oauth_state_hash"),
        sa.CheckConstraint("length(session_id_hash)=64", name="calendar_oauth_session_hash"),
        sa.CheckConstraint("length(verifier_ciphertext) BETWEEN 29 AND 512", name="calendar_oauth_verifier_size"),
    )
    op.create_index("calendar_oauth_state_expiry", "calendar_oauth_states", ["expires_at"])
    op.add_column("calendar_subscriptions", sa.Column("provider_account_id", sa.Text))
    op.add_column("calendar_subscriptions", sa.Column("external_calendar_id", sa.Text))
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS calendar_subscription_provider_insert")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS calendar_subscription_provider_update")
    _provider_triggers(connection)
    connection.exec_driver_sql("""CREATE TRIGGER calendar_provider_account_delete_guard
        BEFORE DELETE ON calendar_provider_accounts
        WHEN EXISTS (SELECT 1 FROM calendar_subscriptions s WHERE s.provider_account_id=OLD.id)
        BEGIN SELECT RAISE(ABORT,'provider account still has subscriptions'); END""")
    connection.exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (47)")


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql("""SELECT 1 FROM calendar_subscriptions
        WHERE source_type IN ('google','microsoft') LIMIT 1""").first():
        raise RuntimeError("Cannot remove calendar provider support while provider subscriptions exist.")
    if connection.exec_driver_sql("SELECT 1 FROM calendar_provider_accounts LIMIT 1").first():
        raise RuntimeError("Cannot remove calendar provider support while connected accounts exist.")
    connection.exec_driver_sql("DELETE FROM schema_migrations WHERE version=47")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS calendar_subscription_provider_insert")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS calendar_subscription_provider_update")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS calendar_provider_account_delete_guard")
    op.drop_column("calendar_subscriptions", "external_calendar_id")
    op.drop_column("calendar_subscriptions", "provider_account_id")
    op.drop_index("calendar_oauth_state_expiry", table_name="calendar_oauth_states")
    op.drop_table("calendar_oauth_states")
    op.drop_table("calendar_provider_accounts")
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
