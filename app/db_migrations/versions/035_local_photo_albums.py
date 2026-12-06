"""Add household-scoped local photo albums and wall-display preferences."""
from alembic import op
import sqlalchemy as sa

revision = "035_local_photo_albums"
down_revision = "034_wall_display_preferences"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "photos",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("album", sa.Text, nullable=False),
        sa.Column("caption", sa.Text, nullable=False, server_default=""),
        sa.Column("access_scope", sa.Text, nullable=False),
        sa.Column("display_allowed", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("favorite", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("original_name", sa.Text, nullable=False),
        sa.Column("storage_key", sa.Text, nullable=False, unique=True),
        sa.Column("thumbnail_key", sa.Text, nullable=False, unique=True),
        sa.Column("content_type", sa.Text, nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("sha256", sa.Text, nullable=False),
        sa.Column("thumbnail_size_bytes", sa.Integer, nullable=False),
        sa.Column("thumbnail_sha256", sa.Text, nullable=False),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("archived_at", sa.Text),
        sa.CheckConstraint("access_scope IN ('adults','household')"),
        sa.CheckConstraint("display_allowed=0 OR access_scope='household'"),
        sa.CheckConstraint("favorite IN (0,1) AND display_allowed IN (0,1)"),
        sa.CheckConstraint("content_type IN ('image/png','image/jpeg','image/webp')"),
        sa.CheckConstraint("size_bytes BETWEEN 1 AND 10485760"),
        sa.CheckConstraint("thumbnail_size_bytes BETWEEN 1 AND 262144"),
        sa.CheckConstraint("version > 0"),
    )
    op.create_index("photos_by_household_album", "photos", ["household_id", "album", "archived_at", "created_at"])
    op.create_index("photos_by_display", "photos", ["household_id", "display_allowed", "access_scope", "archived_at"])
    op.create_table(
        "photo_preferences",
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("interval_seconds", sa.Integer, nullable=False, server_default="10"),
        sa.Column("playback_order", sa.Text, nullable=False, server_default="sequential"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("interval_seconds BETWEEN 5 AND 300"),
        sa.CheckConstraint("playback_order IN ('sequential','random')"),
        sa.CheckConstraint("version > 0"),
    )
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (35)")
