"""Add adult-only household emergency information."""
from alembic import op
import sqlalchemy as sa

revision = "017_emergency_records"
down_revision = "016_devotional_prayer"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "emergency_records",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("details", sa.Text, nullable=False, server_default=""),
        sa.Column("contact_name", sa.Text, nullable=False, server_default=""),
        sa.Column("relationship", sa.Text, nullable=False, server_default=""),
        sa.Column("phone", sa.Text, nullable=False, server_default=""),
        sa.Column("address", sa.Text, nullable=False, server_default=""),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("archived_at", sa.Text),
        sa.CheckConstraint("category IN ('emergency_contact','trusted_contact','utility','procedure','medical')"),
    )
    op.create_index("emergency_records_active", "emergency_records", ["household_id", "category", "archived_at", "title"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (17)")
