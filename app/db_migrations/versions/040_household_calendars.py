"""Add household-shared calendars and assign existing events to Family."""
from alembic import op
import sqlalchemy as sa

revision = "040_household_calendars"
down_revision = "039_calendar_event_categories"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "calendars",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("color", sa.Text, nullable=False, server_default="#78937D"),
        sa.Column("is_default", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("is_default IN (0, 1)"),
    )
    connection = op.get_bind()
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX calendars_household_name_unique ON calendars(household_id,name COLLATE NOCASE)"
    )
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX calendars_one_default_per_household ON calendars(household_id) WHERE is_default=1"
    )
    connection.exec_driver_sql("""INSERT INTO calendars(id,household_id,name,color,is_default)
        SELECT id || ':family',id,'Family','#78937D',1 FROM households""")
    # SQLite permits adding a nullable REFERENCES column in place; Alembic's
    # generic add_column path attempts a separate unsupported constraint ALTER.
    connection.exec_driver_sql(
        "ALTER TABLE calendar_events ADD COLUMN calendar_id TEXT REFERENCES calendars(id) ON DELETE RESTRICT"
    )
    connection.exec_driver_sql("""UPDATE calendar_events SET calendar_id=(
        SELECT id FROM calendars WHERE calendars.household_id=calendar_events.household_id AND is_default=1
    ) WHERE calendar_id IS NULL""")
    op.create_index("calendar_events_household_calendar", "calendar_events", ["household_id", "calendar_id"])
    connection.exec_driver_sql("""CREATE TRIGGER calendar_default_after_household_insert
        AFTER INSERT ON households WHEN NOT EXISTS (
            SELECT 1 FROM calendars WHERE household_id=NEW.id AND is_default=1
        ) BEGIN
            INSERT INTO calendars(id,household_id,name,color,is_default)
            VALUES(NEW.id || ':family',NEW.id,'Family','#78937D',1);
        END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_event_collection_insert
        BEFORE INSERT ON calendar_events WHEN NEW.calendar_id IS NULL OR NOT EXISTS (
            SELECT 1 FROM calendars WHERE id=NEW.calendar_id AND household_id=NEW.household_id
        ) BEGIN SELECT RAISE(ABORT,'calendar household mismatch'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER calendar_event_collection_update
        BEFORE UPDATE OF calendar_id,household_id ON calendar_events WHEN NEW.calendar_id IS NULL OR NOT EXISTS (
            SELECT 1 FROM calendars WHERE id=NEW.calendar_id AND household_id=NEW.household_id
        ) BEGIN SELECT RAISE(ABORT,'calendar household mismatch'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER household_revision_calendars_insert AFTER INSERT ON calendars
        WHEN NEW.household_id IS NOT NULL BEGIN
            INSERT INTO household_revisions(household_id,revision) VALUES(NEW.household_id,1)
            ON CONFLICT(household_id) DO UPDATE SET revision=revision+1;
        END""")
    connection.exec_driver_sql("""CREATE TRIGGER household_revision_calendars_update AFTER UPDATE ON calendars
        WHEN NEW.household_id IS NOT NULL BEGIN
            INSERT INTO household_revisions(household_id,revision) VALUES(NEW.household_id,1)
            ON CONFLICT(household_id) DO UPDATE SET revision=revision+1;
        END""")
    connection.exec_driver_sql("""CREATE TRIGGER household_revision_calendars_delete AFTER DELETE ON calendars
        WHEN OLD.household_id IS NOT NULL BEGIN
            INSERT INTO household_revisions(household_id,revision) VALUES(OLD.household_id,1)
            ON CONFLICT(household_id) DO UPDATE SET revision=revision+1;
        END""")
    connection.exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (40)")


def downgrade():
    connection = op.get_bind()
    connection.exec_driver_sql("DELETE FROM schema_migrations WHERE version=40")
    for trigger in (
        "calendar_default_after_household_insert", "calendar_event_collection_insert", "calendar_event_collection_update",
        "household_revision_calendars_insert", "household_revision_calendars_update", "household_revision_calendars_delete",
    ):
        connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS "{trigger}"')
    op.drop_index("calendar_events_household_calendar", table_name="calendar_events")
    connection.exec_driver_sql("ALTER TABLE calendar_events DROP COLUMN calendar_id")
    op.drop_table("calendars")
