"""Per-occurrence chore checklist behavior."""
import importlib
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app import database


class ChoreChecklistTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chores = importlib.import_module("app.chores")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-chores-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','UTC'),('other','Other','UTC')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('child','home','child','unused','Child','child'),
                      ('other-child','home','other-child','unused','Other child','child'),
                      ('foreign','other','foreign','unused','Foreign','owner')""")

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

    def create_chore(self, *, member="child", checklist=None, suffix=1):
        return self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
            suffix, title="Tidy room", start="2026-12-01", repeat="once", routine="anytime",
            assignees=[member], points=2, checklist=checklist or []))[1]

    def test_routine_order_defaults_and_saves_per_household(self):
        default = self.chores.load(self.engine, self.actor())
        other = self.chores.load(self.engine, self.actor("foreign"))

        self.assertEqual(default["routineOrder"], ["morning", "anytime", "bedtime"])
        self.assertEqual(default["routineOrderVersion"], 1)
        self.assertEqual(other["routineOrder"], ["morning", "anytime", "bedtime"])

        request = self.mutation(20, expectedVersion=1, order=["bedtime", "morning", "anytime"])
        status, saved, entity = self.chores.write(self.engine, self.actor(), "chore.routines.order", None, request)
        replay = self.chores.write(self.engine, self.actor(), "chore.routines.order", None, request)

        self.assertEqual((status, saved["routineOrder"], saved["routineOrderVersion"]),
                         (200, ["bedtime", "morning", "anytime"], 2))
        self.assertEqual(entity, "home")
        self.assertEqual(replay[1], saved)
        self.assertEqual(self.chores.load(self.engine, self.actor("foreign"))["routineOrder"],
                         ["morning", "anytime", "bedtime"])

        with self.assertRaises(self.chores.DomainError) as stale:
            self.chores.write(self.engine, self.actor(), "chore.routines.order", None,
                              self.mutation(21, expectedVersion=1, order=["morning", "bedtime", "anytime"]))
        self.assertEqual(stale.exception.status, 409)

    def test_routine_order_rejects_invalid_values_and_child_changes(self):
        for suffix, order in ((22, ["morning", "morning", "bedtime"]), (23, ["morning", "bedtime"])):
            with self.subTest(order=order), self.assertRaises(self.chores.DomainError) as invalid:
                self.chores.write(self.engine, self.actor(), "chore.routines.order", None,
                                  self.mutation(suffix, expectedVersion=1, order=order))
            self.assertEqual(invalid.exception.status, 422)

        with self.assertRaises(self.chores.DomainError) as denied:
            self.chores.write(self.engine, self.actor("child"), "chore.routines.order", None,
                              self.mutation(24, expectedVersion=1, order=["morning", "anytime", "bedtime"]))
        self.assertEqual(denied.exception.status, 403)

    def test_today_dashboard_uses_the_household_routine_order(self):
        from app import dashboard

        today = datetime.now(ZoneInfo("UTC")).date().isoformat()
        for suffix, routine in enumerate(("morning", "anytime", "bedtime"), start=30):
            self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
                suffix, title=f"{routine} task", start=today, repeat="daily", routine=routine,
                assignees=["child"], points=0, checklist=[]))
        self.chores.write(self.engine, self.actor(), "chore.routines.order", None,
                          self.mutation(40, expectedVersion=1, order=["bedtime", "morning", "anytime"]))

        result = dashboard.load(self.engine, self.actor())

        self.assertEqual(result["routineOrder"], ["bedtime", "morning", "anytime"])
        self.assertEqual([entry["routine"] for entry in result["scheduledChores"]],
                         ["bedtime", "morning", "anytime"])

    def test_scheduled_occurrence_exposes_its_ordered_unchecked_checklist(self):
        self.create_chore(checklist=["Put books away", "Make the bed"])

        occurrence = self.chores.load(self.engine, self.actor("child"), "2026-12-01")["scheduled"][0]

        checklist = occurrence.get("checklist", [])
        self.assertEqual([step["title"] for step in checklist],
                         ["Put books away", "Make the bed"])
        self.assertTrue(all(step["checked"] is False for step in checklist))

    def test_assigned_member_cannot_complete_until_every_checklist_step_is_done(self):
        chore = self.create_chore(checklist=["Put books away", "Make the bed"])
        occurrence = self.chores.load(self.engine, self.actor("child"), "2026-12-01")["scheduled"][0]

        with self.assertRaises(self.chores.DomainError) as blocked:
            self.chores.write(self.engine, self.actor("child"), "chore.complete", chore["id"], self.mutation(
                2, expectedVersion=1, date="2026-12-01", assignedTo="child", expectedScheduleVersion=1))

        self.assertEqual(blocked.exception.status, 409)
        self.assertEqual(occurrence["status"], "open")

    def test_occurrence_keeps_its_started_checklist_when_schedule_is_edited(self):
        chore = self.create_chore(checklist=["Put books away", "Make the bed"])
        occurrence = self.chores.load(self.engine, self.actor("child"), "2026-12-01")["scheduled"][0]
        first = occurrence["checklist"][0]
        toggle = self.mutation(2, date="2026-12-01", assignedTo="child", stepId=first["id"],
                               checked=True, expectedVersion=first["version"], expectedScheduleVersion=1)
        self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", chore["id"], toggle)
        self.chores.write(self.engine, self.actor(), "chore.update", chore["id"], self.mutation(
            3, expectedVersion=1, title="Tidy room", start="2026-12-01", repeat="once", routine="anytime",
            assignees=["child"], points=2, approvalRequired=False, checklist=["Put away toys"]))

        refreshed = self.chores.load(self.engine, self.actor("child"), "2026-12-01")["scheduled"][0]

        self.assertEqual([step["title"] for step in refreshed["checklist"]], ["Put books away", "Make the bed"])
        self.assertEqual([step["checked"] for step in refreshed["checklist"]], [True, False])
        second = refreshed["checklist"][1]
        self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", chore["id"], self.mutation(
            4, date="2026-12-01", assignedTo="child", stepId=second["id"], checked=True,
            expectedVersion=second["version"], expectedScheduleVersion=2))
        status, completed, _ = self.chores.write(self.engine, self.actor("child"), "chore.complete", chore["id"],
            self.mutation(5, expectedVersion=2, date="2026-12-01", assignedTo="child", expectedScheduleVersion=2))
        self.assertEqual((status, completed["status"]), (200, "approved"))

    def test_assigned_member_can_finish_after_each_checklist_step_is_checked(self):
        chore = self.create_chore(checklist=["Put books away", "Make the bed"])
        occurrence = self.chores.load(self.engine, self.actor("child"), "2026-12-01")["scheduled"][0]
        for index, step in enumerate(occurrence["checklist"], start=2):
            self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", chore["id"], self.mutation(
                index, date="2026-12-01", assignedTo="child", stepId=step["id"], checked=True,
                expectedVersion=step["version"], expectedScheduleVersion=1))

        status, completed, _ = self.chores.write(self.engine, self.actor("child"), "chore.complete", chore["id"],
            self.mutation(4, expectedVersion=1, date="2026-12-01", assignedTo="child", expectedScheduleVersion=1))

        self.assertEqual((status, completed["status"]), (200, "approved"))
        saved = self.chores.load(self.engine, self.actor("child"), "2026-12-01")["scheduled"][0]
        self.assertEqual([step["checked"] for step in saved["checklist"]], [True, True])

    def test_checklist_mutation_rejects_unknown_steps_and_stale_versions(self):
        chore = self.create_chore(checklist=["Put books away"])
        step = self.chores.load(self.engine, self.actor("child"), "2026-12-01")["scheduled"][0]["checklist"][0]

        with self.assertRaises(self.chores.DomainError) as unknown:
            self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", chore["id"], self.mutation(
                2, date="2026-12-01", assignedTo="child", stepId="foreign-step", checked=True,
                expectedVersion=1, expectedScheduleVersion=1))
        self.assertEqual(unknown.exception.status, 404)

        first = self.mutation(3, date="2026-12-01", assignedTo="child", stepId=step["id"], checked=True,
                              expectedVersion=1, expectedScheduleVersion=1)
        self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", chore["id"], first)
        with self.assertRaises(self.chores.DomainError) as stale:
            self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", chore["id"], self.mutation(
                4, date="2026-12-01", assignedTo="child", stepId=step["id"], checked=False,
                expectedVersion=1, expectedScheduleVersion=1))
        self.assertEqual(stale.exception.status, 409)

    def test_checklist_mutation_cannot_cross_households_or_change_another_assignment(self):
        foreign = self.chores.write(self.engine, self.actor("foreign"), "chore.create", None, self.mutation(
            5, title="Foreign chore", start="2026-12-01", repeat="once", routine="anytime",
            assignees=["foreign"], points=0, checklist=["Private step"]))[1]

        with self.assertRaises(self.chores.DomainError) as isolated:
            self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", foreign["id"], self.mutation(
                6, date="2026-12-01", assignedTo="foreign", stepId="private-step", checked=True,
                expectedVersion=1, expectedScheduleVersion=1))

        self.assertEqual(isolated.exception.status, 404)

        shared = self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
            9, title="Shared task", start="2026-12-01", repeat="once", routine="anytime",
            assignees=["child", "other-child"], points=0, checklist=["Do the task"]))[1]
        with self.assertRaises(self.chores.DomainError) as other_member:
            self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", shared["id"], self.mutation(
                10, date="2026-12-01", assignedTo="other-child", stepId="not-selected", checked=True,
                expectedVersion=1, expectedScheduleVersion=1))
        self.assertEqual(other_member.exception.status, 403)

    def test_replaying_a_checklist_mutation_does_not_advance_step_version_twice(self):
        chore = self.create_chore(checklist=["Put books away"])
        step = self.chores.load(self.engine, self.actor("child"), "2026-12-01")["scheduled"][0]["checklist"][0]
        request = self.mutation(11, date="2026-12-01", assignedTo="child", stepId=step["id"], checked=True,
                                expectedVersion=step["version"], expectedScheduleVersion=1)

        first = self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", chore["id"], request)
        replay = self.chores.write(self.engine, self.actor("child"), "chore.step.toggle", chore["id"], request)
        with self.engine.connect() as con:
            version = con.exec_driver_sql("SELECT version FROM chore_checklist_progress WHERE occurrence_id=?",
                                          (first[1]["id"],)).fetchone()[0]

        self.assertEqual(first[1], replay[1])
        self.assertEqual(version, 2)

    def test_checklist_creation_rejects_blank_and_more_than_twenty_steps(self):
        for suffix, checklist in ((7, ["   "]), (8, [f"Step {index}" for index in range(21)])):
            with self.subTest(suffix=suffix), self.assertRaises(self.chores.DomainError) as invalid:
                self.create_chore(checklist=checklist, suffix=suffix)
            self.assertEqual(invalid.exception.status, 422)


if __name__ == "__main__":
    unittest.main()
