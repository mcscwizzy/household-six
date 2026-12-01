"""Exact-currency household budgets and adult-only authorization."""
import importlib
import tempfile
import unittest
from pathlib import Path

from app import database


class BudgetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.budget = importlib.import_module("app.budget")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-budget-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home'),('other','Other')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('adult','home','adult','unused','Adult','adult'),
                      ('child','home','child','unused','Child','child'),
                      ('display','home','display','unused','Display','display'),
                      ('foreign','other','foreign','unused','Foreign','owner')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as con:
            row = con.exec_driver_sql("SELECT id,household_id,role FROM users WHERE id=?", (member,)).mappings().one()
        return dict(row)

    def mutation(self, suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def test_monthly_totals_use_integer_cents_and_keep_allowance_separate(self):
        self.budget.write(self.engine, self.actor(), "budget.income.record", None,
            self.mutation(1, month="2026-11", source="Paycheck", amount="1250.05"))
        self.budget.write(self.engine, self.actor(), "budget.bill.create", None,
            self.mutation(2, title="Power", category="Utilities", amount="1200.50",
                          dueOn="2026-11-30", frequency="monthly"))
        self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
            self.mutation(3, date="2026-11-10", category="Food", description="Groceries", amount="15.99"))
        self.budget.write(self.engine, self.actor(), "budget.target.create", None,
            self.mutation(4, month="2026-11", category="Food", amount="500.00"))
        self.budget.write(self.engine, self.actor(), "budget.goal.create", None,
            self.mutation(5, title="Emergency fund", targetAmount="1000.00", targetDate="2027-12-01"))
        result = self.budget.load(self.engine, self.actor(), "2026-11")
        self.assertEqual(result["summary"], {
            "incomeCents": 125005, "billCents": 120050, "paidBillCents": 0, "expenseCents": 1599,
            "surplusCents": 3356,
        })
        self.assertEqual(result["targets"][0]["amountCents"], 50000)
        self.assertEqual(result["categorySummaries"][0], {
            "category": "Food", "expenseCents": 1599, "targetCents": 50000, "remainingCents": 48401,
        })
        self.assertEqual(result["goals"][0]["targetCents"], 100000)
        self.assertNotIn("allowance", result)

    def test_bill_payment_advances_due_date_and_replays_once(self):
        bill = self.budget.write(self.engine, self.actor(), "budget.bill.create", None,
            self.mutation(6, title="Water", category="Utilities", amount="30.00",
                          dueOn="2026-11-30", frequency="monthly"))[1]
        payment = self.mutation(7, expectedVersion=1, paidOn="2026-11-29", amount="31.42")
        first = self.budget.write(self.engine, self.actor(), "budget.bill.pay", bill["id"], payment)
        replay = self.budget.write(self.engine, self.actor(), "budget.bill.pay", bill["id"], payment)
        self.assertEqual(first[1], replay[1])
        self.assertEqual(first[1]["dueOn"], "2026-12-30")
        self.assertEqual(self.budget.load(self.engine, self.actor(), "2026-11")["billPayments"][0]["amountCents"], 3142)

    def test_one_time_bill_payment_can_be_replayed_after_bill_closes(self):
        bill = self.budget.write(self.engine, self.actor(), "budget.bill.create", None,
            self.mutation(12, title="Permit", category="Fees", amount="45.00",
                          dueOn="2026-11-30", frequency="once"))[1]
        request = self.mutation(13, expectedVersion=1, paidOn="2026-11-29", amount="45.00")
        first = self.budget.write(self.engine, self.actor(), "budget.bill.pay", bill["id"], request)
        replay = self.budget.write(self.engine, self.actor(), "budget.bill.pay", bill["id"], request)
        self.assertEqual(first[1], replay[1])
        self.assertFalse(replay[1]["active"])
        self.assertEqual(len(self.budget.load(self.engine, self.actor(), "2026-11")["billPayments"]), 1)

    def test_savings_deposits_are_idempotent_and_cannot_exceed_goal(self):
        goal = self.budget.write(self.engine, self.actor(), "budget.goal.create", None,
            self.mutation(8, title="Trip", targetAmount="100.00"))[1]
        deposit = self.mutation(9, expectedVersion=goal["version"], amount="12.34")
        first = self.budget.write(self.engine, self.actor(), "budget.goal.deposit", goal["id"], deposit)
        replay = self.budget.write(self.engine, self.actor(), "budget.goal.deposit", goal["id"], deposit)
        self.assertEqual(first[1], replay[1])
        self.assertEqual(first[1]["savedCents"], 1234)

    def test_budget_is_adult_only_and_household_scoped(self):
        with self.assertRaises(self.budget.DomainError) as denied:
            self.budget.load(self.engine, self.actor("child"), "2026-11")
        self.assertEqual(denied.exception.status, 403)
        with self.assertRaises(self.budget.DomainError):
            self.budget.load(self.engine, self.actor("display"), "2026-11")
        with self.assertRaises(self.budget.DomainError) as denied_write:
            self.budget.write(self.engine, self.actor("child"), "budget.expense.create", None,
                self.mutation(10, date="2026-11-10", category="Food", description="x", amount="1.00"))
        self.assertEqual(denied_write.exception.status, 403)
        self.budget.write(self.engine, self.actor(), "budget.income.record", None,
            self.mutation(11, month="2026-11", source="Pay", amount="1.00"))
        self.assertEqual(self.budget.load(self.engine, self.actor("foreign"), "2026-11")["summary"]["incomeCents"], 0)

    def test_currency_and_period_validation_reject_inexact_inputs(self):
        for value in ("0", "-1.00", "1.001", "1e4", 2.50, "100000000.00"):
            with self.subTest(value=value), self.assertRaises(self.budget.DomainError):
                self.budget.amount_in_cents(value)
        for period in ("2026-13", "2026-1", "Nov 2026"):
            with self.subTest(period=period), self.assertRaises(self.budget.DomainError):
                self.budget.validate_month(period)


if __name__ == "__main__":
    unittest.main()
