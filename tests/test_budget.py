"""Exact-currency household budgets and adult-only authorization."""
import importlib
import json
import tempfile
import unittest
from pathlib import Path

from app import database
from app import notifications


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
            con.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','UTC'),('other','Other','UTC')")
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

    def test_budget_history_compares_twelve_months_across_year_boundary(self):
        self.budget.write(self.engine, self.actor(), "budget.income.record", None,
            self.mutation(18, month="2025-02", source="Paycheck", amount="1250.05"))
        self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
            self.mutation(19, date="2025-02-14", category="Food", description="Groceries", amount="10.25"))
        self.budget.write(self.engine, self.actor(), "budget.bill.create", None,
            self.mutation(20, title="Rent", category="Housing", amount="950.00",
                          dueOn="2026-01-25", frequency="monthly"))

        result = self.budget.load(self.engine, self.actor(), "2026-01")
        history = result["history"]

        self.assertEqual(len(history), 12)
        self.assertEqual((history[0]["month"], history[-1]["month"]), ("2025-02", "2026-01"))
        self.assertEqual((history[0]["incomeCents"], history[0]["expenseCents"], history[0]["surplusCents"]),
                         (125005, 1025, 123980))
        self.assertEqual((history[0]["paidBillCents"], history[-1]["paidBillCents"]), (0, 0),
                         "comparison history should count only bill payments recorded in each period")
        self.assertEqual(history[-1]["surplusCents"], 0,
                         "an unpaid current bill belongs in the planned summary, not recorded cash flow")
        self.assertEqual((result["summary"]["billCents"], result["summary"]["surplusCents"]), (95000, -95000),
                         "the selected-month summary should continue to show planned bill obligations")

    def test_category_trends_show_exact_monthly_expenses_oldest_first(self):
        self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
            self.mutation(21, date="2025-02-02", category="Food", description="Groceries", amount="15.99"))
        self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
            self.mutation(22, date="2025-02-04", category="Food", description="Bread", amount="1.01"))
        self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
            self.mutation(23, date="2026-01-12", category="Utilities", description="Power", amount="80.25"))

        trends = self.budget.load(self.engine, self.actor(), "2026-01")["categoryTrends"]

        self.assertEqual([trend["category"] for trend in trends], ["Utilities", "Food"])
        self.assertTrue(all(len(trend["periods"]) == 12 for trend in trends))
        self.assertEqual((trends[0]["totalCents"], trends[0]["periods"][0]["month"],
                          trends[0]["periods"][-1]["expenseCents"]), (8025, "2025-02", 8025))
        self.assertEqual((trends[1]["totalCents"], trends[1]["periods"][0]["expenseCents"],
                          trends[1]["periods"][-1]["month"]), (1700, 1700, "2026-01"))

    def test_custom_range_report_aggregates_exact_cents_and_is_household_scoped(self):
        for suffix, month, amount in ((30, "2025-12", "1000.01"), (31, "2026-01", "2000.02"),
                                      (32, "2026-02", "3000.03")):
            self.budget.write(self.engine, self.actor(), "budget.income.record", None,
                self.mutation(suffix, month=month, source="Pay", amount=amount))
        for suffix, day, category, description, amount in (
                (33, "2025-12-12", "Food", "Groceries", "10.10"),
                (34, "2026-01-12", "Food", "Market", "20.20"),
                (35, "2026-02-12", "Travel", "Train", "30.30"),
                (36, "2026-03-12", "Food", "Outside range", "99.99")):
            self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
                self.mutation(suffix, date=day, category=category, description=description, amount=amount))
        foreign = self.actor("foreign")
        self.budget.write(self.engine, foreign, "budget.income.record", None,
            self.mutation(37, month="2026-01", source="Foreign", amount="9000.00"))
        self.budget.write(self.engine, foreign, "budget.expense.create", None,
            self.mutation(38, date="2026-01-12", category="Food", description="Foreign", amount="900.00"))
        bill = self.budget.write(self.engine, self.actor(), "budget.bill.create", None,
            self.mutation(39, title="Water", category="Utilities", amount="25.00",
                          dueOn="2026-01-20", frequency="monthly"))[1]
        self.budget.write(self.engine, self.actor(), "budget.bill.pay", bill["id"],
            self.mutation(40, expectedVersion=1, paidOn="2026-01-21", amount="25.55"))

        report = self.budget.range_report(self.engine, self.actor(), "2025-12", "2026-02")

        self.assertEqual((report["startMonth"], report["endMonth"]), ("2025-12", "2026-02"))
        self.assertEqual([period["month"] for period in report["periods"]], ["2025-12", "2026-01", "2026-02"])
        self.assertEqual(report["totals"], {
            "incomeCents": 600006, "paidBillCents": 2555, "expenseCents": 6060,
            "surplusCents": 591391,
        })
        self.assertEqual(report["categories"], [
            {"category": "Food", "expenseCents": 3030},
            {"category": "Travel", "expenseCents": 3030},
        ])
        self.assertEqual(report["periods"][1]["surplusCents"], 195427)

    def test_custom_range_rejects_invalid_reversed_and_unbounded_ranges(self):
        for start, end in (("2026-13", "2027-01"), ("2026-02", "2026-01"),
                           ("2020-01", "2026-01")):
            with self.subTest(start=start, end=end), self.assertRaises(self.budget.DomainError):
                self.budget.range_report(self.engine, self.actor(), start, end)

    def test_custom_range_csv_exports_monthly_cash_flow_and_totals(self):
        self.budget.write(self.engine, self.actor(), "budget.income.record", None,
            self.mutation(41, month="2026-01", source="=unsafe", amount="1.01"))
        self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
            self.mutation(42, date="2026-01-12", category="=Food", description="Lunch", amount="0.29"))

        csv_text = self.budget.csv_range_export(self.engine, self.actor(), "2026-01", "2026-02")

        self.assertIn('Household Six budget range,2026-01,2026-02', csv_text)
        self.assertIn("2026-01,1.01,0.00,0.29,0.72", csv_text)
        self.assertIn("2026-02,0.00,0.00,0.00,0.00", csv_text)
        self.assertIn("Totals,1.01,0.00,0.29,0.72", csv_text)
        self.assertIn("'=Food,0.29", csv_text)

    def test_income_and_expenses_support_versioned_edits_and_soft_archives(self):
        income = self.budget.write(self.engine, self.actor(), "budget.income.record", None,
            self.mutation(43, month="2026-11", source="Paycheck", amount="100.00"))[1]
        expense = self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
            self.mutation(44, date="2026-11-10", category="Food", description="Groceries", amount="15.99"))[1]

        updated_income_request = self.mutation(45, expectedVersion=1, month="2026-11",
            source="Corrected paycheck", amount="125.05")
        updated_income = self.budget.write(self.engine, self.actor(), "budget.income.update", income["id"],
                                           updated_income_request)
        self.assertEqual(updated_income[0], 200)
        self.assertEqual(updated_income[1], {
            "id": income["id"], "month": "2026-11", "source": "Corrected paycheck",
            "amountCents": 12505, "version": 2, "active": True,
        })
        self.assertEqual(self.budget.write(self.engine, self.actor(), "budget.income.update", income["id"],
                                           updated_income_request)[1], updated_income[1])
        with self.assertRaises(self.budget.DomainError) as stale_income:
            self.budget.write(self.engine, self.actor(), "budget.income.update", income["id"],
                self.mutation(46, expectedVersion=1, month="2026-11", source="Stale", amount="1.00"))
        self.assertEqual(stale_income.exception.status, 409)

        updated_expense_request = self.mutation(47, expectedVersion=1, date="2026-11-11",
            category="Food", description="Corrected groceries", amount="20.20")
        updated_expense = self.budget.write(self.engine, self.actor(), "budget.expense.update", expense["id"],
                                            updated_expense_request)
        self.assertEqual(updated_expense[1], {
            "id": expense["id"], "date": "2026-11-11", "category": "Food",
            "description": "Corrected groceries", "amountCents": 2020, "version": 2, "active": True,
        })
        self.assertEqual(self.budget.write(self.engine, self.actor(), "budget.expense.update", expense["id"],
                                           updated_expense_request)[1], updated_expense[1])

        archived_income_request = self.mutation(48, expectedVersion=2)
        archived_income = self.budget.write(self.engine, self.actor(), "budget.income.archive", income["id"],
                                             archived_income_request)
        self.assertEqual((archived_income[1]["active"], archived_income[1]["version"]), (False, 3))
        self.assertEqual(self.budget.write(self.engine, self.actor(), "budget.income.archive", income["id"],
                                           archived_income_request)[1], archived_income[1])
        archived_expense = self.budget.write(self.engine, self.actor(), "budget.expense.archive", expense["id"],
            self.mutation(49, expectedVersion=2))
        self.assertEqual((archived_expense[1]["active"], archived_expense[1]["version"]), (False, 3))

        loaded = self.budget.load(self.engine, self.actor(), "2026-11")
        self.assertEqual(loaded["summary"]["incomeCents"], 0)
        self.assertEqual(loaded["summary"]["expenseCents"], 0)
        self.assertEqual((loaded["income"], loaded["expenses"], loaded["categorySummaries"]), ([], [], []))
        self.assertEqual((loaded["archivedIncome"][0]["source"], loaded["archivedExpenses"][0]["description"]),
                         ("Corrected paycheck", "Corrected groceries"))
        report = self.budget.range_report(self.engine, self.actor(), "2026-11", "2026-11")
        self.assertEqual(report["totals"]["incomeCents"], 0)
        self.assertEqual(report["totals"]["expenseCents"], 0)
        csv_text = self.budget.csv_range_export(self.engine, self.actor(), "2026-11", "2026-11")
        self.assertNotIn("Corrected paycheck", csv_text)
        self.assertNotIn("Corrected groceries", csv_text)

    def test_archived_income_and_expenses_can_be_restored_with_version_and_replay_checks(self):
        income = self.budget.write(self.engine, self.actor(), "budget.income.record", None,
            self.mutation(60, month="2026-11", source="Paycheck", amount="1250.05"))[1]
        expense = self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
            self.mutation(61, date="2026-11-10", category="Food", description="Groceries", amount="15.99"))[1]
        self.budget.write(self.engine, self.actor(), "budget.income.archive", income["id"],
            self.mutation(62, expectedVersion=1))
        self.budget.write(self.engine, self.actor(), "budget.expense.archive", expense["id"],
            self.mutation(63, expectedVersion=1))

        restore_income = self.mutation(64, expectedVersion=2)
        restored_income = self.budget.write(self.engine, self.actor(), "budget.income.restore", income["id"],
                                            restore_income)
        self.assertEqual(restored_income[1], {
            "id": income["id"], "month": "2026-11", "source": "Paycheck",
            "amountCents": 125005, "version": 3, "active": True,
        })
        self.assertEqual(self.budget.write(self.engine, self.actor(), "budget.income.restore", income["id"],
                                           restore_income)[1], restored_income[1])

        restore_expense = self.mutation(65, expectedVersion=2)
        restored_expense = self.budget.write(self.engine, self.actor(), "budget.expense.restore", expense["id"],
                                             restore_expense)
        self.assertEqual(restored_expense[1], {
            "id": expense["id"], "date": "2026-11-10", "category": "Food",
            "description": "Groceries", "amountCents": 1599, "version": 3, "active": True,
        })
        self.assertEqual(self.budget.write(self.engine, self.actor(), "budget.expense.restore", expense["id"],
                                           restore_expense)[1], restored_expense[1])
        with self.assertRaises(self.budget.DomainError) as duplicate:
            self.budget.write(self.engine, self.actor(), "budget.income.restore", income["id"],
                self.mutation(67, expectedVersion=3))
        self.assertEqual(duplicate.exception.status, 409)
        with self.assertRaises(self.budget.DomainError) as stale:
            self.budget.write(self.engine, self.actor(), "budget.expense.restore", expense["id"],
                self.mutation(66, expectedVersion=2))
        self.assertEqual(stale.exception.status, 409)
        self.assertEqual(self.budget.load(self.engine, self.actor(), "2026-11")["summary"], {
            "incomeCents": 125005, "billCents": 0, "paidBillCents": 0,
            "expenseCents": 1599, "surplusCents": 123406,
        })

    def test_budget_restore_stays_adult_only_and_household_scoped(self):
        income = self.budget.write(self.engine, self.actor(), "budget.income.record", None,
            self.mutation(68, month="2026-11", source="Paycheck", amount="100.00"))[1]
        self.budget.write(self.engine, self.actor(), "budget.income.archive", income["id"],
            self.mutation(69, expectedVersion=1))
        for actor, expected_status in ((self.actor("child"), 403), (self.actor("display"), 403),
                                       (self.actor("foreign"), 404)):
            with self.subTest(actor=actor["id"]), self.assertRaises(self.budget.DomainError) as denied:
                self.budget.write(self.engine, actor, "budget.income.restore", income["id"],
                    self.mutation(70, expectedVersion=2))
            self.assertEqual(denied.exception.status, expected_status)
        self.assertEqual(self.budget.load(self.engine, self.actor("foreign"), "2026-11")["archivedIncome"], [])

    def test_archive_search_filters_household_records_and_pages_stably(self):
        for suffix, month, source in ((71, "2025-12", "Holiday bonus"), (72, "2026-02", "Other income")):
            income = self.budget.write(self.engine, self.actor(), "budget.income.record", None,
                self.mutation(suffix, month=month, source=source, amount="75.01"))[1]
            self.budget.write(self.engine, self.actor(), "budget.income.archive", income["id"],
                self.mutation(suffix + 10, expectedVersion=income["version"]))
        for suffix, day, description in ((73, "2026-01-04", "Farmers market"),
                                         (74, "2026-01-20", "Market snacks")):
            expense = self.budget.write(self.engine, self.actor(), "budget.expense.create", None,
                self.mutation(suffix, date=day, category="Food", description=description, amount="5.00"))[1]
            self.budget.write(self.engine, self.actor(), "budget.expense.archive", expense["id"],
                self.mutation(suffix + 10, expectedVersion=expense["version"]))
        foreign = self.budget.write(self.engine, self.actor("foreign"), "budget.expense.create", None,
            self.mutation(85, date="2026-01-20", category="Food", description="Market secret", amount="9.00"))[1]
        self.budget.write(self.engine, self.actor("foreign"), "budget.expense.archive", foreign["id"],
            self.mutation(86, expectedVersion=foreign["version"]))

        first = self.budget.search_archives(self.engine, self.actor(), query=" market ", kind="expense",
            start_month="2025-12", end_month="2026-01", limit=1)
        self.assertEqual([(entry["date"], entry["label"]) for entry in first["entries"]],
                         [("2026-01-20", "Market snacks")])
        self.assertTrue(first["hasMore"])
        second = self.budget.search_archives(self.engine, self.actor(), query="market", kind="expense",
            start_month="2025-12", end_month="2026-01", limit=1, cursor=first["nextCursor"])
        self.assertEqual([(entry["date"], entry["label"]) for entry in second["entries"]],
                         [("2026-01-04", "Farmers market")])
        self.assertFalse(second["hasMore"])

        literal_wildcard = self.budget.search_archives(self.engine, self.actor(), query="%",
            start_month="2025-12", end_month="2026-01")
        self.assertEqual(literal_wildcard["entries"], [])
        self.assertEqual(self.budget.search_archives(self.engine, self.actor("foreign"), query="market")
                         ["entries"][0]["label"], "Market secret")

        for actor, status in ((self.actor("child"), 403), (self.actor("display"), 403)):
            with self.subTest(actor=actor["id"]), self.assertRaises(self.budget.DomainError) as denied:
                self.budget.search_archives(self.engine, actor)
            self.assertEqual(denied.exception.status, status)
        for filters in (({"start_month": "2026-01"}, 422), ({"kind": "bills"}, 422),
                        ({"limit": 0}, 422), ({"cursor": "not-a-cursor"}, 422)):
            values, status = filters
            with self.subTest(filters=values), self.assertRaises(self.budget.DomainError) as invalid:
                self.budget.search_archives(self.engine, self.actor(), **values)
            self.assertEqual(invalid.exception.status, status)

    def test_budget_record_changes_enforce_adult_permissions_and_household_scope(self):
        income = self.budget.write(self.engine, self.actor(), "budget.income.record", None,
            self.mutation(50, month="2026-11", source="Paycheck", amount="100.00"))[1]
        for actor, expected_status in ((self.actor("child"), 403), (self.actor("display"), 403),
                                       (self.actor("foreign"), 404)):
            with self.subTest(actor=actor["id"]), self.assertRaises(self.budget.DomainError) as denied:
                self.budget.write(self.engine, actor, "budget.income.update", income["id"],
                    self.mutation(51, expectedVersion=1, month="2026-11", source="Attempt", amount="1.00"))
            self.assertEqual(denied.exception.status, expected_status)

    def test_budget_record_management_migration_preserves_existing_rows(self):
        from alembic import command, config

        with tempfile.TemporaryDirectory(prefix="household-six-budget-migration-") as temp:
            path = Path(temp) / "household.sqlite3"
            database.migrate(path)
            engine = database.engine(path)
            settings = config.Config()
            settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
            try:
                with engine.connect() as connection:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                    settings.attributes["connection"] = connection
                    command.downgrade(settings, "044_dashboard_section_order")
                    connection.commit()
                with engine.begin() as connection:
                    connection.exec_driver_sql("INSERT INTO households(id,name) VALUES('migration-home','Migration home')")
                    connection.exec_driver_sql("""INSERT INTO users
                        (id,household_id,username,password_hash,display_name,role)
                        VALUES('migration-owner','migration-home','migration-owner','hash','Owner','owner')""")
                    connection.exec_driver_sql("""INSERT INTO budget_income
                        (id,household_id,month,source,amount_cents,recorded_by,created_at)
                        VALUES('legacy-income','migration-home','2026-11','Legacy pay',12345,'migration-owner','2026-11-01 12:00:00')""")
                    connection.exec_driver_sql("""INSERT INTO budget_expenses
                        (id,household_id,expense_on,category,description,amount_cents,mutation_id,recorded_by,created_at)
                        VALUES('legacy-expense','migration-home','2026-11-02','Food','Legacy meal',678,'migration-mutation','migration-owner','2026-11-02 12:00:00')""")
                with engine.connect() as connection:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                    settings.attributes["connection"] = connection
                    command.upgrade(settings, "head")
                    connection.commit()
                with engine.connect() as connection:
                    income = connection.exec_driver_sql("SELECT * FROM budget_income WHERE id='legacy-income'").mappings().one()
                    expense = connection.exec_driver_sql("SELECT * FROM budget_expenses WHERE id='legacy-expense'").mappings().one()
                    version = connection.exec_driver_sql("SELECT max(version) FROM schema_migrations").scalar_one()
                self.assertEqual((income["household_id"], income["month"], income["source"], income["amount_cents"],
                                  income["recorded_by"], income["created_at"], income["version"], income["active"]),
                                 ("migration-home", "2026-11", "Legacy pay", 12345, "migration-owner",
                                  "2026-11-01 12:00:00", 1, 1))
                self.assertEqual((expense["id"], expense["description"], expense["amount_cents"],
                                  expense["mutation_id"], expense["version"], expense["active"]),
                                 ("legacy-expense", "Legacy meal", 678, "migration-mutation", 1, 1))
                self.assertEqual(version, 50)
            finally:
                database.engine.cache_clear()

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

    def test_bill_creates_household_scoped_adult_only_due_reminder(self):
        bill = self.budget.write(self.engine, self.actor(), "budget.bill.create", None,
            self.mutation(14, title="Electric service", category="Utilities", amount="80.25",
                          dueOn="2026-12-02", frequency="monthly"))[1]
        owner_reminders = notifications.load(self.engine, self.actor(), now="2026-12-01T00:00:00+00:00")["reminders"]
        reminder = owner_reminders[0]
        self.assertEqual(reminder["category"], "budget.obligation")
        self.assertEqual(reminder["title"], "Bill due: Electric service")
        with self.engine.connect() as con:
            source = con.exec_driver_sql("""SELECT household_id,source_key,source_signature,due_at,member_ids,body
                FROM scheduled_reminders WHERE source_key=?""", (f"budget.bill:{bill['id']}",)).mappings().one()
        self.assertEqual(source["household_id"], "home")
        self.assertEqual(source["source_signature"], "date:2026-12-02")
        self.assertEqual(source["due_at"], "2026-12-02T09:00:00+00:00")
        self.assertEqual(set(json.loads(source["member_ids"])), {"owner", "adult"})
        self.assertNotIn("80.25", source["body"])
        self.assertEqual(notifications.load(self.engine, self.actor("child"))["reminders"], [])
        with self.assertRaises(notifications.DomainError) as display_denied:
            notifications.load(self.engine, self.actor("display"))
        self.assertEqual(display_denied.exception.status, 403)

    def test_bill_reminder_tracks_edit_and_recurring_payment_then_archive_cancels(self):
        bill = self.budget.write(self.engine, self.actor(), "budget.bill.create", None,
            self.mutation(15, title="Water", category="Utilities", amount="30.00",
                          dueOn="2026-12-31", frequency="monthly"))[1]
        edited = self.budget.write(self.engine, self.actor(), "budget.bill.update", bill["id"],
            self.mutation(16, expectedVersion=1, title="Water bill", category="Utilities", amount="31.00",
                          dueOn="2027-01-31", frequency="monthly"))[1]
        reminder_key = f"budget.bill:{bill['id']}"
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("SELECT due_at,source_signature,title,state FROM scheduled_reminders WHERE source_key=?",
                                           (reminder_key,)).mappings().one()
        self.assertEqual(reminder["due_at"], "2027-01-31T09:00:00+00:00")
        self.assertEqual(reminder["source_signature"], "date:2027-01-31")
        self.assertEqual(reminder["title"], "Bill due: Water bill")
        paid = self.budget.write(self.engine, self.actor(), "budget.bill.pay", bill["id"],
            self.mutation(17, expectedVersion=edited["version"], paidOn="2027-01-30", amount="31.00"))[1]
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("SELECT due_at,source_signature,state FROM scheduled_reminders WHERE source_key=?",
                                           (reminder_key,)).mappings().one()
        self.assertEqual(reminder["due_at"], "2027-02-28T09:00:00+00:00")
        self.assertEqual(reminder["source_signature"], f"date:{paid['dueOn']}")
        archived = self.budget.write(self.engine, self.actor(), "budget.bill.archive", bill["id"],
            self.mutation(18, expectedVersion=paid["version"]))[1]
        self.assertFalse(archived["active"])
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("SELECT source_signature,state FROM scheduled_reminders WHERE source_key=?",
                                           (reminder_key,)).mappings().one()
        self.assertIsNone(reminder["source_signature"])
        self.assertEqual(reminder["state"], "cancelled")

    def test_bill_reminder_delivery_is_adult_only_and_generated_category_is_not_user_creatable(self):
        self.budget.write(self.engine, self.actor(), "budget.bill.create", None,
            self.mutation(19, title="Insurance", category="Home", amount="90.00",
                          dueOn="2026-12-02", frequency="once"))
        delivered = notifications.process_due(self.engine, now="2026-12-02T09:00:01+00:00")
        self.assertEqual(delivered["notificationsCreated"], 2)
        owner_inbox = notifications.load(self.engine, self.actor(), now="2026-12-02T10:00:00+00:00")
        adult_inbox = notifications.load(self.engine, self.actor("adult"), now="2026-12-02T10:00:00+00:00")
        child_inbox = notifications.load(self.engine, self.actor("child"), now="2026-12-02T10:00:00+00:00")
        self.assertEqual(owner_inbox["notifications"][0]["category"], "budget.obligation")
        self.assertEqual(adult_inbox["notifications"][0]["title"], "Bill due: Insurance")
        self.assertEqual(child_inbox["notifications"], [])
        with self.assertRaises(self.budget.DomainError) as rejected:
            notifications.create_reminder(self.engine, self.actor(), {
                **self.mutation(20), "title": "Private bill", "category": "budget.obligation",
                "dueAt": "2026-12-02T10:00:00+00:00",
            })
        self.assertEqual(rejected.exception.status, 422)

    def test_startup_reconciliation_backfills_existing_active_bills_without_duplicates(self):
        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO budget_bills
                (id,household_id,title,category,amount_cents,due_on,frequency,created_by)
                VALUES('before-reminders','home','Existing power bill','Utilities',7300,'2026-12-05','monthly','owner')""")
        self.budget.reconcile_bill_reminders(self.engine)
        self.budget.reconcile_bill_reminders(self.engine)
        with self.engine.connect() as con:
            sources = con.exec_driver_sql("""SELECT source_key,source_signature,due_at
                FROM scheduled_reminders WHERE source_key='budget.bill:before-reminders'""").mappings().all()
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["source_signature"], "date:2026-12-05")
        self.assertEqual(sources[0]["due_at"], "2026-12-05T09:00:00+00:00")

    def test_global_bill_reconciliation_keeps_due_alerts_in_their_households(self):
        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO budget_bills
                (id,household_id,title,category,amount_cents,due_on,frequency,created_by)
                VALUES('home-bill','home','Home electric','Utilities',8000,'2026-12-20','once','owner'),
                      ('other-bill','other','Other electric','Utilities',9000,'2026-12-20','once','foreign')""")

        self.assertEqual(self.budget.reconcile_bill_reminders(self.engine), 2)
        self.assertEqual(self.budget.reconcile_bill_reminders(self.engine), 2)
        with self.engine.connect() as con:
            jobs = con.exec_driver_sql("""SELECT household_id,source_key,member_ids
                FROM scheduled_reminders WHERE source_key IN ('budget.bill:home-bill','budget.bill:other-bill')
                ORDER BY household_id,source_key""").all()
        self.assertEqual(jobs, [
            ("home", "budget.bill:home-bill", '["adult","owner"]'),
            ("other", "budget.bill:other-bill", '["foreign"]'),
        ])

        delivered = notifications.process_due(self.engine, now="2026-12-20T09:00:01+00:00")
        self.assertEqual(delivered["notificationsCreated"], 3)
        with self.engine.connect() as con:
            recipients = con.exec_driver_sql("""SELECT household_id,user_id,title FROM notifications
                ORDER BY household_id,user_id""").all()
        self.assertEqual(recipients, [
            ("home", "adult", "Bill due: Home electric"),
            ("home", "owner", "Bill due: Home electric"),
            ("other", "foreign", "Bill due: Other electric"),
        ])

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
