"""Add optional household-local barcode metadata to inventory stock."""
from alembic import op
import sqlalchemy as sa

revision = "027_inventory_barcodes"
down_revision = "026_targeted_announcements"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("inventory_stock", sa.Column("barcode", sa.Text))
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (27)")
