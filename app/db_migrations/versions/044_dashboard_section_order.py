"""Store a versioned per-member Today section order."""
from alembic import op
import sqlalchemy as sa

revision = "044_dashboard_section_order"
down_revision = "043_calendar_subscriptions"
branch_labels = None
depends_on = None

_DEFAULT_ORDER = '["appointments","upcoming","meals","chores","overdue","unscheduled","maintenance","vehicles","shopping","rewards"]'


def upgrade():
    op.add_column(
        "dashboard_preferences",
        sa.Column("section_order", sa.Text, nullable=False, server_default=_DEFAULT_ORDER),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (44)")


def downgrade():
    op.drop_column("dashboard_preferences", "section_order")
    op.get_bind().exec_driver_sql("DELETE FROM schema_migrations WHERE version=44")
