"""Custom household-local habit schedules."""
from datetime import date, timedelta
import importlib
import tempfile
import unittest
from pathlib import Path

from app import database


class HabitScheduleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.habits = importlib.import_module("app.habits")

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

    @staticmethod
    def mutation(suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def create_habit(self, *, frequency="daily", weekdays=None, suffix=1):
        return self.habits.write(self.engine, self.actor(), "habit.create", None, self.mutation(
            suffix, title=f"Read {suffix}", details="", frequency=frequency,
            weekdays=list(weekdays if weekdays is not None else range(7))))[1]

    def test_daily_habit_still_allows_check_in_today(self):
        today = date.today().isoformat()
        habit = self.create_habit()

        status, checked, _ = self.habits.write(self.engine, self.actor(), "habit.check", habit["id"], self.mutation(
            7, expectedVersion=habit["version"], date=today))

        self.assertEqual((status, checked["checked"], checked["streak"]), (200, True, 1))

    def test_weekly_schedule_is_saved_and_only_due_today_can_be_checked(self):
        today = date.today()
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
        today = date.today()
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
        today = date.today()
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


if __name__ == "__main__":
    unittest.main()
