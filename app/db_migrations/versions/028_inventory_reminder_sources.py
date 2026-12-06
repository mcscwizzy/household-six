"""Track automatic reminder sources without changing manual reminder records."""
from alembic import op
import sqlalchemy as sa

revision = "028_inventory_reminder_sources"
down_revision = "027_inventory_barcodes"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("scheduled_reminders", sa.Column("source_key", sa.Text))
    op.add_column("scheduled_reminders", sa.Column("source_signature", sa.Text))
    op.create_index(
        "reminders_auto_source",
        "scheduled_reminders",
        ["household_id", "source_key"],
        unique=True,
        sqlite_where=sa.text("source_key IS NOT NULL"),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (28)")
