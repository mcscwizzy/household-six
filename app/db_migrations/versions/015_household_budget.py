"""Add the adult-only manual household budget and exact-cent records."""
from alembic import op
import sqlalchemy as sa

revision = "015_household_budget"
down_revision = "014_property_care"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "budget_income",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("month", sa.Text, nullable=False),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("recorded_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("amount_cents BETWEEN 1 AND 999999999"),
    )
    op.create_index("budget_income_by_month", "budget_income", ["household_id", "month", "created_at"])
    op.create_table(
        "budget_bills",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("due_on", sa.Text, nullable=False),
        sa.Column("frequency", sa.Text, nullable=False),
        sa.Column("active", sa.Integer, nullable=False, server_default="1"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.CheckConstraint("amount_cents BETWEEN 1 AND 999999999"),
        sa.CheckConstraint("frequency IN ('once','monthly','yearly')"),
    )
    op.create_index("budget_bills_due", "budget_bills", ["household_id", "active", "due_on"])
    op.create_table(
        "budget_bill_payments",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("bill_id", sa.Text, sa.ForeignKey("budget_bills.id", ondelete="CASCADE"), nullable=False),
        sa.Column("due_on", sa.Text, nullable=False),
        sa.Column("paid_on", sa.Text, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("mutation_id", sa.Text, nullable=False),
        sa.Column("recorded_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("amount_cents BETWEEN 1 AND 999999999"),
    )
    op.create_index("budget_bill_payment_mutation", "budget_bill_payments", ["household_id", "mutation_id"], unique=True)
    op.create_index("budget_bill_payment_month", "budget_bill_payments", ["household_id", "paid_on", "bill_id"])
    op.create_table(
        "budget_expenses",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expense_on", sa.Text, nullable=False),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("mutation_id", sa.Text, nullable=False),
        sa.Column("recorded_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.Text, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("amount_cents BETWEEN 1 AND 999999999"),
    )
    op.create_index("budget_expense_mutation", "budget_expenses", ["household_id", "mutation_id"], unique=True)
    op.create_index("budget_expense_by_month", "budget_expenses", ["household_id", "expense_on", "category"])
    op.create_table(
        "budget_targets",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("month", sa.Text, nullable=False),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("active", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.CheckConstraint("amount_cents BETWEEN 1 AND 999999999"),
        sa.UniqueConstraint("household_id", "month", "category", name="budget_target_category_unique"),
    )
    op.create_index("budget_targets_by_month", "budget_targets", ["household_id", "month", "active"])
    op.create_table(
        "budget_goals",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("household_id", sa.Text, sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("target_cents", sa.Integer, nullable=False),
        sa.Column("saved_cents", sa.Integer, nullable=False, server_default="0"),
        sa.Column("target_date", sa.Text),
        sa.Column("notes", sa.Text, nullable=False, server_default=""),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("active", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_by", sa.Text, sa.ForeignKey("users.id"), nullable=False),
        sa.CheckConstraint("target_cents BETWEEN 1 AND 999999999"),
        sa.CheckConstraint("saved_cents BETWEEN 0 AND 999999999"),
    )
    op.create_index("budget_goals_by_household", "budget_goals", ["household_id", "active", "target_date"])
    op.get_bind().exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (15)")
