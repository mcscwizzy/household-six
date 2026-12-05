"""Mark planned meal slots as leftovers without rewriting existing meals."""
from alembic import op
import sqlalchemy as sa


revision = "048_meal_leftovers"
down_revision = "047_oauth_calendar_providers"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("meal_slots", sa.Column(
        "leftover", sa.Integer, nullable=False, server_default="0",
    ))
    op.get_bind().exec_driver_sql("""CREATE TRIGGER meal_slot_leftover_insert
        BEFORE INSERT ON meal_slots WHEN NEW.leftover NOT IN (0,1)
        BEGIN SELECT RAISE(ABORT,'invalid meal leftover state'); END""")
    op.get_bind().exec_driver_sql("""CREATE TRIGGER meal_slot_leftover_update
        BEFORE UPDATE OF leftover ON meal_slots WHEN NEW.leftover NOT IN (0,1)
        BEGIN SELECT RAISE(ABORT,'invalid meal leftover state'); END""")
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (48)")


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT 1 FROM meal_slots WHERE leftover=1 LIMIT 1").first():
        raise RuntimeError("Cannot remove meal leftovers while leftover meal records exist.")
    connection.exec_driver_sql("DELETE FROM schema_migrations WHERE version=48")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS meal_slot_leftover_insert")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS meal_slot_leftover_update")
    connection.exec_driver_sql("ALTER TABLE meal_slots DROP COLUMN leftover")
