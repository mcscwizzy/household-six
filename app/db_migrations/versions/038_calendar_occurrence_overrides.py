"""Link one-off calendar overrides to recurring source occurrences."""
from alembic import op
import sqlalchemy as sa

revision = "038_calendar_occurrence_overrides"
down_revision = "037_household_sse_revisions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "calendar_occurrence_overrides",
        sa.Column("override_item_id", sa.Text, sa.ForeignKey("calendar_events.item_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("series_item_id", sa.Text, sa.ForeignKey("calendar_events.item_id", ondelete="CASCADE"), nullable=False),
        sa.Column("occurrence_date", sa.Text, nullable=False),
        sa.UniqueConstraint("series_item_id", "occurrence_date", name="calendar_occurrence_override_unique"),
    )
    op.create_index("calendar_override_household_source", "calendar_occurrence_overrides",
                    ["household_id", "series_item_id", "occurrence_date"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (38)")


def downgrade():
    op.get_bind().exec_driver_sql("DELETE FROM schema_migrations WHERE version=38")
    op.drop_table("calendar_occurrence_overrides")
