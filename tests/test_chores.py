"""Per-occurrence chore checklist behavior."""
import importlib
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app import database


class ChoreChecklistTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chores = importlib.import_module("app.chores")
        cls.notifications = importlib.import_module("app.notifications")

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

    def test_history_search_filters_and_uses_stable_keyset_pages(self):
        chore = self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
            80, title="Daily reading", start="2026-12-01", repeat="daily", routine="anytime",
            assignees=["child"], points=1, approvalRequired=True, checklist=[]))[1]
        first = self.chores.write(self.engine, self.actor("child"), "chore.complete", chore["id"], self.mutation(
            81, expectedVersion=1, date="2026-12-01", assignedTo="child", expectedScheduleVersion=1))[1]
        self.chores.write(self.engine, self.actor(), "chore.review", first["id"], self.mutation(
            82, expectedVersion=first["version"], approved=True))
        self.chores.write(self.engine, self.actor("child"), "chore.complete", chore["id"], self.mutation(
            83, expectedVersion=1, date="2026-12-02", assignedTo="child", expectedScheduleVersion=1))

        page = self.chores.load_history(self.engine, self.actor(), date_from="2026-12-01", date_to="2026-12-02",
                                        status="all", member="child", limit=1)
        older = self.chores.load_history(self.engine, self.actor(), date_from="2026-12-01", date_to="2026-12-02",
                                         status="all", member="child", limit=1, cursor=page["nextCursor"])
        approved = self.chores.load_history(self.engine, self.actor(), status="approved", limit=10)

        self.assertEqual([(row["due_date"], row["status"]) for row in page["entries"]],
                         [("2026-12-02", "pending")])
        self.assertIsNotNone(page["nextCursor"])
        self.assertEqual([(row["due_date"], row["status"]) for row in older["entries"]],
                         [("2026-12-01", "approved")])
        self.assertIsNone(older["nextCursor"])
        self.assertEqual([row["status"] for row in approved["entries"]], ["approved"])

    def test_history_search_is_scoped_for_children_display_and_other_households(self):
        chore = self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
            84, title="Read together", start="2026-12-01", repeat="once", routine="anytime",
            assignees=["child"], points=1, approvalRequired=False, checklist=[]))[1]
        self.chores.write(self.engine, self.actor("child"), "chore.complete", chore["id"], self.mutation(
            85, expectedVersion=1, date="2026-12-01", assignedTo="child", expectedScheduleVersion=1))
        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('display','home','display','unused','Display','display')""")

        child = self.chores.load_history(self.engine, self.actor("child"))
        foreign = self.chores.load_history(self.engine, self.actor("foreign"))
        display = self.chores.load_history(self.engine, self.actor("display"))

        self.assertEqual([row["beneficiary"] for row in child["entries"]], ["child"])
        self.assertEqual(foreign["entries"], [])
        self.assertEqual(display["entries"], [])
        with self.assertRaises(self.chores.DomainError) as other_member:
            self.chores.load_history(self.engine, self.actor("child"), member="owner")
        self.assertEqual(other_member.exception.status, 403)

    def test_history_search_rejects_invalid_filter_values_and_cursor_pairs(self):
        invalid_filters = (
            {"date_from": "2026-02-30"}, {"date_to": "not-a-date"},
            {"date_from": "2026-12-03", "date_to": "2026-12-01"},
            {"status": "open"}, {"limit": 0}, {"limit": 101},
            {"cursor": "2026-12-01"}, {"cursor": "2026-12-01:not-a-uuid"},
        )
        for values in invalid_filters:
            with self.subTest(values=values), self.assertRaises(self.chores.DomainError) as invalid:
                self.chores.load_history(self.engine, self.actor(), **values)
            self.assertEqual(invalid.exception.status, 422)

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

    def test_routine_reminder_times_are_configurable_and_reschedule_existing_jobs(self):
        today = datetime.now(ZoneInfo("UTC")).date().isoformat()
        defaults = {"morning": "08:00", "anytime": "09:00", "bedtime": "19:00"}
        self.assertEqual(self.chores.load(self.engine, self.actor())["routineTimes"], defaults)

        chores = {}
        for suffix, routine in enumerate(("morning", "anytime", "bedtime"), start=50):
            _, chore, _ = self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
                suffix, title=f"{routine} reminder", start=today, repeat="daily", routine=routine,
                assignees=["child"], points=0, checklist=[]))
            chores[routine] = chore

        with self.engine.connect() as con:
            original = {routine: con.exec_driver_sql(
                "SELECT due_at FROM scheduled_reminders WHERE household_id='home' AND source_key=?",
                (f"chore.due:{chore['id']}",)).scalar_one() for routine, chore in chores.items()}
        self.assertEqual({routine: value[11:16] for routine, value in original.items()}, defaults)

        custom = {"morning": "07:15", "anytime": "10:30", "bedtime": "20:45"}
        status, saved, _ = self.chores.write(self.engine, self.actor(), "chore.routines.order", None,
            self.mutation(53, expectedVersion=1, order=["bedtime", "morning", "anytime"], reminderTimes=custom))

        self.assertEqual(status, 200)
        self.assertEqual(saved["routineTimes"], custom)
        self.assertEqual(saved["routineOrderVersion"], 2)
        self.assertEqual(self.chores.load(self.engine, self.actor("foreign"))["routineTimes"], defaults)
        with self.engine.connect() as con:
            updated = {routine: con.exec_driver_sql(
                "SELECT due_at FROM scheduled_reminders WHERE household_id='home' AND source_key=?",
                (f"chore.due:{chore['id']}",)).scalar_one() for routine, chore in chores.items()}
            categories = {routine: con.exec_driver_sql(
                "SELECT category FROM scheduled_reminders WHERE household_id='home' AND source_key=?",
                (f"chore.due:{chore['id']}",)).scalar_one() for routine, chore in chores.items()}
        self.assertEqual({routine: value[11:16] for routine, value in updated.items()}, custom)
        self.assertEqual(categories, {"morning": "routine", "anytime": "chore", "bedtime": "routine"})

    def test_routine_reminder_times_reject_invalid_values_and_child_changes(self):
        with self.assertRaises(self.chores.DomainError) as invalid:
            self.chores.write(self.engine, self.actor(), "chore.routines.order", None,
                self.mutation(54, expectedVersion=1, order=["morning", "anytime", "bedtime"],
                              reminderTimes={"morning": "25:00", "anytime": "09:00", "bedtime": "19:00"}))
        self.assertEqual(invalid.exception.status, 422)

        with self.assertRaises(self.chores.DomainError) as denied:
            self.chores.write(self.engine, self.actor("child"), "chore.routines.order", None,
                self.mutation(55, expectedVersion=1, order=["morning", "anytime", "bedtime"],
                              reminderTimes={"morning": "08:00", "anytime": "09:00", "bedtime": "19:00"}))
        self.assertEqual(denied.exception.status, 403)

    def test_routine_reminder_time_moves_forward_through_a_daylight_saving_gap(self):
        user = {**self.actor(), "timezone": "America/Chicago"}
        times = {"morning": "02:30", "anytime": "09:00", "bedtime": "19:00"}
        self.chores.write(self.engine, user, "chore.routines.order", None,
            self.mutation(56, expectedVersion=1, order=["morning", "anytime", "bedtime"], reminderTimes=times))
        _, chore, _ = self.chores.write(self.engine, user, "chore.create", None, self.mutation(
            57, title="DST routine", start="2027-03-14", repeat="once", routine="morning",
            assignees=["child"], points=0, checklist=[]))

        with self.engine.connect() as con:
            due_at, category = con.exec_driver_sql("""SELECT due_at,category FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"chore.due:{chore['id']}",)).one()
        self.assertEqual(due_at, "2027-03-14T08:00:00+00:00")
        self.assertEqual(category, "routine")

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

    def test_pending_chore_approval_notifies_active_adults_and_review_cancels_job(self):
        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('adult','home','adult','unused','Adult','adult'),
                      ('display','home','display','unused','Display','display')""")
        today = datetime.now(ZoneInfo("UTC")).date().isoformat()
        chore = self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
            26, title="Clean the table", start=today, repeat="once", routine="anytime",
            assignees=["child"], points=2, approvalRequired=True, checklist=[]))[1]
        _, pending, _ = self.chores.write(self.engine, self.actor("child"), "chore.complete", chore["id"],
            self.mutation(27, expectedVersion=1, date=today, assignedTo="child",
                          expectedScheduleVersion=1))

        with self.engine.connect() as con:
            due_state, due_signature = con.exec_driver_sql("""SELECT state,source_signature FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"chore.due:{chore['id']}",)).one()
            job = con.exec_driver_sql("""SELECT id,due_at,member_ids,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"reward.approval:{pending['id']}",)).mappings().one()
        self.assertEqual((due_state, due_signature), ("cancelled", None))
        self.assertEqual(job["member_ids"], '["adult","owner"]')
        self.assertEqual(job["state"], "active")
        self.assertNotIn(job["id"], {item["id"] for item in
                                      self.notifications.load(self.engine, self.actor("child"))["reminders"]})
        with self.assertRaises(self.notifications.DomainError) as child_cancel:
            self.notifications.cancel_reminder(self.engine, self.actor("child"), job["id"],
                self.mutation(37, expectedVersion=1))
        self.assertEqual(child_cancel.exception.status, 404)

        result = self.notifications.process_due(self.engine, now=job["due_at"])
        self.assertEqual(result["notificationsCreated"], 2)
        with self.engine.connect() as con:
            recipients = {record[0] for record in con.exec_driver_sql(
                "SELECT user_id FROM notifications WHERE reminder_id=?", (job["id"],)).all()}
        self.assertEqual(recipients, {"owner", "adult"})
        self.chores.write(self.engine, self.actor(), "chore.review", pending["id"], self.mutation(
            28, expectedVersion=pending["version"], approved=True))
        with self.engine.connect() as con:
            state, signature = con.exec_driver_sql("SELECT state,source_signature FROM scheduled_reminders WHERE id=?",
                                                   (job["id"],)).one()
        self.assertEqual(state, "complete")
        self.assertIsNone(signature)

        next_chore = self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
            29, title="Set the table", start=today, repeat="once", routine="anytime",
            assignees=["child"], points=1, approvalRequired=True, checklist=[]))[1]
        _, next_pending, _ = self.chores.write(self.engine, self.actor("child"), "chore.complete", next_chore["id"],
            self.mutation(30, expectedVersion=1, date=today, assignedTo="child",
                          expectedScheduleVersion=1))
        with self.engine.connect() as con:
            next_job = con.exec_driver_sql("""SELECT id,due_at,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"reward.approval:{next_pending['id']}",)).mappings().one()
        self.chores.write(self.engine, self.actor(), "chore.review", next_pending["id"], self.mutation(
            31, expectedVersion=next_pending["version"], approved=False))
        with self.engine.connect() as con:
            self.assertEqual(con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?",
                                                 (next_job["id"],)).scalar_one(), "cancelled")
        self.assertEqual(self.notifications.process_due(self.engine, now=next_job["due_at"])["processed"], 0)

    def test_chore_schedule_creates_completion_aware_recurring_reminder(self):
        today = datetime.now(ZoneInfo("UTC")).date().isoformat()
        chore = self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
            32, title="Feed the cat", start=today, repeat="daily", routine="anytime",
            assignees=["child"], points=0, checklist=[]))[1]
        with self.engine.connect() as con:
            job = con.exec_driver_sql("""SELECT id,due_at,recurrence,member_ids,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"chore.due:{chore['id']}",)).mappings().one()
        self.assertEqual((job["recurrence"], job["member_ids"], job["state"]),
                         ("daily", '["child"]', "active"))

        self.chores.write(self.engine, self.actor("child"), "chore.complete", chore["id"], self.mutation(
            33, expectedVersion=1, date=today, assignedTo="child", expectedScheduleVersion=1))
        first_delivery = self.notifications.process_due(self.engine, now=job["due_at"])
        self.assertEqual(first_delivery["notificationsCreated"], 0)
        with self.engine.connect() as con:
            next_due = con.exec_driver_sql("SELECT due_at FROM scheduled_reminders WHERE id=?", (job["id"],)).scalar_one()
            self.assertEqual(con.exec_driver_sql("SELECT COUNT(*) FROM notifications WHERE reminder_id=?",
                                                 (job["id"],)).scalar_one(), 0)

        next_delivery = self.notifications.process_due(self.engine, now=next_due)
        self.assertEqual(next_delivery["notificationsCreated"], 1)
        with self.engine.connect() as con:
            recipient, category = con.exec_driver_sql("SELECT user_id,category FROM notifications WHERE reminder_id=?",
                                                      (job["id"],)).one()
        self.assertEqual((recipient, category), ("child", "chore"))

    def test_chore_due_reminder_tracks_schedule_edits_and_archive(self):
        today = datetime.now(ZoneInfo("UTC")).date().isoformat()
        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('adult','home','adult','unused','Adult','adult')""")
        chore = self.chores.write(self.engine, self.actor(), "chore.create", None, self.mutation(
            34, title="Take out bins", start=today, repeat="weekly", routine="anytime",
            assignees=["child"], points=0, checklist=[]))[1]
        source_key = f"chore.due:{chore['id']}"
        with self.engine.connect() as con:
            original_due, original_recipients = con.exec_driver_sql(
                "SELECT due_at,member_ids FROM scheduled_reminders WHERE household_id='home' AND source_key=?",
                (source_key,)).one()
        self.assertEqual(original_recipients, '["child"]')

        next_weekday = (datetime.now(ZoneInfo("UTC")).date() + timedelta(days=1)).isoformat()
        updated = self.chores.write(self.engine, self.actor(), "chore.update", chore["id"], self.mutation(
            35, expectedVersion=1, title="Take out bins", start=next_weekday, repeat="weekly", routine="anytime",
            assignees=["adult"], points=0, checklist=[]))[1]
        with self.engine.connect() as con:
            updated_due, updated_recipients, state = con.exec_driver_sql(
                "SELECT due_at,member_ids,state FROM scheduled_reminders WHERE household_id='home' AND source_key=?",
                (source_key,)).one()
        self.assertNotEqual(original_due, updated_due)
        self.assertEqual((updated_recipients, state), ('["adult"]', "active"))

        self.chores.write(self.engine, self.actor(), "chore.archive", chore["id"], self.mutation(
            36, expectedVersion=updated["version"]))
        with self.engine.connect() as con:
            state = con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE household_id='home' AND source_key=?",
                                        (source_key,)).scalar_one()
        self.assertEqual(state, "cancelled")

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
