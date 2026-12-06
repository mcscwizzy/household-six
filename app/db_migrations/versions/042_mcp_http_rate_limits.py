"""Add bounded hashed request counters for the optional HTTP MCP endpoint."""
from alembic import op
import sqlalchemy as sa

revision = "042_mcp_http_rate_limits"
down_revision = "041_supported_photo_videos"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mcp_http_rate_limits",
        sa.Column("bucket_hash", sa.String(length=64), primary_key=True),
        sa.Column("window_started", sa.Float(), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("request_count > 0", name="ck_mcp_http_rate_limits_request_count"),
    )
    op.create_index("mcp_http_rate_limits_window", "mcp_http_rate_limits", ["window_started"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (42)")


def downgrade():
    op.drop_index("mcp_http_rate_limits_window", table_name="mcp_http_rate_limits")
    op.drop_table("mcp_http_rate_limits")
    op.get_bind().exec_driver_sql("DELETE FROM schema_migrations WHERE version=42")
