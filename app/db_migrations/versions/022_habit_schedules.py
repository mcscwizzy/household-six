"""Add configurable weekday schedules to habits."""
from alembic import op
import sqlalchemy as sa

revision = "022_habit_schedules"
down_revision = "021_chore_checklists"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("habits", sa.Column("frequency", sa.Text, nullable=False, server_default="daily"))
    op.add_column("habits", sa.Column("weekdays", sa.Text, nullable=False,
                                      server_default="0,1,2,3,4,5,6"))
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (22)")
