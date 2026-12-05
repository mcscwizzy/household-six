"""Add local document metadata, access scopes and parent-record links."""
from alembic import op
import sqlalchemy as sa

revision = "018_documents"
down_revision = "017_emergency_records"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "documents",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("access_scope", sa.Text, nullable=False),
        sa.Column("original_name", sa.Text, nullable=False),
        sa.Column("storage_key", sa.Text, nullable=False),
        sa.Column("content_type", sa.Text, nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("sha256", sa.Text, nullable=False),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("archived_at", sa.Text),
        sa.CheckConstraint("category IN ('identity','insurance','medical','home','vehicle','school','other')"),
        sa.CheckConstraint("access_scope IN ('adults','household')"),
        sa.CheckConstraint("content_type IN ('application/pdf','image/png','image/jpeg','image/webp')"),
        sa.CheckConstraint("size_bytes BETWEEN 1 AND 10485760"),
        sa.UniqueConstraint("storage_key", name="document_storage_key_unique"),
    )
    op.create_index("documents_by_household", "documents", ["household_id", "archived_at", "category", "created_at"])
    op.create_index("documents_by_visibility", "documents", ["household_id", "access_scope", "archived_at"])
    op.create_table(
        "document_links",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", sa.Text, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_type", sa.Text, nullable=False),
        sa.Column("target_id", sa.Text, nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("target_type IN ('event','maintenance','vehicle')"),
        sa.UniqueConstraint("household_id", "document_id", "target_type", "target_id", name="document_link_target_unique"),
    )
    op.create_index("document_links_by_target", "document_links", ["household_id", "target_type", "target_id"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (18)")
