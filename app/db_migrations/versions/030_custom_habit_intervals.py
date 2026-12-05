"""Store interval and anchor-date options for custom habit schedules."""
from alembic import op
import sqlalchemy as sa

revision = "030_custom_habit_intervals"
down_revision = "029_persistent_auth_rate_limits"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("habits", sa.Column("interval_days", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("habits", sa.Column("start_date", sa.Text()))
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (30)")
