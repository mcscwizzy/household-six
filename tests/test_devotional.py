"""Household scripture reading, progress, private notes and prayer sharing."""
import importlib
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
