"""Track durable household revisions for SSE reconnect recovery."""
import re

from alembic import op
import sqlalchemy as sa

revision = "037_household_sse_revisions"
down_revision = "036_chore_routine_reminder_times"
branch_labels = None
depends_on = None


def _tables_with_household_id(connection):
    names = [row[0] for row in connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )]
    for name in names:
        if name == "household_revisions" or not re.fullmatch(r"[A-Za-z0-9_]+", name):
            continue
        quoted = '"' + name.replace('"', '""') + '"'
        columns = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({quoted})")}
        if "household_id" in columns:
            yield name


def upgrade():
    op.create_table(
        "household_revisions",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("revision", sa.BigInteger, nullable=False, server_default="0"),
        sa.CheckConstraint("revision >= 0"),
    )
    connection = op.get_bind()
    connection.exec_driver_sql(
        "INSERT INTO household_revisions(household_id,revision) SELECT id,1 FROM households"
    )
    connection.exec_driver_sql("""CREATE TRIGGER household_revision_households_insert
        AFTER INSERT ON households BEGIN
        INSERT INTO household_revisions(household_id,revision) VALUES(NEW.id,1)
        ON CONFLICT(household_id) DO UPDATE SET revision=revision+1;
        END""")
    connection.exec_driver_sql("""CREATE TRIGGER household_revision_households_update
        AFTER UPDATE ON households BEGIN
        INSERT INTO household_revisions(household_id,revision) VALUES(NEW.id,1)
        ON CONFLICT(household_id) DO UPDATE SET revision=revision+1;
        END""")
    for table in _tables_with_household_id(connection):
        quoted = '"' + table.replace('"', '""') + '"'
        for action, source in (("insert", "NEW"), ("update", "NEW"), ("delete", "OLD")):
            trigger = f"household_revision_{table}_{action}"
            connection.exec_driver_sql(f'''CREATE TRIGGER "{trigger}" AFTER {action.upper()} ON {quoted}
                WHEN {source}.household_id IS NOT NULL BEGIN
                INSERT INTO household_revisions(household_id,revision) VALUES({source}.household_id,1)
                ON CONFLICT(household_id) DO UPDATE SET revision=revision+1;
                END''')
    connection.exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (37)")


def downgrade():
    connection = op.get_bind()
    for row in connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'household_revision_%'"
    ):
        connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS "{row[0]}"')
    connection.exec_driver_sql("DELETE FROM schema_migrations WHERE version=37")
    op.drop_table("household_revisions")
