"""Add recipe tags and member-specific favorites."""
from alembic import op
import sqlalchemy as sa

revision = "025_recipe_library"
down_revision = "024_chore_routine_order"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recipe_tags",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("recipe_id", sa.Text, sa.ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tag", sa.Text, primary_key=True),
        sa.CheckConstraint("length(tag) BETWEEN 1 AND 32"),
    )
    op.create_table(
        "recipe_favorites",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("recipe_id", sa.Text, sa.ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("member_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("favorite", sa.Integer, nullable=False, server_default="0"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("favorite IN (0,1)"),
        sa.CheckConstraint("version > 0"),
    )
    op.create_index("recipe_favorites_member", "recipe_favorites", ["household_id", "member_id", "favorite"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (25)")
