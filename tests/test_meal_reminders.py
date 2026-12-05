"""Source-linked household reminders for planned meals."""
import importlib
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app import database


class MealReminderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meals = importlib.import_module("app.meals")
        cls.notifications = importlib.import_module("app.notifications")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-meals-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','UTC')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('adult','home','adult','unused','Adult','adult'),
                      ('child','home','child','unused','Child','child'),
                      ('display','home','display','unused','Display','display')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as con:
            return {**dict(con.exec_driver_sql(
                "SELECT id,household_id,role FROM users WHERE id=?", (member,),
            ).mappings().one()), "timezone": "UTC"}

    @staticmethod
    def mutation(suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def test_planned_meal_alerts_household_and_update_or_archive_reconcile_it(self):
        today = datetime.now(ZoneInfo("UTC")).date()
        meal = self.meals.write(self.engine, self.actor(), "meal.create", None, self.mutation(
            1, title="Vegetable soup", details="", date=today.isoformat(), slot="dinner", servings=4))[1]
        source_key = f"meal.due:{meal['id']}"
        with self.engine.connect() as con:
            job = con.exec_driver_sql("""SELECT id,due_at,member_ids,state,created_by FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (source_key,)).mappings().one()
        self.assertEqual((job["member_ids"], job["state"], job["created_by"]),
                         ('["adult","child","owner"]', "active", "owner"))

        result = self.notifications.process_due(self.engine, now=job["due_at"])
        self.assertEqual(result["notificationsCreated"], 3)
        with self.engine.connect() as con:
            recipients = {record[0] for record in con.exec_driver_sql(
                "SELECT user_id FROM notifications WHERE reminder_id=?", (job["id"],)).all()}
        self.assertEqual(recipients, {"owner", "adult", "child"})
        self.assertNotIn(job["id"], {item["id"] for item in
                                      self.notifications.load(self.engine, self.actor("child"))["reminders"]})

        tomorrow = (today + timedelta(days=1)).isoformat()
        updated = self.meals.write(self.engine, self.actor(), "meal.update", meal["id"], self.mutation(
            2, expectedVersion=1, title="Bean stew", details="", date=tomorrow, slot="dinner", servings=4))[1]
        with self.engine.connect() as con:
            next_due, title, state = con.exec_driver_sql("""SELECT due_at,title,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (source_key,)).one()
        self.assertNotEqual(next_due, job["due_at"])
        self.assertEqual((title, state), ("Meal planned: Bean stew", "active"))

        self.meals.write(self.engine, self.actor(), "meal.archive", meal["id"], self.mutation(
            3, expectedVersion=updated["version"]))
        with self.engine.connect() as con:
            state = con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE source_key=?", (source_key,)).scalar_one()
        self.assertEqual(state, "cancelled")


if __name__ == "__main__":
    unittest.main()
