"""Durable recurring allowance credits are exact and household scoped."""
from datetime import date, timedelta
import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database


class AllowanceScheduleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-allowance-schedules-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','UTC'),('other','Other','UTC')")
            connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('child','home','child','unused','Child','child'),
                      ('disabled','home','disabled','unused','Disabled','child'),
                      ('foreign','other','foreign','unused','Foreign','owner')""")
        self.allowance = importlib.import_module("app.allowance")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as connection:
            record = dict(connection.exec_driver_sql(
                "SELECT id,household_id,role,disabled_at FROM users WHERE id=?", (member,),
            ).mappings().one())
            household = connection.exec_driver_sql(
                "SELECT timezone FROM households WHERE id=?", (record["household_id"],),
            ).scalar_one()
        return {**record, "timezone": household}

    def today(self):
        return self.allowance._local_today(self.actor())

    @staticmethod
    def mutation(suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def create_schedule(self, *, suffix=1, member="child", recurrence="weekly", amount="3.25", start=None):
        return self.allowance.write(self.engine, self.actor(), "allowance.schedule.create", None, self.mutation(
            suffix, memberId=member, amount=amount, note="Weekly allowance", recurrence=recurrence,
            startDate=(start or self.today().isoformat())))[1]

    def test_adults_create_weekly_credit_for_household_member(self):
        schedule = self.create_schedule()
        self.assertEqual((schedule["memberId"], schedule["amountCents"], schedule["recurrence"]),
                         ("child", 325, "weekly"))

    def test_wallets_and_ledger_entries_are_limited_to_the_child_member(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('sibling','home','sibling','unused','Sibling','child')""")
        for suffix, member, amount in ((81, "child", "1.25"), (82, "sibling", "2.50")):
            self.allowance.write(self.engine, self.actor(), "allowance.record", None, self.mutation(
                suffix, memberId=member, note=f"Credit for {member}", direction="credit", amount=amount,
                expectedVersion=1,
            ))

        adult_view = self.allowance.load(self.engine, self.actor())
        child_view = self.allowance.load(self.engine, self.actor("child"))
        sibling_view = self.allowance.load(self.engine, self.actor("sibling"))
        foreign_view = self.allowance.load(self.engine, self.actor("foreign"))

        self.assertEqual({wallet["id"] for wallet in adult_view["wallets"]},
                         {"owner", "child", "disabled", "sibling"})
        self.assertEqual({entry["member_id"] for entry in adult_view["entries"]}, {"child", "sibling"})
        self.assertEqual([wallet["id"] for wallet in child_view["wallets"]], ["child"])
        self.assertEqual({entry["member_id"] for entry in child_view["entries"]}, {"child"})
        self.assertEqual([wallet["id"] for wallet in sibling_view["wallets"]], ["sibling"])
        self.assertEqual({entry["member_id"] for entry in sibling_view["entries"]}, {"sibling"})
        self.assertEqual([wallet["id"] for wallet in foreign_view["wallets"]], ["foreign"])
        self.assertEqual(foreign_view["entries"], [])

    def test_schedule_create_replay_returns_same_record(self):
        request = self.mutation(21, memberId="child", amount="3.25", note="Weekly allowance",
                                recurrence="weekly", startDate=self.today().isoformat())
        first = self.allowance.write(self.engine, self.actor(), "allowance.schedule.create", None, request)[1]
        replay = self.allowance.write(self.engine, self.actor(), "allowance.schedule.create", None, request)[1]
        self.assertEqual(replay["id"], first["id"])

    def test_schedule_replay_survives_date_boundary_and_beneficiary_disable(self):
        today = self.today()
        request = self.mutation(25, memberId="child", amount="3.25", note="Weekly allowance",
                                recurrence="weekly", startDate=today.isoformat())
        with patch.object(self.allowance, "_local_today", return_value=today):
            first = self.allowance.write(self.engine, self.actor(), "allowance.schedule.create", None, request)[1]
        with self.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE users SET disabled_at='2026-12-01T00:00:00+00:00' WHERE id='child'")
        with patch.object(self.allowance, "_local_today", return_value=today + timedelta(days=1)):
            replay = self.allowance.write(self.engine, self.actor(), "allowance.schedule.create", None, request)[1]
        self.assertEqual(replay["id"], first["id"])

    def test_adult_cancels_schedule_with_expected_version(self):
        schedule = self.create_schedule(suffix=22)
        status, result, entity = self.allowance.write(
            self.engine, self.actor(), "allowance.schedule.cancel", schedule["id"],
            self.mutation(23, expectedVersion=schedule["version"]),
        )
        self.assertEqual((status, result["state"], entity), (200, "cancelled", schedule["id"]))

        with self.assertRaises(self.allowance.DomainError) as stale:
            self.allowance.write(self.engine, self.actor(), "allowance.schedule.cancel", schedule["id"],
                                 self.mutation(24, expectedVersion=schedule["version"]))
        self.assertEqual(stale.exception.status, 409)

    def test_children_cannot_create_schedules_or_target_foreign_members(self):
        with self.assertRaises(self.allowance.DomainError) as child_denied:
            self.allowance.write(self.engine, self.actor("child"), "allowance.schedule.create", None,
                                 self.mutation(2, memberId="child", amount="1.00", note="Allowance",
                                               recurrence="weekly", startDate=self.today().isoformat()))
        self.assertEqual(child_denied.exception.status, 403)

        with self.assertRaises(self.allowance.DomainError) as foreign_denied:
            self.allowance.write(self.engine, self.actor(), "allowance.schedule.create", None,
                                 self.mutation(3, memberId="foreign", amount="1.00", note="Allowance",
                                               recurrence="weekly", startDate=self.today().isoformat()))
        self.assertEqual(foreign_denied.exception.status, 404)

    def test_schedule_validates_positive_exact_cents_cadence_and_nonpast_date(self):
        today = self.today()
        invalid = (("0", "weekly", today.isoformat()), ("1.001", "weekly", today.isoformat()),
                   ("1.00", "daily", today.isoformat()),
                   ("1.00", "monthly", "2026-02-30"),
                   ("1.00", "weekly", (today - timedelta(days=1)).isoformat()))
        for suffix, (amount, cadence, start) in enumerate(invalid, start=4):
            with self.subTest(amount=amount, cadence=cadence, start=start), self.assertRaises(
                    self.allowance.DomainError) as rejected:
                self.allowance.write(self.engine, self.actor(), "allowance.schedule.create", None,
                                     self.mutation(suffix, memberId="child", amount=amount, note="Allowance",
                                                   recurrence=cadence, startDate=start))
            self.assertEqual(rejected.exception.status, 422)

    def test_monthly_dates_remain_anchored_after_february(self):
        next_month = self.allowance._next_monthly_date
        self.assertEqual(next_month(date(2026, 1, 31), 31), date(2026, 2, 28))
        self.assertEqual(next_month(date(2026, 2, 28), 31), date(2026, 3, 31))
        self.assertEqual(next_month(date(2028, 1, 30), 30), date(2028, 2, 29))

    def test_weekly_credit_is_exact_once_across_reopen(self):
        today = self.today()
        self.create_schedule(start=today.isoformat())

        first = self.allowance.process_due(self.engine, today=today, limit=1)
        self.assertEqual((first["processed"], first["credited"]), (1, 1))

        self.engine.dispose()
        self.engine = database.engine(self.path)
        second = self.allowance.process_due(self.engine, today=today, limit=1)
        with self.engine.connect() as connection:
            entries = connection.exec_driver_sql("""SELECT amount_cents,note FROM allowance_entries
                WHERE household_id='home' AND member_id='child'""").all()
            next_due = connection.exec_driver_sql(
                "SELECT next_due FROM allowance_schedules WHERE household_id='home'",
            ).scalar_one()
        self.assertEqual(second["credited"], 0)
        self.assertEqual(entries, [(325, "Weekly allowance")])
        self.assertEqual(next_due, (today + timedelta(days=7)).isoformat())

    def test_worker_respects_bounded_batch_size(self):
        today = self.today().isoformat()
        self.create_schedule(suffix=30, start=today)
        self.create_schedule(suffix=31, start=today)

        result = self.allowance.process_due(self.engine, today=date.fromisoformat(today), limit=1)
        with self.engine.connect() as connection:
            posted = connection.exec_driver_sql("SELECT count(*) FROM allowance_entries WHERE member_id='child'").scalar_one()
        self.assertEqual((result["processed"], result["credited"], posted), (1, 1, 1))

    def test_global_worker_skips_schedule_with_member_from_another_household(self):
        today = self.today()
        self.create_schedule(suffix=32, start=today.isoformat())
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""INSERT INTO allowance_schedules
                (id,household_id,member_id,created_by,amount_cents,note,recurrence,anchor_date,anchor_day,next_due)
                VALUES('00-mismatched','home','foreign','owner',725,'Mismatched household','weekly',?,?,?)""",
                (today.isoformat(), today.day, today.isoformat()))

        result = self.allowance.process_due(self.engine, today=today, limit=10)

        with self.engine.connect() as connection:
            entries = connection.exec_driver_sql("""SELECT household_id,member_id,amount_cents
                FROM allowance_entries ORDER BY household_id,member_id""").all()
            mismatched = connection.exec_driver_sql("""SELECT state,next_due FROM allowance_schedules
                WHERE id='00-mismatched' AND household_id='home' AND member_id='foreign'""").one()
            mismatch_runs = connection.exec_driver_sql("""SELECT COUNT(*) FROM allowance_schedule_runs
                WHERE schedule_id='00-mismatched' AND household_id='home'""").scalar_one()

        self.assertEqual((result["processed"], result["credited"]), (1, 1))
        self.assertEqual(entries, [("home", "child", 325)])
        self.assertEqual(tuple(mismatched), ("active", today.isoformat()))
        self.assertEqual(mismatch_runs, 0)
        self.assertEqual(self.allowance.load(self.engine, self.actor("foreign"))["entries"], [])

    def test_disabled_beneficiary_skips_past_credits_without_backpay(self):
        today = self.today()
        self.create_schedule(suffix=20, recurrence="monthly", start=today.isoformat())
        with self.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE users SET disabled_at='2026-12-01T00:00:00+00:00' WHERE id='child'")

        result = self.allowance.process_due(self.engine, today=today + timedelta(days=75), limit=1)
        with self.engine.connect() as connection:
            count = connection.exec_driver_sql("SELECT count(*) FROM allowance_entries WHERE member_id='child'").scalar_one()
            next_due = connection.exec_driver_sql("SELECT next_due FROM allowance_schedules").scalar_one()
        self.assertEqual((result["processed"], result["credited"], result["skipped"]), (1, 0, 1))
        self.assertGreater(date.fromisoformat(next_due), today + timedelta(days=75))
        self.assertEqual(count, 0)

    def test_schema_031_preserves_existing_allowance_ledger_entry(self):
        from alembic import command, config

        with tempfile.TemporaryDirectory(prefix="household-six-allowance-upgrade-") as temp:
            legacy_path = Path(temp) / "schema-30.sqlite3"
            legacy_engine = database.engine(legacy_path)
            settings = config.Config()
            settings.set_main_option("script_location", str(Path(database.__file__).with_name("db_migrations")))
            with legacy_engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.upgrade(settings, "030_custom_habit_intervals")
                connection.commit()
            with legacy_engine.begin() as connection:
                connection.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('legacy-home','Home','UTC')")
                connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                    VALUES('legacy-child','legacy-home','child','hash','Child','child')""")
                connection.exec_driver_sql("""INSERT INTO allowance_entries
                    (id,household_id,member_id,actor_id,amount_cents,note,created_at)
                    VALUES('legacy-allowance','legacy-home','legacy-child','legacy-child',325,'Allowance','2025-01-02 03:04:05')""")

            database.migrate(legacy_path)
            with database.engine(legacy_path).connect() as connection:
                record = connection.exec_driver_sql("""SELECT id,household_id,member_id,actor_id,amount_cents,note,created_at
                    FROM allowance_entries WHERE id='legacy-allowance'""").one()
            self.assertEqual(tuple(record), (
                "legacy-allowance", "legacy-home", "legacy-child", "legacy-child", 325, "Allowance", "2025-01-02 03:04:05",
            ))

