"""Household scripture reading, progress, private notes and prayer sharing."""
import importlib
import json
import tempfile
import unittest
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app import database


class DevotionalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = importlib.import_module("app.devotional")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-devotional-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home'),('other','Other')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('adult','home','adult','unused','Adult','adult'),
                      ('child','home','child','unused','Child','child'),
                      ('sibling','home','sibling','unused','Sibling','child'),
                      ('display','home','display','unused','Display','display'),
                      ('foreign','other','foreign','unused','Foreign','owner')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as con:
            record = con.exec_driver_sql("SELECT id,household_id,role FROM users WHERE id=?", (member,)).mappings().one()
        return dict(record)

    def mutation(self, suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def test_family_and_private_devotionals_are_scoped_by_visibility(self):
        family = self.service.write(self.engine, self.actor(), "devotional.create", None,
            self.mutation(1, title="Evening reading", scriptureReference="Psalm 23:1-6",
                         content="User-provided study notes.", visibility="family"))[1]
        private = self.service.write(self.engine, self.actor(), "devotional.create", None,
            self.mutation(2, title="Personal reflection", scriptureReference="James 1:5",
                         content="A private reflection.", visibility="private"))[1]
        self.assertEqual({item["id"] for item in self.service.load(self.engine, self.actor())["devotionals"]},
                         {family["id"], private["id"]})
        child_read = self.service.load(self.engine, self.actor("child"))
        self.assertEqual([item["id"] for item in child_read["devotionals"]], [family["id"]])
        with self.assertRaises(self.service.DomainError) as denied:
            self.service.write(self.engine, self.actor("child"), "devotional.create", None,
                self.mutation(3, title="Unapproved", scriptureReference="John 1:1", content="x", visibility="family"))
        self.assertEqual(denied.exception.status, 403)

    def test_reading_plan_progress_is_per_member_and_notes_stay_private(self):
        plan = self.service.write(self.engine, self.actor(), "devotional.plan.create", None,
            self.mutation(4, title="Three day plan", visibility="family", startOn="2026-12-01", days=[
                {"scriptureReference": "Psalm 1", "content": "Read and reflect."},
                {"scriptureReference": "Psalm 2", "content": "Discuss the passage."},
            ]))[1]
        saved = self.service.write(self.engine, self.actor("child"), "devotional.progress", None,
            self.mutation(5, planId=plan["id"], dayNumber=1, completed=True))
        self.assertTrue(saved[1]["completed"])
        progress = self.service.load(self.engine, self.actor("child"))["plans"][0]["days"]
        self.assertEqual([(item["dayNumber"], item["completed"]) for item in progress], [(1, True), (2, False)])
        note = self.service.write(self.engine, self.actor("child"), "devotional.note", None,
            self.mutation(6, planDayId=plan["days"][0]["id"], note="My personal note."))[1]
        self.assertEqual(note["note"], "My personal note.")
        self.assertEqual(self.service.load(self.engine, self.actor())["notes"], [])
        self.assertEqual(self.service.load(self.engine, self.actor("child"))["notes"][0]["note"], "My personal note.")
        replay = self.service.write(self.engine, self.actor("child"), "devotional.progress", None,
            self.mutation(5, planId=plan["id"], dayNumber=1, completed=True))
        self.assertEqual(replay[1], saved[1])

    def test_editing_plan_preserves_existing_day_ids_progress_notes_and_reminder(self):
        plan = self.service.write(self.engine, self.actor(), "devotional.plan.create", None,
            self.mutation(30, title="Original plan", visibility="family", startOn="2026-12-10",
                reminderTime="08:00", days=[
                    {"scriptureReference": "Psalm 1", "content": "Original first reading."},
                    {"scriptureReference": "Psalm 2", "content": "Original second reading."},
                ]))[1]
        first_day_id = plan["days"][0]["id"]
        self.service.write(self.engine, self.actor("child"), "devotional.progress", None,
            self.mutation(31, planId=plan["id"], dayNumber=1, completed=True))
        saved_note = self.service.write(self.engine, self.actor("child"), "devotional.note", None,
            self.mutation(32, planDayId=first_day_id, note="Keep my reflection."))[1]

        updated = self.service.write(self.engine, self.actor(), "devotional.plan.update", plan["id"],
            self.mutation(33, expectedVersion=plan["version"], title="Revised plan", visibility="family",
                startOn="2026-12-11", reminderTime="09:00", days=[
                    {"scriptureReference": "Psalm 1:1-3", "content": "Revised first reading."},
                    {"scriptureReference": "Psalm 2", "content": "Revised second reading."},
                    {"scriptureReference": "Psalm 3", "content": "New final reading."},
                ]))[1]

        self.assertEqual(updated["title"], "Revised plan")
        self.assertEqual(updated["days"][0]["id"], first_day_id)
        self.assertEqual(updated["days"][0]["scriptureReference"], "Psalm 1:1-3")
        child_state = self.service.load(self.engine, self.actor("child"))
        self.assertEqual(child_state["plans"][0]["days"][0]["completed"], True)
        self.assertEqual(child_state["notes"][0]["id"], saved_note["id"])
        self.assertEqual(child_state["notes"][0]["note"], "Keep my reflection.")
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("SELECT due_at FROM scheduled_reminders WHERE source_key=?",
                (f"devotional.plan:{plan['id']}",)).scalar_one()
        self.assertEqual(reminder, "2026-12-11T15:00:00+00:00")

    def test_plan_edit_cannot_remove_a_day_that_has_a_private_note(self):
        plan = self.service.write(self.engine, self.actor(), "devotional.plan.create", None,
            self.mutation(34, title="Saved reflections", visibility="family", startOn="2026-12-10", days=[
                {"scriptureReference": "Psalm 1", "content": "First."},
                {"scriptureReference": "Psalm 2", "content": "Second."},
            ]))[1]
        self.service.write(self.engine, self.actor("child"), "devotional.note", None,
            self.mutation(35, planDayId=plan["days"][1]["id"], note="A reflection to keep."))

        with self.assertRaises(self.service.DomainError) as blocked:
            self.service.write(self.engine, self.actor(), "devotional.plan.update", plan["id"],
                self.mutation(36, expectedVersion=plan["version"], title="Shortened plan", visibility="family",
                    startOn="2026-12-10", days=[{"scriptureReference": "Psalm 1", "content": "First."}]))
        self.assertEqual(blocked.exception.status, 409)
        self.assertIn("private notes or reading progress", blocked.exception.public_message)

    def test_prayer_visibility_answering_and_cross_household_isolation(self):
        private = self.service.write(self.engine, self.actor("child"), "prayer.create", None,
            self.mutation(7, title="Private request", details="Personal detail.", visibility="private"))[1]
        family = self.service.write(self.engine, self.actor("child"), "prayer.create", None,
            self.mutation(8, title="Family request", details="Please pray for a safe trip.", visibility="family"))[1]
        owner_prayers = self.service.load(self.engine, self.actor())["prayers"]
        self.assertEqual([item["id"] for item in owner_prayers], [family["id"]])
        with self.assertRaises(self.service.DomainError) as denied:
            self.service.write(self.engine, self.actor("sibling"), "prayer.answer", private["id"],
                self.mutation(9, expectedVersion=1, answeredOn="2026-11-30", answerNote="Answered."))
        self.assertEqual(denied.exception.status, 404)
        answered = self.service.write(self.engine, self.actor(), "prayer.answer", family["id"],
            self.mutation(10, expectedVersion=1, answeredOn="2026-11-30", answerNote="The family arrived safely."))[1]
        self.assertEqual(answered["answeredOn"], "2026-11-30")
        self.assertEqual(answered["answerNote"], "The family arrived safely.")
        with self.assertRaises(self.service.DomainError) as foreign:
            self.service.write(self.engine, self.actor("foreign"), "prayer.answer", family["id"],
                self.mutation(11, expectedVersion=1, answeredOn="2026-11-30"))
        self.assertEqual(foreign.exception.status, 404)
        self.assertEqual(self.service.load(self.engine, self.actor("display"))["devotionals"], [])

    def test_invalid_plan_days_and_visibility_are_rejected(self):
        for days in ([], [{"scriptureReference": "", "content": "text"}], "not a list"):
            with self.subTest(days=days), self.assertRaises(self.service.DomainError):
                self.service.write(self.engine, self.actor(), "devotional.plan.create", None,
                    self.mutation(12, title="Bad plan", visibility="family", startOn="2026-12-01", days=days))
        with self.assertRaises(self.service.DomainError):
            self.service.write(self.engine, self.actor(), "devotional.create", None,
                self.mutation(13, title="Bad visibility", scriptureReference="Genesis 1:1", content="Text", visibility="everyone"))

    def test_family_plan_reminder_is_generic_daily_and_ends_after_final_reading(self):
        household_zone = ZoneInfo("America/Chicago")
        first_day = datetime.now(household_zone).date() + timedelta(days=5)
        first_due = datetime.combine(first_day, time(8, 15), tzinfo=household_zone).astimezone(timezone.utc)
        second_due = datetime.combine(first_day + timedelta(days=1), time(8, 15),
                                      tzinfo=household_zone).astimezone(timezone.utc)
        with self.engine.begin() as con:
            con.exec_driver_sql("UPDATE households SET timezone='America/Chicago' WHERE id='home'")
        plan = self.service.write(self.engine, self.actor(), "devotional.plan.create", None,
            self.mutation(14, title="Private title should not be in a notification", visibility="family",
                startOn=first_day.isoformat(), reminderTime="08:15", days=[
                    {"scriptureReference": "Psalm 1", "content": "Read."},
                    {"scriptureReference": "Psalm 2", "content": "Reflect."},
                ]))[1]
        self.assertEqual(plan["reminderTime"], "08:15")
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("""SELECT * FROM scheduled_reminders
                WHERE source_key=?""", (f"devotional.plan:{plan['id']}",)).mappings().one()
        self.assertEqual(reminder["category"], "announcement")
        self.assertEqual(reminder["due_at"], first_due.isoformat(timespec="seconds"))
        self.assertEqual(set(json.loads(reminder["member_ids"])), {"owner", "adult", "child", "sibling"})
        self.assertEqual(reminder["title"], "Family reading time")
        self.assertNotIn("Private title", reminder["title"] + reminder["body"])

        first = self.service.write(self.engine, self.actor("sibling"), "devotional.progress", None,
            self.mutation(15, planId=plan["id"], dayNumber=1, completed=True))
        self.assertTrue(first[1]["completed"])
        from app import notifications
        sent = notifications.process_due(self.engine, now=(first_due + timedelta(seconds=1)).isoformat())
        self.assertEqual(sent["notificationsCreated"], 3)
        after_first_due = (first_due + timedelta(minutes=45)).isoformat()
        child_inbox = notifications.load(self.engine, self.actor("child"), now=after_first_due)
        self.assertEqual(child_inbox["notifications"][0]["title"], "Family reading time")
        sibling_inbox = notifications.load(self.engine, self.actor("sibling"), now=after_first_due)
        self.assertEqual(sibling_inbox["notifications"], [])
        adult_inbox = notifications.load(self.engine, self.actor("adult"), now=after_first_due)
        self.assertEqual(adult_inbox["notifications"][0]["category"], "devotional")
        self.assertEqual(adult_inbox["notifications"][0]["title"], "Family reading time")

        notifications.process_due(self.engine, now=(second_due + timedelta(seconds=1)).isoformat())
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("""SELECT state,due_at FROM scheduled_reminders
                WHERE source_key=?""", (f"devotional.plan:{plan['id']}",)).mappings().one()
        self.assertEqual(reminder["state"], "complete")
        self.assertEqual(reminder["due_at"], second_due.isoformat(timespec="seconds"))

    def test_private_plan_reminder_is_author_only_and_schedule_changes_are_versioned(self):
        from app import notifications
        plan = self.service.write(self.engine, self.actor(), "devotional.plan.create", None,
            self.mutation(16, title="Private reading", visibility="private", startOn="2026-12-10",
                reminderTime="19:30", days=[{"scriptureReference": "James 1", "content": "Personal."}]))[1]
        self.assertEqual(self.service.load(self.engine, self.actor("child"))["plans"], [])
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("SELECT member_ids FROM scheduled_reminders WHERE source_key=?",
                                           (f"devotional.plan:{plan['id']}",)).mappings().one()
        self.assertEqual(json.loads(reminder["member_ids"]), ["owner"])
        adult_reminders = notifications.load(self.engine, self.actor("adult"))["reminders"]
        self.assertFalse(any(item["category"] == "devotional" for item in adult_reminders))
        with self.assertRaises(self.service.DomainError) as denied:
            self.service.write(self.engine, self.actor("child"), "devotional.plan.reminder", plan["id"],
                self.mutation(17, expectedVersion=plan["version"], reminderTime="20:00"))
        self.assertEqual(denied.exception.status, 403)
        with self.assertRaises(self.service.DomainError) as invalid:
            self.service.write(self.engine, self.actor(), "devotional.plan.reminder", plan["id"],
                self.mutation(18, expectedVersion=plan["version"], reminderTime="25:61"))
        self.assertEqual(invalid.exception.status, 422)
        changed = self.service.write(self.engine, self.actor(), "devotional.plan.reminder", plan["id"],
            self.mutation(19, expectedVersion=plan["version"], reminderTime="20:00"))[1]
        self.assertEqual(changed["reminderTime"], "20:00")
        self.assertEqual(changed["version"], plan["version"] + 1)
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("SELECT due_at FROM scheduled_reminders WHERE source_key=?",
                                           (f"devotional.plan:{plan['id']}",)).mappings().one()
        self.assertEqual(reminder["due_at"], "2026-12-11T02:00:00+00:00")
        removed = self.service.write(self.engine, self.actor(), "devotional.plan.reminder", plan["id"],
            self.mutation(20, expectedVersion=changed["version"], reminderTime=""))[1]
        self.assertIsNone(removed["reminderTime"])
        self.assertEqual(notifications.load(self.engine, self.actor())["reminders"], [])

    def test_startup_reconciliation_backfills_missing_plan_reminder_and_archive_cancels_it(self):
        plan = self.service.write(self.engine, self.actor(), "devotional.plan.create", None,
            self.mutation(21, title="Durable plan", visibility="family", startOn="2026-12-10",
                reminderTime="07:45", days=[{"scriptureReference": "Psalm 4", "content": "Read."}]))[1]
        with self.engine.begin() as con:
            con.exec_driver_sql("DELETE FROM scheduled_reminders WHERE source_key=?",
                                (f"devotional.plan:{plan['id']}",))
        self.service.reconcile_plan_reminders(self.engine)
        self.service.reconcile_plan_reminders(self.engine)
        with self.engine.connect() as con:
            rows = con.exec_driver_sql("SELECT state,source_signature FROM scheduled_reminders WHERE source_key=?",
                                       (f"devotional.plan:{plan['id']}",)).mappings().all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "active")
        archived = self.service.write(self.engine, self.actor(), "devotional.plan.archive", plan["id"],
            self.mutation(22, expectedVersion=plan["version"]))
        self.assertEqual(archived[0], 204)
        self.service.reconcile_plan_reminders(self.engine)
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("SELECT state,source_signature FROM scheduled_reminders WHERE source_key=?",
                                           (f"devotional.plan:{plan['id']}",)).mappings().one()
        self.assertEqual(reminder["state"], "cancelled")
        self.assertIsNone(reminder["source_signature"])

    def test_global_startup_reconciliation_keeps_plan_jobs_and_recipients_household_scoped(self):
        home_plan = self.service.write(self.engine, self.actor(), "devotional.plan.create", None,
            self.mutation(23, title="Home plan", visibility="private", startOn="2035-04-06",
                reminderTime="07:15", days=[{"scriptureReference": "Psalm 4", "content": "Home reading."}]))[1]
        foreign_plan = self.service.write(self.engine, self.actor("foreign"), "devotional.plan.create", None,
            self.mutation(24, title="Other plan", visibility="family", startOn="2035-04-07",
                reminderTime="08:20", days=[{"scriptureReference": "Psalm 5", "content": "Other reading."}]))[1]
        foreign_actor = self.actor("foreign")

        with self.engine.begin() as con:
            con.exec_driver_sql("DELETE FROM scheduled_reminders WHERE household_id='home' AND source_key=?",
                                (f"devotional.plan:{home_plan['id']}",))
        with self.engine.begin() as con:
            self.service.notifications.sync_source_reminder(
                con, {**foreign_actor, "timezone": "UTC"}, key="devotional.plan:stale-foreign-plan",
                category="announcement", signature="stale", title="Reading time", body="",
                due_at="2035-04-06T08:00:00+00:00", recurrence="daily", interval=1,
            )

        self.service.reconcile_plan_reminders(self.engine)

        with self.engine.connect() as con:
            jobs = con.exec_driver_sql("""SELECT household_id,source_key,created_by,member_ids,state,source_signature
                FROM scheduled_reminders WHERE source_key LIKE 'devotional.plan:%'
                ORDER BY household_id,source_key""").mappings().all()
        by_key = {job["source_key"]: dict(job) for job in jobs}
        self.assertEqual(set(by_key), {
            f"devotional.plan:{home_plan['id']}",
            f"devotional.plan:{foreign_plan['id']}",
            "devotional.plan:stale-foreign-plan",
        })
        self.assertEqual((by_key[f"devotional.plan:{home_plan['id']}"]["household_id"],
                          by_key[f"devotional.plan:{home_plan['id']}"]["created_by"],
                          by_key[f"devotional.plan:{home_plan['id']}"]["member_ids"],
                          by_key[f"devotional.plan:{home_plan['id']}"]["state"]),
                         ("home", "owner", '["owner"]', "active"))
        self.assertEqual((by_key[f"devotional.plan:{foreign_plan['id']}"]["household_id"],
                          by_key[f"devotional.plan:{foreign_plan['id']}"]["created_by"],
                          by_key[f"devotional.plan:{foreign_plan['id']}"]["member_ids"],
                          by_key[f"devotional.plan:{foreign_plan['id']}"]["state"]),
                         ("other", "foreign", '["foreign"]', "active"))
        self.assertEqual((by_key["devotional.plan:stale-foreign-plan"]["household_id"],
                          by_key["devotional.plan:stale-foreign-plan"]["state"],
                          by_key["devotional.plan:stale-foreign-plan"]["source_signature"]),
                         ("other", "cancelled", None))


if __name__ == "__main__":
    unittest.main()
