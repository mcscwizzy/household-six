"""Add optional per-member announcement audiences."""
from alembic import op
import sqlalchemy as sa

revision = "026_targeted_announcements"
down_revision = "025_recipe_library"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "announcement_targets",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("announcement_id", sa.Text, sa.ForeignKey("items.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("member_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_index("announcement_targets_member", "announcement_targets", ["household_id", "member_id"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (26)")
