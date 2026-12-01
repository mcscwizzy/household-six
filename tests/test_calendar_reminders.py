"""Persistent event reminders follow calendar edits, recurrence, and timezone rules."""
from datetime import datetime, timedelta, timezone
import importlib
import tempfile
import unittest
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

from app import database


class CalendarEventRemindersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calendar = importlib.import_module("app.calendar_service")
        cls.notifications = importlib.import_module("app.notifications")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-calendar-reminders-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','America/Chicago'),('other','Other','UTC')")
            connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role,disabled_at)
                VALUES('owner','home','owner','unused','Owner','owner',NULL),
                      ('adult','home','adult','unused','Adult','adult',NULL),
                      ('child','home','child','unused','Child','child',NULL),
                      ('display','home','display','unused','Display','display',NULL),
                      ('disabled','home','disabled','unused','Disabled','adult',CURRENT_TIMESTAMP),
                      ('foreign','other','foreign','unused','Foreign','owner',NULL)""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as connection:
            return dict(connection.exec_driver_sql("""SELECT u.id,u.household_id,u.role,h.timezone
                FROM users u JOIN households h ON h.id=u.household_id WHERE u.id=?""", (member,)).mappings().one())

    @staticmethod
    def mutation(suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    @staticmethod
    def event_times(start):
        end = start + timedelta(hours=1)
        zone = ZoneInfo("America/Chicago")
        return (start.astimezone(zone).replace(tzinfo=None).isoformat(timespec="minutes"),
                end.astimezone(zone).replace(tzinfo=None).isoformat(timespec="minutes"))

    def create_event(self, start, *, assigned_to=None, title="School pickup", suffix=1):
        local_start, local_end = self.event_times(start)
        return self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            suffix, title=title, start=local_start, end=local_end, assignedTo=assigned_to or "",
            timezone="America/Chicago"))[1]

    def source_job(self, event_id):
        with self.engine.connect() as connection:
            return connection.exec_driver_sql("""SELECT id,created_by,title,body,due_at,member_ids,state,source_signature
                FROM scheduled_reminders WHERE household_id='home' AND source_key=?""",
                (f"calendar.event:{event_id}",)).mappings().one_or_none()

    def test_assigned_event_reminds_only_assignee_and_updates_or_cancels_with_event(self):
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(hours=3)
        event = self.create_event(start, assigned_to="child")
        job = self.source_job(event["id"])

        self.assertIsNotNone(job, "creating an event should persist its reminder")
        self.assertEqual(job["due_at"], (start - timedelta(minutes=15)).isoformat())
        self.assertEqual((job["created_by"], job["member_ids"], job["state"]),
                         ("owner", '["child"]', "active"))
        with self.engine.begin() as connection:
            self.calendar.sync_event_reminder(connection, self.actor("foreign"), event["id"], now=start)
        self.assertEqual(self.source_job(event["id"])["state"], "active")
        child_inbox = self.notifications.load(self.engine, self.actor("child"))
        self.assertNotIn(job["id"], {item["id"] for item in child_inbox["reminders"]})
        with self.assertRaises(self.notifications.DomainError) as denied:
            self.notifications.cancel_reminder(self.engine, self.actor("child"), job["id"], {
                "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            })
        self.assertEqual(denied.exception.status, 404)
        self.assertEqual(self.notifications.process_due(self.engine, now=job["due_at"])["notificationsCreated"], 1)
        with self.engine.connect() as connection:
            recipients = connection.exec_driver_sql("SELECT user_id FROM notifications WHERE reminder_id=?",
                                                    (job["id"],)).scalars().all()
        self.assertEqual(recipients, ["child"])

        updated_start = start + timedelta(days=1)
        new_start, new_end = self.event_times(updated_start)
        _, updated, _ = self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], self.mutation(
            2, expectedVersion=event["version"], title="Practice pickup", start=new_start, end=new_end,
            assignedTo="adult", timezone="America/Chicago"))
        updated_job = self.source_job(event["id"])
        self.assertEqual(updated_job["due_at"], (updated_start - timedelta(minutes=15)).isoformat())
        self.assertIn("Practice pickup", updated_job["title"])
        self.assertEqual((updated_job["member_ids"], updated_job["state"]), ('["adult"]', "active"))

        self.calendar.write(self.engine, self.actor(), "calendar.delete", event["id"], self.mutation(
            3, expectedVersion=updated["version"]))
        self.assertEqual(self.source_job(event["id"])["state"], "cancelled")

    def test_unassigned_and_imported_events_target_active_non_display_members(self):
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(hours=3)
        event = self.create_event(start, title="Family dinner", suffix=4)
        job = self.source_job(event["id"])
        self.assertEqual(job["member_ids"], '["adult","child","owner"]')
        self.assertEqual(job["created_by"], "owner")

        imported_start = (start + timedelta(days=1)).strftime("%Y%m%dT%H%M%SZ")
        imported_end = (start + timedelta(days=1, hours=1)).strftime("%Y%m%dT%H%M%SZ")
        ics = "\r\n".join(("BEGIN:VCALENDAR", "VERSION:2.0", "BEGIN:VEVENT", "UID:future-event",
                             "SUMMARY:Imported practice", f"DTSTART:{imported_start}", f"DTEND:{imported_end}",
                             "END:VEVENT", "END:VCALENDAR", ""))
        _, imported, _ = self.calendar.write(self.engine, self.actor(), "calendar.import", None,
                                             self.mutation(5, ics=ics))
        self.assertEqual(imported["created"], 1)
        with self.engine.connect() as connection:
            imported_job = connection.exec_driver_sql("""SELECT r.member_ids,r.due_at
                FROM scheduled_reminders r JOIN items i ON r.source_key='calendar.event:' || i.id
                WHERE i.household_id='home' AND i.title='Imported practice'""").mappings().one()
        self.assertEqual(imported_job["member_ids"], '["adult","child","owner"]')
        self.assertEqual(imported_job["due_at"], (start + timedelta(days=1, minutes=-15)).isoformat())

    def test_short_notice_does_not_claim_the_event_is_fifteen_minutes_away(self):
        event = self.create_event(datetime.now(timezone.utc) + timedelta(minutes=5), suffix=9)
        job = self.source_job(event["id"])
        self.assertEqual(job["body"], "Household calendar reminder.")

    def test_late_worker_skips_timed_occurrences_that_have_already_started(self):
        event_start = datetime(2026, 3, 1, 9, 0)
        event = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            10, title="Sunday practice", start=event_start.isoformat(timespec="minutes"),
            end=(event_start + timedelta(hours=1)).isoformat(timespec="minutes"), timezone="America/Chicago",
            rule="FREQ=WEEKLY;COUNT=2"))[1]
        with self.engine.begin() as connection:
            self.calendar.sync_event_reminder(
                connection, self.actor(), event["id"],
                now=datetime(2026, 3, 1, 7, 0, tzinfo=ZoneInfo("America/Chicago")),
            )
        job = self.source_job(event["id"])
        self.assertEqual(job["due_at"], "2026-03-01T14:45:00+00:00")

        result = self.notifications.process_due(self.engine, now="2026-03-01T15:01:00+00:00")
        self.assertEqual(result["notificationsCreated"], 0)
        self.assertEqual(self.source_job(event["id"])["due_at"], "2026-03-08T13:45:00+00:00")

    def test_recurring_event_skips_exception_and_preserves_local_time_across_dst(self):
        event_start = datetime(2026, 3, 1, 9, 0)
        event = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            6, title="Swim practice", start=event_start.isoformat(timespec="minutes"),
            end=(event_start + timedelta(hours=1)).isoformat(timespec="minutes"), timezone="America/Chicago",
            rule="FREQ=WEEKLY;COUNT=4", exceptions=["2026-03-08"]))[1]
        synthetic_now = datetime(2026, 3, 1, 7, 0, tzinfo=ZoneInfo("America/Chicago"))
        with self.engine.begin() as connection:
            self.calendar.sync_event_reminder(connection, self.actor(), event["id"], now=synthetic_now)
        first = self.source_job(event["id"])
        self.assertEqual(first["due_at"], "2026-03-01T14:45:00+00:00")

        self.notifications.process_due(self.engine, now=first["due_at"])
        second = self.source_job(event["id"])
        self.assertEqual(second["due_at"], "2026-03-15T13:45:00+00:00")
        self.assertIn("2026-03-15T09:00:00-05:00", second["source_signature"])

        # A bounded worker that wakes after this reminder still advances to the
        # next future occurrence instead of replaying the March 15 occurrence.
        self.notifications.process_due(self.engine, now="2026-03-16T20:00:00+00:00")
        third = self.source_job(event["id"])
        self.assertEqual(third["due_at"], "2026-03-22T13:45:00+00:00")

    def test_all_day_event_created_before_nine_am_still_reminds_on_the_event_date(self):
        event = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            7, title="Field trip", start="2026-03-01", end="2026-03-02", allDay=True,
            timezone="America/Chicago"))[1]
        synthetic_now = datetime(2026, 3, 1, 8, 0, tzinfo=ZoneInfo("America/Chicago"))
        with self.engine.begin() as connection:
            self.calendar.sync_event_reminder(connection, self.actor(), event["id"], now=synthetic_now)
        job = self.source_job(event["id"])
        self.assertIsNotNone(job, "a same-day all-day event should not be skipped before the 9 a.m. reminder")
        self.assertEqual(job["due_at"], "2026-03-01T15:00:00+00:00")

        synthetic_now = datetime(2026, 3, 1, 10, 0, tzinfo=ZoneInfo("America/Chicago"))
        with self.engine.begin() as connection:
            self.calendar.sync_event_reminder(connection, self.actor(), event["id"], now=synthetic_now)
        self.assertEqual(self.source_job(event["id"])["due_at"], "2026-03-01T16:00:00+00:00")

    def test_long_daily_series_finds_next_occurrence_after_all_allowed_exceptions(self):
        exceptions = [(datetime(2026, 1, 1) + timedelta(days=offset)).date().isoformat()
                      for offset in range(200)]
        event = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            8, title="Long family event", start="2024-12-31", end="2026-01-01", allDay=True,
            timezone="America/Chicago", rule="FREQ=DAILY;COUNT=1000", exceptions=exceptions))[1]
        self.assertEqual(len(event["exceptions"]), 200)
        self.assertEqual(event["exceptions"][0], "2026-01-01")
        synthetic_now = datetime(2026, 1, 1, 8, 0, tzinfo=ZoneInfo("America/Chicago"))
        with self.engine.begin() as connection:
            self.calendar.sync_event_reminder(connection, self.actor(), event["id"], now=synthetic_now)
        job = self.source_job(event["id"])
        self.assertIsNotNone(job, "the bounded recurrence scan should reach the first non-excluded occurrence")
        self.assertEqual(job["source_signature"], "all-day:2026-07-20")
        self.assertEqual(job["due_at"], "2026-07-20T14:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
