"""Add versioned edits and soft-archive state to budget entries."""
from alembic import op
import sqlalchemy as sa

revision = "045_budget_record_management"
down_revision = "044_dashboard_section_order"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("budget_income", "budget_expenses"):
        op.add_column(table, sa.Column("version", sa.Integer, nullable=False, server_default="1"))
        op.add_column(table, sa.Column("active", sa.Integer, nullable=False, server_default="1"))
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (45)")


def downgrade():
    op.drop_column("budget_expenses", "active")
    op.drop_column("budget_expenses", "version")
    op.drop_column("budget_income", "active")
    op.drop_column("budget_income", "version")
    op.get_bind().exec_driver_sql("DELETE FROM schema_migrations WHERE version=45")
