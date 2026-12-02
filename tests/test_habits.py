"""Custom household-local habit schedules."""
from datetime import date, timedelta
import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database


class HabitScheduleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.habits = importlib.import_module("app.habits")
        cls.notifications = importlib.import_module("app.notifications")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-habits-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','UTC')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('child','home','child','unused','Child','child')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self):
        with self.engine.connect() as con:
            return {**dict(con.exec_driver_sql(
                "SELECT id,household_id,role FROM users WHERE id='child'",
            ).mappings().one()), "timezone": "UTC"}

    def today(self):
        return self.habits.local_today(self.actor())

    @staticmethod
    def mutation(suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def create_habit(self, *, frequency="daily", weekdays=None, suffix=1):
        return self.habits.write(self.engine, self.actor(), "habit.create", None, self.mutation(
            suffix, title=f"Read {suffix}", details="", frequency=frequency,
            weekdays=list(weekdays if weekdays is not None else range(7))))[1]

    def create_interval_habit(self, suffix=60, interval=3, start_date="2026-01-01"):
        try:
            return self.habits.write(self.engine, self.actor(), "habit.create", None, self.mutation(
                suffix, title=f"Read {suffix}", details="", frequency="interval",
                intervalDays=interval, startDate=start_date))[1]
        except self.habits.DomainError as error:
            self.fail(f"the habit service rejected a valid interval schedule: {error.public_message}")

    def test_daily_habit_still_allows_check_in_today(self):
        today = self.today().isoformat()
        habit = self.create_habit()

        status, checked, _ = self.habits.write(self.engine, self.actor(), "habit.check", habit["id"], self.mutation(
            7, expectedVersion=habit["version"], date=today))

        self.assertEqual((status, checked["checked"], checked["streak"]), (200, True, 1))

    def test_weekly_schedule_is_saved_and_only_due_today_can_be_checked(self):
        today = self.today()
        due_weekday = (today.weekday() + 1) % 7
        habit = self.create_habit(frequency="weekly", weekdays=[due_weekday])

        self.assertEqual(habit.get("frequency"), "weekly")
        self.assertEqual(habit["weekdays"], [due_weekday])
        with self.assertRaises(self.habits.DomainError) as not_due:
            self.habits.write(self.engine, self.actor(), "habit.check", habit["id"], self.mutation(
                2, expectedVersion=habit["version"], date=today.isoformat()))
        self.assertEqual(not_due.exception.status, 409)
        status, updated, _ = self.habits.write(self.engine, self.actor(), "habit.update", habit["id"], self.mutation(
            8, expectedVersion=habit["version"], title=habit["title"], details="", memberId="child",
            frequency="weekly"))
        self.assertEqual((status, updated["version"], updated["weekdays"]), (200, 2, [due_weekday]))

    def test_weekly_streak_counts_consecutive_due_days_across_off_days(self):
        today = self.today()
        yesterday = today - timedelta(days=1)
        habit = self.create_habit(frequency="weekly", weekdays=[yesterday.weekday()])
        previous_due_day = yesterday - timedelta(days=7)
        with self.engine.begin() as con:
            for day in (yesterday, previous_due_day):
                con.exec_driver_sql("""INSERT INTO habit_checkins(habit_id,day,household_id,actor_id)
                    VALUES(?,?,?,?)""", (habit["id"], day.isoformat(), "home", "child"))

        board = self.habits.load(self.engine, self.actor())["habits"][0]

        self.assertEqual(board["streak"], 2)
        self.assertFalse(board["checked"])

    def test_seven_thirty_and_one_hundred_consecutive_checkins_unlock_persistent_milestones(self):
        today = self.today()
        for index, threshold in enumerate((7, 30, 100)):
            with self.subTest(threshold=threshold):
                habit = self.create_habit(suffix=10 + index)
                with self.engine.begin() as con:
                    for offset in range(1, threshold):
                        day = (today - timedelta(days=offset)).isoformat()
                        con.exec_driver_sql("""INSERT INTO habit_checkins(habit_id,day,household_id,actor_id)
                            VALUES(?,?,?,?)""", (habit["id"], day, "home", "child"))

                _, checked, _ = self.habits.write(self.engine, self.actor(), "habit.check", habit["id"], self.mutation(
                    1000 + index, expectedVersion=habit["version"], date=today.isoformat()))

                expected = [milestone for milestone in (7, 30, 100) if milestone <= threshold]
                self.assertEqual(checked["streak"], threshold)
                self.assertEqual([achievement["milestone"] for achievement in checked["achievements"]], expected)
                self.assertEqual(checked["nextMilestone"], next((milestone for milestone in (7, 30, 100)
                                                                  if milestone > threshold), None))
                with self.engine.connect() as con:
                    earned = con.exec_driver_sql("SELECT milestone FROM habit_achievements WHERE habit_id=? ORDER BY milestone",
                                                 (habit["id"],)).fetchall()
                self.assertEqual([row[0] for row in earned], expected)
                _, edited, _ = self.habits.write(self.engine, self.actor(), "habit.update", habit["id"], self.mutation(
                    2000 + index, expectedVersion=habit["version"], title=habit["title"], details="", memberId="child",
                    frequency="weekly", weekdays=[(today.weekday() + 1) % 7]))
                self.assertEqual([achievement["milestone"] for achievement in edited["achievements"]], expected)

    def test_schedule_rejects_empty_or_invalid_weekdays(self):
        for suffix, weekdays in ((3, []), (4, [7]), (5, [1, 1]), (6, [True])):
            with self.subTest(weekdays=weekdays):
                with self.assertRaises(self.habits.DomainError) as invalid:
                    self.habits.write(self.engine, self.actor(), "habit.create", None, self.mutation(
                        suffix, title="Read", details="", frequency="weekly", weekdays=weekdays))
                self.assertEqual(invalid.exception.status, 422)

    def test_schedule_rejects_unknown_frequency(self):
        with self.assertRaises(self.habits.DomainError) as invalid:
            self.habits.write(self.engine, self.actor(), "habit.create", None, self.mutation(
                9, title="Read", details="", frequency="monthly", weekdays=[0]))
        self.assertEqual(invalid.exception.status, 422)

    def test_interval_schedule_uses_anchored_household_local_dates(self):
        with patch.object(self.habits, "local_today", return_value=date(2026, 1, 7)):
            habit = self.create_interval_habit()
        self.assertEqual((habit["frequency"], habit["intervalDays"], habit["startDate"], habit["dueToday"]),
                         ("interval", 3, "2026-01-01", True))

        with patch.object(self.habits, "local_today", return_value=date(2026, 1, 9)):
            habit = self.habits.load(self.engine, self.actor())["habits"][0]
        self.assertFalse(habit["dueToday"])

    def test_interval_checkins_require_due_dates_and_streak_counts_scheduled_cycles(self):
        with patch.object(self.habits, "local_today", return_value=date(2026, 1, 1)):
            habit = self.create_interval_habit(suffix=61)
            _, first, _ = self.habits.write(self.engine, self.actor(), "habit.check", habit["id"], self.mutation(
                62, expectedVersion=habit["version"], date="2026-01-01"))
        self.assertEqual(first["streak"], 1)

        with patch.object(self.habits, "local_today", return_value=date(2026, 1, 4)):
            _, second, _ = self.habits.write(self.engine, self.actor(), "habit.check", habit["id"], self.mutation(
                63, expectedVersion=habit["version"], date="2026-01-04"))
        self.assertEqual(second["streak"], 2)

        with patch.object(self.habits, "local_today", return_value=date(2026, 1, 5)):
            with self.assertRaises(self.habits.DomainError) as not_due:
                self.habits.write(self.engine, self.actor(), "habit.check", habit["id"], self.mutation(
                    64, expectedVersion=habit["version"], date="2026-01-05"))
        self.assertEqual(not_due.exception.status, 409)

    def test_interval_reminder_is_anchored_and_updates_then_cancels(self):
        with patch.object(self.habits, "local_today", return_value=date(2026, 1, 6)):
            habit = self.create_interval_habit(suffix=65, interval=4)
        prefix = f"habit.due:{habit['id']}:"
        with self.engine.connect() as con:
            job = con.exec_driver_sql("SELECT id,due_at,recurrence,interval_count,state FROM scheduled_reminders WHERE source_key=?",
                                      (prefix + "interval",)).mappings().one()
        self.assertEqual((job["due_at"], job["recurrence"], job["interval_count"], job["state"]),
                         ("2026-01-09T09:00:00+00:00", "daily", 4, "active"))

        with patch.object(self.habits, "local_today", return_value=date(2026, 1, 6)):
            _, updated, _ = self.habits.write(self.engine, self.actor(), "habit.update", habit["id"], self.mutation(
                66, expectedVersion=habit["version"], title=habit["title"], details="", memberId="child",
                frequency="interval", intervalDays=5, startDate="2026-01-02"))
        with self.engine.connect() as con:
            updated_job = con.exec_driver_sql("SELECT id,due_at,interval_count,state FROM scheduled_reminders WHERE source_key=?",
                                              (prefix + "interval",)).mappings().one()
        self.assertEqual(updated_job["id"], job["id"])
        self.assertEqual((updated_job["due_at"], updated_job["interval_count"], updated_job["state"]),
                         ("2026-01-07T09:00:00+00:00", 5, "active"))

        self.habits.write(self.engine, self.actor(), "habit.archive", habit["id"], self.mutation(
            67, expectedVersion=updated["version"]))
        with self.engine.connect() as con:
            state = con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?", (job["id"],)).scalar_one()
        self.assertEqual(state, "cancelled")

    def test_interval_schedule_rejects_out_of_range_and_invalid_start_dates(self):
        for suffix, interval, start_date in (
            (68, 1, "2026-01-01"), (69, 53, "2026-01-01"), (70, True, "2026-01-01"),
            (71, 3, "2026-02-30"),
        ):
            with self.subTest(interval=interval, start_date=start_date):
                with self.assertRaises(self.habits.DomainError) as invalid:
                    self.habits.write(self.engine, self.actor(), "habit.create", None, self.mutation(
                        suffix, title="Read", details="", frequency="interval",
                        intervalDays=interval, startDate=start_date))
                self.assertEqual(invalid.exception.status, 422)

    def test_daily_habit_reminder_skips_a_checkin_and_recovers_next_day(self):
        today = self.habits.local_today(self.actor()).isoformat()
        habit = self.create_habit()
        with self.engine.connect() as con:
            job = con.exec_driver_sql("""SELECT id,due_at,recurrence,member_ids,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"habit.due:{habit['id']}:daily",)).mappings().one()
        self.assertEqual((job["recurrence"], job["member_ids"], job["state"]),
                         ("daily", '["child"]', "active"))

        self.habits.write(self.engine, self.actor(), "habit.check", habit["id"], self.mutation(
            40, expectedVersion=habit["version"], date=today))
        skipped = self.notifications.process_due(self.engine, now=job["due_at"])
        self.assertEqual(skipped["notificationsCreated"], 0)
        with self.engine.connect() as con:
            next_due = con.exec_driver_sql("SELECT due_at FROM scheduled_reminders WHERE id=?", (job["id"],)).scalar_one()
        delivered = self.notifications.process_due(self.engine, now=next_due)
        self.assertEqual(delivered["notificationsCreated"], 1)
        with self.engine.connect() as con:
            recipient, category = con.exec_driver_sql("SELECT user_id,category FROM notifications WHERE reminder_id=?",
                                                      (job["id"],)).one()
        self.assertEqual((recipient, category), ("child", "habit"))

    def test_weekday_habit_reminders_follow_schedule_edits_and_archive(self):
        today = self.habits.local_today(self.actor())
        weekdays = sorted({today.weekday(), (today.weekday() + 2) % 7})
        habit = self.create_habit(frequency="weekly", weekdays=weekdays, suffix=41)
        prefix = f"habit.due:{habit['id']}:"
        with self.engine.connect() as con:
            existing = con.exec_driver_sql("""SELECT source_key,recurrence,member_ids,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key LIKE ? ORDER BY source_key""", (prefix + "%",)).all()
        self.assertEqual(len(existing), 2)
        self.assertTrue(all(row[1:] == ("weekly", '["child"]', "active") for row in existing))

        next_weekday = (today.weekday() + 4) % 7
        _, updated, _ = self.habits.write(self.engine, self.actor(), "habit.update", habit["id"], self.mutation(
            42, expectedVersion=habit["version"], title=habit["title"], details="", memberId="child",
            frequency="weekly", weekdays=[next_weekday]))
        self.assertEqual(updated["weekdays"], [next_weekday])
        with self.engine.connect() as con:
            states = dict(con.exec_driver_sql("""SELECT source_key,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key LIKE ?""", (prefix + "%",)).all())
        self.assertEqual(states[f"habit.due:{habit['id']}:{next_weekday}"], "active")
        self.assertTrue(all(state == "cancelled" for key, state in states.items()
                            if key != f"habit.due:{habit['id']}:{next_weekday}"))

        self.habits.write(self.engine, self.actor(), "habit.archive", habit["id"], self.mutation(
            43, expectedVersion=updated["version"]))
        with self.engine.connect() as con:
            states = con.exec_driver_sql("""SELECT DISTINCT state FROM scheduled_reminders
                WHERE household_id='home' AND source_key LIKE ?""", (prefix + "%",)).scalars().all()
        self.assertEqual(set(states), {"cancelled"})


if __name__ == "__main__":
    unittest.main()
