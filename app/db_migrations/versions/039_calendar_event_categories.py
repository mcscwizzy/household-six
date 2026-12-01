"""Store a household-local category on calendar events."""
from alembic import op
import sqlalchemy as sa

revision = "039_calendar_event_categories"
down_revision = "038_calendar_occurrence_overrides"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "calendar_events",
        sa.Column("category", sa.Text, nullable=False, server_default="general"),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (39)")


def downgrade():
    op.get_bind().exec_driver_sql("DELETE FROM schema_migrations WHERE version=39")
    op.drop_column("calendar_events", "category")
