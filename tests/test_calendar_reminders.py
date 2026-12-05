"""Persistent event reminders follow calendar edits, recurrence, and timezone rules."""
from datetime import datetime, timedelta, timezone
import importlib
import json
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
        cls.property_care = importlib.import_module("app.property_care")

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

    def enable_bidirectional_caldav(self):
        with self.engine.begin() as connection:
            calendar_id = connection.exec_driver_sql(
                "SELECT id FROM calendars WHERE household_id='home' AND is_default=1").scalar_one()
            connection.exec_driver_sql("""INSERT INTO calendar_subscriptions
                (id,household_id,calendar_id,name,source_url,source_type,credentials_ciphertext,sync_mode,
                 next_sync_at,created_by)
                VALUES('caldav-write','home',?,'Writable CalDAV','https://calendar.example/dav/',
                       'caldav',X'010203','bidirectional','2099-01-01T00:00:00+00:00','owner')""",
                (calendar_id,))
        return calendar_id

    def outbound_job(self, event_id):
        with self.engine.connect() as connection:
            return connection.exec_driver_sql("""SELECT id,subscription_id,household_id,event_id,external_uid,
                operation,resource_href,expected_etag,payload,status,attempt_count,safe_error_code
                FROM calendar_outbound_jobs WHERE event_id=?""", (event_id,)).mappings().one_or_none()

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

    def test_imported_modified_instance_is_linked_to_its_recurring_source(self):
        ics = "\r\n".join((
            "BEGIN:VCALENDAR", "VERSION:2.0",
            "BEGIN:VEVENT", "UID:weekly-library", "SUMMARY:Library visit",
            "DTSTART;TZID=America/Chicago:20261208T090000", "DTEND;TZID=America/Chicago:20261208T100000",
            "RRULE:FREQ=WEEKLY;COUNT=3", "END:VEVENT",
            "BEGIN:VEVENT", "UID:weekly-library", "RECURRENCE-ID;TZID=America/Chicago:20261215T090000",
            "SUMMARY:Library visit moved", "DESCRIPTION:Use the side entrance.",
            "DTSTART;TZID=America/New_York:20261216T103000", "DTEND;TZID=America/New_York:20261216T113000",
            "END:VEVENT", "END:VCALENDAR", "",
        ))

        request = self.mutation(67, ics=ics)
        _, imported, _ = self.calendar.write(self.engine, self.actor(), "calendar.import", None, request)
        self.assertEqual(imported["created"], 2)
        _, replayed, _ = self.calendar.write(self.engine, self.actor(), "calendar.import", None, request)
        self.assertEqual(replayed["created"], 2)
        loaded = self.calendar.load(self.engine, self.actor(), "2026-12-08", "2026-12-24")
        originals = [event for event in loaded["events"] if event["title"] == "Library visit"]
        moved = [event for event in loaded["events"] if event["title"] == "Library visit moved"]
        self.assertEqual([event["occurrenceDate"] for event in originals], ["2026-12-08", "2026-12-22"])
        self.assertEqual(len(moved), 1)
        self.assertEqual((moved[0]["start"], moved[0]["end"]),
                         ("2026-12-16T10:30:00", "2026-12-16T11:30:00"))
        self.assertEqual(moved[0]["timezone"], "America/New_York")
        self.assertEqual(moved[0]["sourceOccurrenceDate"], "2026-12-15")
        self.assertEqual(moved[0]["details"], "Use the side entrance.")
        exported = self.calendar.Calendar.from_ical(self.calendar.export_ics(self.engine, self.actor()))
        exported_events = exported.walk("VEVENT")
        matching = [part for part in exported_events if str(part.get("UID")) == "weekly-library"]
        self.assertEqual(len(matching), 2)
        master = next(part for part in matching if "RECURRENCE-ID" not in part)
        detached = next(part for part in matching if "RECURRENCE-ID" in part)
        self.assertEqual(detached.decoded("RECURRENCE-ID").date().isoformat(), "2026-12-15")
        self.assertNotIn("EXDATE", master)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT count(*) FROM items WHERE household_id='home' AND kind='event'").scalar_one(), 2)

    def test_modified_instance_without_master_is_rejected_without_partial_import(self):
        ics = "\r\n".join((
            "BEGIN:VCALENDAR", "VERSION:2.0", "BEGIN:VEVENT", "UID:orphan-series",
            "RECURRENCE-ID;TZID=America/Chicago:20261215T090000", "SUMMARY:Moved",
            "DTSTART;TZID=America/Chicago:20261216T103000", "DTEND;TZID=America/Chicago:20261216T113000",
            "END:VEVENT", "END:VCALENDAR", "",
        ))

        with self.assertRaises(self.calendar.DomainError) as rejected:
            self.calendar.write(self.engine, self.actor(), "calendar.import", None,
                                self.mutation(68, ics=ics))
        self.assertEqual(rejected.exception.status, 422)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT count(*) FROM items WHERE household_id='home' AND kind='event'").scalar_one(), 0)

    def test_this_and_future_recurrence_id_range_is_rejected_without_partial_import(self):
        ics = "\r\n".join((
            "BEGIN:VCALENDAR", "VERSION:2.0",
            "BEGIN:VEVENT", "UID:weekly-range", "SUMMARY:Library visit",
            "DTSTART;TZID=America/Chicago:20261208T090000", "DTEND;TZID=America/Chicago:20261208T100000",
            "RRULE:FREQ=WEEKLY;COUNT=3", "END:VEVENT",
            "BEGIN:VEVENT", "UID:weekly-range", "RECURRENCE-ID;RANGE=THISANDFUTURE;TZID=America/Chicago:20261215T090000",
            "SUMMARY:Later visits moved", "DTSTART;TZID=America/Chicago:20261215T103000",
            "DTEND;TZID=America/Chicago:20261215T113000", "END:VEVENT",
            "END:VCALENDAR", "",
        ))

        with self.assertRaises(self.calendar.DomainError) as rejected:
            self.calendar.write(self.engine, self.actor(), "calendar.import", None,
                                self.mutation(69, ics=ics))
        self.assertEqual(rejected.exception.status, 422)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT count(*) FROM items WHERE household_id='home' AND kind='event'").scalar_one(), 0)

    def test_modified_occurrence_must_match_a_scheduled_recurrence(self):
        ics = "\r\n".join((
            "BEGIN:VCALENDAR", "VERSION:2.0",
            "BEGIN:VEVENT", "UID:weekly-mismatch", "SUMMARY:Library visit",
            "DTSTART;TZID=America/Chicago:20261208T090000", "DTEND;TZID=America/Chicago:20261208T100000",
            "RRULE:FREQ=WEEKLY;COUNT=3", "END:VEVENT",
            "BEGIN:VEVENT", "UID:weekly-mismatch", "RECURRENCE-ID;TZID=America/Chicago:20261216T090000",
            "SUMMARY:Moved", "DTSTART;TZID=America/Chicago:20261217T103000",
            "DTEND;TZID=America/Chicago:20261217T113000", "END:VEVENT",
            "END:VCALENDAR", "",
        ))

        with self.assertRaises(self.calendar.DomainError) as rejected:
            self.calendar.write(self.engine, self.actor(), "calendar.import", None,
                                self.mutation(70, ics=ics))
        self.assertEqual(rejected.exception.status, 409)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT count(*) FROM items WHERE household_id='home' AND kind='event'").scalar_one(), 0)

    def test_modified_occurrence_cannot_target_a_daylight_saving_gap(self):
        ics = "\r\n".join((
            "BEGIN:VCALENDAR", "VERSION:2.0",
            "BEGIN:VEVENT", "UID:weekly-gap", "SUMMARY:Early practice",
            "DTSTART;TZID=America/Chicago:20270307T023000", "DTEND;TZID=America/Chicago:20270307T033000",
            "RRULE:FREQ=WEEKLY;COUNT=3", "END:VEVENT",
            "BEGIN:VEVENT", "UID:weekly-gap", "RECURRENCE-ID;TZID=America/Chicago:20270314T023000",
            "SUMMARY:Moved practice", "DTSTART;TZID=America/Chicago:20270314T040000",
            "DTEND;TZID=America/Chicago:20270314T050000", "END:VEVENT",
            "END:VCALENDAR", "",
        ))

        with self.assertRaises(self.calendar.DomainError) as rejected:
            self.calendar.write(self.engine, self.actor(), "calendar.import", None,
                                self.mutation(73, ics=ics))
        self.assertEqual(rejected.exception.status, 409)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT count(*) FROM items WHERE household_id='home' AND kind='event'").scalar_one(), 0)

    def test_event_category_persists_for_recurring_birthdays_and_ical_exchange(self):
        _, birthday, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            74, title="Grandma's birthday", details="", start="2027-01-02", end="2027-01-03",
            allDay=True, assignedTo="", timezone="America/Chicago", repeat="yearly", category="birthday"))
        self.assertEqual(birthday["category"], "birthday")
        exported = self.calendar.Calendar.from_ical(self.calendar.export_ics(self.engine, self.actor()))
        birthday_ics = next(event for event in exported.walk("VEVENT") if str(event.get("SUMMARY")) == "Grandma's birthday")
        self.assertEqual(birthday_ics.get("CATEGORIES").to_ical().decode("ascii").casefold(), "birthday")

        imported_ics = "\r\n".join((
            "BEGIN:VCALENDAR", "VERSION:2.0", "BEGIN:VEVENT", "UID:school-event",
            "SUMMARY:First day of school", "CATEGORIES:SCHOOL", "DTSTART;VALUE=DATE:20270823",
            "DTEND;VALUE=DATE:20270824", "END:VEVENT", "END:VCALENDAR", "",
        ))
        _, result, _ = self.calendar.write(self.engine, self.actor(), "calendar.import", None,
                                           self.mutation(75, ics=imported_ics))
        self.assertEqual(result["created"], 1)
        imported = self.calendar.load(self.engine, self.actor(), "2027-08-23", "2027-08-24")
        school = next(event for event in imported["events"] if event["title"] == "First day of school")
        self.assertEqual(school["category"], "school")

    def test_calendar_rejects_unknown_event_category(self):
        with self.assertRaises(self.calendar.DomainError) as rejected:
            self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
                76, title="Private note", details="", start="2027-01-02", end="2027-01-03",
                allDay=True, assignedTo="", timezone="America/Chicago", category="medical"))
        self.assertEqual(rejected.exception.status, 422)

    def test_bidirectional_caldav_event_create_and_edit_queue_latest_conditional_snapshot(self):
        calendar_id = self.enable_bidirectional_caldav()
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=4)
        local_start, local_end = self.event_times(start)
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None,
            self.mutation(91, title="Family dinner", start=local_start, end=local_end,
                          timezone="America/Chicago", calendarId=calendar_id))
        job = self.outbound_job(event["id"])
        self.assertIsNotNone(job)
        self.assertEqual(tuple(job[key] for key in ("subscription_id", "household_id", "event_id", "operation",
                                                     "status", "attempt_count")),
                         ("caldav-write", "home", event["id"], "put", "pending", 0))
        self.assertEqual(job["external_uid"], f"{event['id']}@household-six.local")
        self.assertEqual(job["resource_href"], f"household-six-{event['id']}.ics")
        self.assertIsNone(job["expected_etag"])
        parsed = self.calendar.read_ics(bytes(job["payload"]).decode("utf-8"), ZoneInfo("America/Chicago"))
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0][1]["title"], "Family dinner")

        updated_start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=5)
        new_start, new_end = self.event_times(updated_start)
        self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"],
            self.mutation(92, expectedVersion=event["version"], title="Updated family dinner",
                          start=new_start, end=new_end, timezone="America/Chicago", calendarId=calendar_id))
        updated = self.outbound_job(event["id"])
        parsed_update = self.calendar.read_ics(bytes(updated["payload"]).decode("utf-8"), ZoneInfo("America/Chicago"))
        self.assertEqual(updated["status"], "pending")
        self.assertEqual(parsed_update[0][1]["title"], "Updated family dinner")
        with self.engine.connect() as connection:
            origin = connection.exec_driver_sql("""SELECT origin FROM calendar_subscription_events
                WHERE subscription_id='caldav-write' AND event_id=?""", (event["id"],)).scalar_one()
        self.assertEqual(origin, "local")

    def test_bidirectional_caldav_delete_cancels_unsent_create_without_remote_delete(self):
        calendar_id = self.enable_bidirectional_caldav()
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=3)
        local_start, local_end = self.event_times(start)
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None,
            self.mutation(93, title="Cancel before sync", start=local_start, end=local_end,
                          timezone="America/Chicago", calendarId=calendar_id))
        self.calendar.write(self.engine, self.actor(), "calendar.delete", event["id"],
            self.mutation(94, expectedVersion=event["version"]))
        self.assertIsNone(self.outbound_job(event["id"]))
        with self.engine.connect() as connection:
            mappings = connection.exec_driver_sql("""SELECT count(*) FROM calendar_subscription_events
                WHERE subscription_id='caldav-write' AND event_id=?""", (event["id"],)).scalar_one()
        self.assertEqual(mappings, 0)

    def test_outbound_worker_skips_job_linked_to_another_household_event(self):
        import importlib
        from unittest.mock import patch

        subscriptions = importlib.import_module("app.calendar_subscriptions")
        self.enable_bidirectional_caldav()
        with self.engine.connect() as connection:
            foreign_calendar_id = connection.exec_driver_sql(
                "SELECT id FROM calendars WHERE household_id='other' AND is_default=1").scalar_one()
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=6)
        local_start, local_end = self.event_times(start)
        _status, foreign_event, _receipt = self.calendar.write(
            self.engine, self.actor("foreign"), "calendar.create", None,
            self.mutation(117, title="Foreign household event secret", start=local_start, end=local_end,
                          timezone="America/Chicago", calendarId=foreign_calendar_id))
        moment = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(minutes=3)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER calendar_outbound_job_insert")
            connection.exec_driver_sql("DROP TRIGGER calendar_outbound_job_update")
            connection.exec_driver_sql("""INSERT INTO calendar_outbound_jobs
                (id,subscription_id,household_id,event_id,external_uid,operation,resource_href,payload,
                 next_attempt_at)
                VALUES('corrupt-foreign-event','caldav-write','home',?,'foreign-event@example.test',
                       'put','/dav/foreign-event.ics',?,?)""",
                (foreign_event["id"],
                 b"BEGIN:VCALENDAR\r\nSUMMARY:Foreign household event secret\r\nEND:VCALENDAR\r\n",
                 moment.isoformat()))

        writes = []

        def writer(base, href, username, password, *, method, body, etag):
            writes.append((base, href, username, password, method, bytes(body), etag))
            return subscriptions.FeedResponse(201, b"", '"server-v1"', None)

        with patch.object(subscriptions, "decrypt_caldav_credentials", return_value=("family", "app-password")):
            result = subscriptions.process_outbound_due(self.engine, now=moment, writer=writer)

        with self.engine.connect() as connection:
            job = connection.exec_driver_sql("""SELECT household_id,event_id,status,attempt_count
                FROM calendar_outbound_jobs WHERE id='corrupt-foreign-event'""").one()
        self.assertEqual(result, [])
        self.assertEqual(writes, [])
        self.assertEqual(tuple(job), ("home", foreign_event["id"], "pending", 0))

    def test_bidirectional_caldav_worker_persists_success_etag_and_conflicts(self):
        import importlib
        from unittest.mock import patch

        subscriptions = importlib.import_module("app.calendar_subscriptions")
        calendar_id = self.enable_bidirectional_caldav()
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=6)
        local_start, local_end = self.event_times(start)
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None,
            self.mutation(95, title="Provider controlled event", start=local_start, end=local_end,
                          timezone="America/Chicago", calendarId=calendar_id))
        moment = datetime.now(timezone.utc) + timedelta(minutes=3)
        writes = []

        def accepted(base, href, username, password, *, method, body, etag):
            writes.append((base, href, username, password, method, body, etag))
            return subscriptions.FeedResponse(201, b"", '"server-v1"', None)

        with patch.object(subscriptions, "decrypt_caldav_credentials", return_value=("family", "app-password")):
            result = subscriptions.process_outbound_due(self.engine, now=moment, writer=accepted)
        self.assertEqual(result, [{"id": self.outbound_job(event["id"])["id"], "status": "complete"}])
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][4], "PUT")
        self.assertIsNone(writes[0][6])
        with self.engine.connect() as connection:
            job = connection.exec_driver_sql("""SELECT status,attempt_count,last_remote_etag
                FROM calendar_outbound_jobs WHERE event_id=?""", (event["id"],)).one()
            mapping = connection.exec_driver_sql("""SELECT remote_etag,origin FROM calendar_subscription_events
                WHERE subscription_id='caldav-write' AND event_id=? AND recurrence_id=''""",
                (event["id"],)).one()
        self.assertEqual(tuple(job), ("complete", 1, '"server-v1"'))
        self.assertEqual(tuple(mapping), ('"server-v1"', "local"))

        new_start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=7)
        new_local_start, new_local_end = self.event_times(new_start)
        self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"],
            self.mutation(96, expectedVersion=event["version"], title="Local edit", start=new_local_start,
                          end=new_local_end, timezone="America/Chicago", calendarId=calendar_id))

        def rejected(*_args, **_kwargs):
            return subscriptions.FeedResponse(412, b"", None, None)

        with patch.object(subscriptions, "decrypt_caldav_credentials", return_value=("family", "app-password")):
            conflict = subscriptions.process_outbound_due(self.engine, now=moment + timedelta(minutes=1), writer=rejected)
        self.assertEqual(conflict[0]["status"], "conflict")
        with self.engine.connect() as connection:
            job = connection.exec_driver_sql("""SELECT status,safe_error_code,expected_etag
                FROM calendar_outbound_jobs WHERE event_id=?""", (event["id"],)).one()
            saved_title = connection.exec_driver_sql("SELECT title FROM items WHERE id=?", (event["id"],)).scalar_one()
        self.assertEqual(tuple(job), ("conflict", "precondition_failed", '"server-v1"'))
        self.assertEqual(saved_title, "Local edit")

    def test_restarted_caldav_worker_recovers_an_expired_durable_claim(self):
        import importlib
        from unittest.mock import patch

        subscriptions = importlib.import_module("app.calendar_subscriptions")
        calendar_id = self.enable_bidirectional_caldav()
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=6)
        local_start, local_end = self.event_times(start)
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None,
            self.mutation(102, title="Recover after restart", start=local_start, end=local_end,
                          timezone="America/Chicago", calendarId=calendar_id))
        job = self.outbound_job(event["id"])
        moment = datetime.now(timezone.utc).replace(microsecond=0)
        lease = moment + timedelta(minutes=2)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""UPDATE calendar_outbound_jobs SET status='retrying',
                attempt_count=1,next_attempt_at=?,safe_error_code=NULL WHERE id=? AND household_id='home'""",
                (lease.isoformat(), job["id"]))

        # A replacement worker uses only the durable job row; no in-memory claim is needed.
        self.engine.dispose()
        database.engine.cache_clear()
        restarted_engine = database.engine(self.path)
        writes = []

        def accepted(base, href, username, password, *, method, body, etag):
            writes.append((method, etag, bytes(body)))
            return subscriptions.FeedResponse(201, b"", '"recovered-v1"', None)

        with patch.object(subscriptions, "decrypt_caldav_credentials", return_value=("family", "app-password")):
            early = subscriptions.process_outbound_due(restarted_engine, now=lease - timedelta(seconds=1),
                                                        writer=accepted)
            recovered = subscriptions.process_outbound_due(restarted_engine, now=lease, writer=accepted)

        self.assertEqual(early, [])
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][:2], ("PUT", None))
        self.assertIn(b"SUMMARY:Recover after restart", writes[0][2])
        self.assertEqual(recovered, [{"id": job["id"], "status": "complete"}])
        with restarted_engine.connect() as connection:
            persisted = connection.exec_driver_sql("""SELECT status,attempt_count,last_remote_etag
                FROM calendar_outbound_jobs WHERE id=? AND household_id='home'""", (job["id"],)).one()
        self.assertEqual(tuple(persisted), ("complete", 2, '"recovered-v1"'))

    def test_bidirectional_caldav_reconcile_preserves_local_edits_as_resolvable_conflicts(self):
        import importlib
        from unittest.mock import patch

        subscriptions = importlib.import_module("app.calendar_subscriptions")
        calendar_id = self.enable_bidirectional_caldav()
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=8)
        local_start, local_end = self.event_times(start)
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None,
            self.mutation(97, title="Local calendar title", start=local_start, end=local_end,
                          timezone="America/Chicago", calendarId=calendar_id))
        job = self.outbound_job(event["id"])
        remote_ics = bytes(job["payload"]).replace(b"SUMMARY:Local calendar title", b"SUMMARY:Remote calendar title")
        uid = job["external_uid"]
        moment = datetime.now(timezone.utc) + timedelta(minutes=5)
        response = subscriptions.FeedResponse(200, remote_ics, None, None,
            {uid: {"href": job["resource_href"], "etag": '"remote-v2"'}})
        with patch.object(subscriptions, "decrypt_caldav_credentials", return_value=("family", "app-password")):
            result = subscriptions.sync_subscription(self.engine, "caldav-write", household_id="home",
                caldav_fetcher=lambda *_args: response, now=moment)
        self.assertEqual(result["status"], "synced")
        with self.engine.connect() as connection:
            current_title = connection.exec_driver_sql("SELECT title FROM items WHERE id=?", (event["id"],)).scalar_one()
            conflict = connection.exec_driver_sql("""SELECT status,safe_error_code,last_remote_etag,
                remote_payload FROM calendar_outbound_jobs WHERE event_id=?""", (event["id"],)).one()
            etag = connection.exec_driver_sql("""SELECT remote_etag FROM calendar_subscription_events
                WHERE subscription_id='caldav-write' AND event_id=? AND recurrence_id=''""",
                (event["id"],)).scalar_one()
        self.assertEqual(current_title, "Local calendar title")
        self.assertEqual(tuple(conflict[:3]), ("conflict", "precondition_failed", '"remote-v2"'))
        self.assertEqual(json.loads(bytes(conflict[3]).decode("utf-8"))["master"]["title"], "Remote calendar title")
        self.assertEqual(etag, '"remote-v2"')
        conflict_rows = subscriptions.load_outbound_conflicts(self.engine, self.actor("adult"), "caldav-write")["conflicts"]
        self.assertEqual(conflict_rows[0]["remoteTitle"], "Remote calendar title")
        with self.assertRaises(subscriptions.DomainError) as denied:
            subscriptions.load_outbound_conflicts(self.engine, self.actor("child"), "caldav-write")
        self.assertEqual(denied.exception.status, 403)
        resolution = subscriptions.resolve_outbound_conflict(self.engine, self.actor("adult"),
            "caldav-write", conflict_rows[0]["id"], {"mutationId": str(uuid.uuid4()),
                "choice": "keep_local", "expectedVersion": event["version"]})
        self.assertEqual(resolution["status"], "pending")
        with self.engine.connect() as connection:
            retry = connection.exec_driver_sql("""SELECT status,expected_etag,safe_error_code
                FROM calendar_outbound_jobs WHERE event_id=?""", (event["id"],)).one()
        self.assertEqual(tuple(retry), ("pending", '"remote-v2"', None))

    def test_bidirectional_caldav_adult_can_explicitly_apply_remote_conflict_version(self):
        import importlib
        from unittest.mock import patch

        subscriptions = importlib.import_module("app.calendar_subscriptions")
        calendar_id = self.enable_bidirectional_caldav()
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=10)
        local_start, local_end = self.event_times(start)
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None,
            self.mutation(99, title="Keep remote choice", start=local_start, end=local_end,
                          timezone="America/Chicago", calendarId=calendar_id))
        job = self.outbound_job(event["id"])
        body = bytes(job["payload"]).replace(b"SUMMARY:Keep remote choice", b"SUMMARY:Use remote title")
        response = subscriptions.FeedResponse(200, body, None, None,
            {job["external_uid"]: {"href": job["resource_href"], "etag": '"remote-v4"'}})
        with patch.object(subscriptions, "decrypt_caldav_credentials", return_value=("family", "app-password")):
            subscriptions.sync_subscription(self.engine, "caldav-write", household_id="home",
                caldav_fetcher=lambda *_args: response, now=datetime.now(timezone.utc)+timedelta(minutes=7))
        conflict = subscriptions.load_outbound_conflicts(self.engine, self.actor(), "caldav-write")["conflicts"][0]
        resolved = subscriptions.resolve_outbound_conflict(self.engine, self.actor(), "caldav-write", conflict["id"],
            {"mutationId": str(uuid.uuid4()), "choice": "use_remote",
             "expectedVersion": event["version"]})
        self.assertEqual(resolved["status"], "complete")
        with self.engine.connect() as connection:
            title = connection.exec_driver_sql("SELECT title FROM items WHERE id=?", (event["id"],)).scalar_one()
            state = connection.exec_driver_sql("""SELECT status,safe_error_code FROM calendar_outbound_jobs
                WHERE event_id=?""", (event["id"],)).one()
        self.assertEqual(title, "Use remote title")
        self.assertEqual(tuple(state), ("complete", None))

    def test_bidirectional_caldav_matching_remote_snapshot_completes_a_timed_out_local_write(self):
        import importlib
        from unittest.mock import patch

        subscriptions = importlib.import_module("app.calendar_subscriptions")
        calendar_id = self.enable_bidirectional_caldav()
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=9)
        local_start, local_end = self.event_times(start)
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None,
            self.mutation(98, title="Already remote", start=local_start, end=local_end,
                          timezone="America/Chicago", calendarId=calendar_id))
        job = self.outbound_job(event["id"])
        response = subscriptions.FeedResponse(200, bytes(job["payload"]), None, None,
            {job["external_uid"]: {"href": job["resource_href"], "etag": '"remote-v3"'}})
        moment = datetime.now(timezone.utc) + timedelta(minutes=6)
        with patch.object(subscriptions, "decrypt_caldav_credentials", return_value=("family", "app-password")):
            subscriptions.sync_subscription(self.engine, "caldav-write", household_id="home",
                caldav_fetcher=lambda *_args: response, now=moment)
        with self.engine.connect() as connection:
            status = connection.exec_driver_sql("SELECT status FROM calendar_outbound_jobs WHERE event_id=?",
                                                (event["id"],)).scalar_one()
        self.assertEqual(status, "complete")

    def test_legacy_calendar_update_without_category_preserves_existing_category(self):
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            77, title="Family birthday", details="", start="2027-01-02", end="2027-01-03",
            allDay=True, assignedTo="", timezone="America/Chicago", category="birthday"))
        _, updated, _ = self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], self.mutation(
            78, expectedVersion=event["version"], title="Updated birthday", details="", start="2027-01-02",
            end="2027-01-03", allDay=True, assignedTo="", timezone="America/Chicago"))
        self.assertEqual(updated["category"], "birthday")

    def test_legacy_occurrence_edit_without_category_preserves_series_category(self):
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            79, title="Family birthdays", details="", start="2027-01-02", end="2027-01-03",
            allDay=True, assignedTo="", timezone="America/Chicago", repeat="weekly", category="birthday"))
        _, updated, _ = self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], self.mutation(
            80, expectedVersion=event["version"], scope="occurrence", occurrenceDate="2027-01-09",
            title="Birthday moved", details="", start="2027-01-09", end="2027-01-10", allDay=True,
            assignedTo="", timezone="America/Chicago"))
        self.assertEqual(updated["category"], "birthday")

    def test_legacy_future_series_edit_without_category_preserves_series_category(self):
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            81, title="Family birthdays", details="", start="2027-01-02", end="2027-01-03",
            allDay=True, assignedTo="", timezone="America/Chicago", repeat="weekly", category="birthday"))
        _, updated, _ = self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], self.mutation(
            82, expectedVersion=event["version"], scope="future", occurrenceDate="2027-01-09",
            title="Future birthdays", details="", start="2027-01-09", end="2027-01-10", allDay=True,
            assignedTo="", timezone="America/Chicago", rule="FREQ=WEEKLY;COUNT=2", exceptions=[]))
        self.assertEqual(updated["category"], "birthday")

    def test_calendar_category_migration_preserves_existing_events(self):
        from alembic import command, config

        temp = tempfile.TemporaryDirectory(prefix="household-six-calendar-category-migration-")
        path = Path(temp.name) / "legacy.sqlite3"
        settings = config.Config()
        settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
        engine = database.engine(path)
        try:
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.upgrade(settings, "039_calendar_event_categories")
                connection.commit()
            with engine.begin() as connection:
                connection.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home')")
                connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                    VALUES('owner','home','owner','unused','Owner','owner')""")
                connection.exec_driver_sql("""INSERT INTO items(id,household_id,kind,title,created_by)
                    VALUES('old-event','home','event','Anniversary','owner')""")
                connection.exec_driver_sql("""INSERT INTO calendar_events(item_id,household_id,starts_at,ends_at,all_day)
                    VALUES('old-event','home','2026-12-01','2026-12-02',1)""")
            database.migrate(path)
            with engine.connect() as connection:
                migrated = connection.exec_driver_sql("""SELECT i.id,i.title,c.category,c.calendar_id,k.name AS calendar_name
                    FROM items i JOIN calendar_events c ON c.item_id=i.id
                    JOIN calendars k ON k.id=c.calendar_id AND k.household_id=c.household_id
                    WHERE i.id='old-event'""").mappings().one()
            self.assertEqual((migrated["id"], migrated["title"], migrated["category"], migrated["calendar_name"]),
                             ("old-event", "Anniversary", "general", "Family"))
            self.assertTrue(migrated["calendar_id"])
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.downgrade(settings, "039_calendar_event_categories")
                connection.commit()
            with engine.connect() as connection:
                columns = {item["name"] for item in connection.exec_driver_sql("PRAGMA table_info(calendar_events)").mappings()}
                self.assertNotIn("calendar_id", columns)
                self.assertEqual(connection.exec_driver_sql("SELECT title FROM items WHERE id='old-event'").scalar_one(),
                                 "Anniversary")
                self.assertEqual(connection.exec_driver_sql("SELECT count(*) FROM schema_migrations WHERE version=40").scalar_one(), 0)
        finally:
            database.engine.cache_clear()
            temp.cleanup()

    def test_calendars_are_household_scoped_and_events_can_be_assigned(self):
        family = self.calendar.list_calendars(self.engine, self.actor())
        foreign = self.calendar.list_calendars(self.engine, self.actor("foreign"))
        self.assertEqual([item["name"] for item in family], ["Family"])
        self.assertEqual([item["name"] for item in foreign], ["Family"])
        self.assertNotEqual(family[0]["id"], foreign[0]["id"])

        _, school, _ = self.calendar.write(self.engine, self.actor(), "calendar.collection.create", None,
                                           self.mutation(83, name="School", color="#54768C"))
        _, replayed_school, _ = self.calendar.write(self.engine, self.actor(), "calendar.collection.create", None,
                                                   self.mutation(83, name="School", color="#54768C"))
        self.assertEqual(replayed_school, school)
        with self.assertRaises(self.calendar.DomainError) as duplicate:
            self.calendar.write(self.engine, self.actor(), "calendar.collection.create", None,
                                self.mutation(87, name="school", color="#54768C"))
        self.assertEqual(duplicate.exception.status, 409)
        for suffix, payload in ((89, {"name": "Bad color", "color": "red"}),
                                 (90, {"name": "Unknown field", "color": "#54768C", "role": "owner"})):
            with self.assertRaises(self.calendar.DomainError) as malformed:
                self.calendar.write(self.engine, self.actor(), "calendar.collection.create", None,
                                    self.mutation(suffix, **payload))
            self.assertEqual(malformed.exception.status, 422)
        _, event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            84, title="First day", details="", start="2027-08-23", end="2027-08-24", allDay=True,
            assignedTo="", timezone="America/Chicago", calendarId=school["id"]))
        self.assertEqual((event["calendarId"], event["calendarName"]), (school["id"], "School"))
        filtered = self.calendar.load(self.engine, self.actor(), "2027-08-23", "2027-08-24", calendar_id=school["id"])
        self.assertEqual([item["title"] for item in filtered["events"]], ["First day"])
        self.assertEqual([item["name"] for item in filtered["calendars"]], ["Family", "School"])
        with self.assertRaises(self.calendar.DomainError) as hidden:
            self.calendar.load(self.engine, self.actor("foreign"), "2027-08-23", "2027-08-24", calendar_id=school["id"])
        self.assertEqual(hidden.exception.status, 404)

        external = "\r\n".join(("BEGIN:VCALENDAR", "VERSION:2.0", "BEGIN:VEVENT", "UID:calendar-name-test",
            "SUMMARY:School concert", "DTSTART;VALUE=DATE:20270824", "DTEND;VALUE=DATE:20270825",
            "X-HOUSEHOLD-SIX-CALENDAR:School", "END:VEVENT", "END:VCALENDAR", ""))
        _, imported, _ = self.calendar.write(self.engine, self.actor(), "calendar.import", None,
                                             self.mutation(88, ics=external))
        self.assertEqual(imported["created"], 1)
        imported_event = next(item for item in self.calendar.load(self.engine, self.actor(), "2027-08-24", "2027-08-25")["events"]
                              if item["title"] == "School concert")
        self.assertEqual(imported_event["calendarId"], school["id"])

        exported = self.calendar.Calendar.from_ical(self.calendar.export_ics(self.engine, self.actor()))
        exported_school = next(item for item in exported.walk("VEVENT") if str(item.get("SUMMARY")) == "First day")
        self.assertEqual(str(exported_school.get("X-HOUSEHOLD-SIX-CALENDAR")), "School")

        with self.assertRaises(self.calendar.DomainError) as rejected:
            self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
                85, title="Foreign calendar event", details="", start="2027-08-23", end="2027-08-24",
                allDay=True, assignedTo="", timezone="America/Chicago", calendarId=foreign[0]["id"]))
        self.assertEqual(rejected.exception.status, 422)
        with self.assertRaises(self.calendar.DomainError) as denied:
            self.calendar.write(self.engine, self.actor("child"), "calendar.collection.create", None,
                                self.mutation(86, name="Children", color="#9B6B72"))
        self.assertEqual(denied.exception.status, 403)

    def test_maintenance_calendar_overlay_is_derived_scoped_and_read_only(self):
        due = datetime.now(ZoneInfo("America/Chicago")).date() + timedelta(days=4)
        due_end = due + timedelta(days=1)
        status, schedule, _ = self.property_care.write(self.engine, self.actor(), "maintenance.create", None,
            self.mutation(150, title="Replace furnace filter", assetTitle="Upstairs furnace", category="hvac",
                          frequency="quarterly", intervalCount=1, dueOn=due.isoformat(), assignedTo="child",
                          estimatedCostCents=8400, instructions="Private instructions", assetNotes="Private notes"))
        self.assertEqual(status, 201)

        default = self.calendar.load(self.engine, self.actor(), due.isoformat(), due_end.isoformat())
        self.assertFalse(any(item.get("sourceType") == "maintenance" for item in default["events"]))
        result = self.calendar.load(self.engine, self.actor(), due.isoformat(), due_end.isoformat(),
                                    include_maintenance=True)
        events = [item for item in result["events"] if item.get("sourceType") == "maintenance"]
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual((event["sourceId"], event["title"], event["category"], event["readOnly"]),
                         (schedule["id"], "Replace furnace filter", "maintenance", True))
        self.assertEqual((event["allDay"], event["occurrenceStart"], event["occurrenceEnd"]),
                         (True, due.isoformat(), due_end.isoformat()))
        self.assertEqual(event["memberName"], "Child")
        self.assertFalse(any(key in event for key in ("estimatedCostCents", "instructions", "assetNotes")))
        self.assertNotIn("Private", json.dumps(event))

        outside = self.calendar.load(self.engine, self.actor(), due_end.isoformat(),
                                     (due_end + timedelta(days=1)).isoformat(), include_maintenance=True)
        self.assertFalse(any(item.get("sourceType") == "maintenance" for item in outside["events"]))
        unassigned = self.calendar.load(self.engine, self.actor(), due.isoformat(), due_end.isoformat(),
                                        member="owner", include_maintenance=True)
        self.assertFalse(any(item.get("sourceType") == "maintenance" for item in unassigned["events"]))
        assigned = self.calendar.load(self.engine, self.actor(), due.isoformat(), due_end.isoformat(),
                                      member="child", include_maintenance=True)
        self.assertEqual([item["sourceId"] for item in assigned["events"] if item.get("sourceType") == "maintenance"],
                         [schedule["id"]])
        _, school, _ = self.calendar.write(self.engine, self.actor(), "calendar.collection.create", None,
                                           self.mutation(151, name="School", color="#54768C"))
        filtered = self.calendar.load(self.engine, self.actor(), due.isoformat(), due_end.isoformat(),
                                      calendar_id=school["id"], include_maintenance=True)
        self.assertFalse(any(item.get("sourceType") == "maintenance" for item in filtered["events"]))
        foreign = self.calendar.load(self.engine, self.actor("foreign"), due.isoformat(), due_end.isoformat(),
                                     include_maintenance=True)
        self.assertFalse(any(item.get("sourceType") == "maintenance" for item in foreign["events"]))
        self.assertNotIn("Replace furnace filter", self.calendar.export_ics(self.engine, self.actor()).decode("utf-8"))
        with self.engine.connect() as connection:
            persisted_events = connection.exec_driver_sql(
                "SELECT COUNT(*) FROM items WHERE household_id='home' AND kind='event' AND title='Replace furnace filter'").scalar_one()
        self.assertEqual(persisted_events, 0)

    def test_same_imported_uid_is_household_scoped(self):
        ics = "\r\n".join((
            "BEGIN:VCALENDAR", "VERSION:2.0", "BEGIN:VEVENT", "UID:shared-calendar-id",
            "SUMMARY:Household meeting", "DTSTART;VALUE=DATE:20261220", "DTEND;VALUE=DATE:20261221",
            "END:VEVENT", "END:VCALENDAR", "",
        ))
        _, home_result, _ = self.calendar.write(self.engine, self.actor("owner"), "calendar.import", None,
                                                self.mutation(71, ics=ics))
        _, other_result, _ = self.calendar.write(self.engine, self.actor("foreign"), "calendar.import", None,
                                                 self.mutation(72, ics=ics))
        self.assertEqual((home_result["created"], other_result["created"]), (1, 1))
        with self.engine.connect() as connection:
            counts = connection.exec_driver_sql("SELECT household_id,count(*) FROM items WHERE kind='event' GROUP BY household_id ORDER BY household_id").all()
        self.assertEqual([(row[0], row[1]) for row in counts], [("home", 1), ("other", 1)])

    def test_short_notice_does_not_claim_the_event_is_fifteen_minutes_away(self):
        event = self.create_event(datetime.now(timezone.utc) + timedelta(minutes=5), suffix=9)
        job = self.source_job(event["id"])
        self.assertEqual(job["body"], "Household calendar reminder.")

    def test_editing_one_recurring_occurrence_keeps_the_series_and_replays_once(self):
        event_start = datetime(2026, 12, 8, 9, 0, tzinfo=ZoneInfo("America/Chicago"))
        start, end = self.event_times(event_start)
        event = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            40, title="Library visit", start=start, end=end, timezone="America/Chicago",
            rule="FREQ=WEEKLY;COUNT=3"))[1]
        mutation = self.mutation(41, expectedVersion=event["version"], scope="occurrence",
            occurrenceDate="2026-12-15", title="Library visit rescheduled", details="Meet at the side entrance.",
            start="2026-12-16T10:00", end="2026-12-16T11:00", assignedTo="adult",
            timezone="America/Chicago", allDay=False, repeat="", exceptions=[])

        _, override, _ = self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], mutation)
        self.assertEqual(override["title"], "Library visit rescheduled")
        self.assertEqual(override["sourceSeriesId"], event["id"])
        self.assertEqual(override["sourceOccurrenceDate"], "2026-12-15")
        self.assertEqual(override["start"], "2026-12-16T10:00:00")

        with self.engine.connect() as connection:
            series = connection.exec_driver_sql("SELECT i.version,c.exceptions FROM items i JOIN calendar_events c ON c.item_id=i.id WHERE i.id=?",
                                                (event["id"],)).mappings().one()
            overrides = connection.exec_driver_sql("SELECT count(*) FROM calendar_occurrence_overrides WHERE series_item_id=?",
                                                   (event["id"],)).scalar_one()
        self.assertEqual(series["version"], 2)
        self.assertEqual(json.loads(series["exceptions"]), ["2026-12-15"])
        self.assertEqual(overrides, 1)

        loaded = self.calendar.load(self.engine, self.actor(), "2026-12-08", "2026-12-24")
        titles = [entry["title"] for entry in loaded["events"]]
        self.assertEqual(titles.count("Library visit"), 2)
        self.assertEqual(titles.count("Library visit rescheduled"), 1)

        _, replayed, _ = self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], mutation)
        self.assertEqual(replayed["id"], override["id"])
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT count(*) FROM calendar_occurrence_overrides WHERE series_item_id=?",
                                                        (event["id"],)).scalar_one(), 1)
        self.calendar.write(self.engine, self.actor(), "calendar.delete", event["id"], self.mutation(
            49, expectedVersion=2))
        self.assertEqual(self.calendar.load(self.engine, self.actor(), "2026-12-08", "2026-12-24")["events"], [])

    def test_occurrence_override_checks_adult_scope_household_and_current_series_version(self):
        event_start = datetime(2026, 12, 8, 9, 0, tzinfo=ZoneInfo("America/Chicago"))
        start, end = self.event_times(event_start)
        event = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            42, title="Practice", start=start, end=end, timezone="America/Chicago",
            rule="FREQ=WEEKLY;COUNT=3"))[1]
        fields = {"expectedVersion": event["version"], "scope": "occurrence", "occurrenceDate": "2026-12-15",
            "title": "Practice moved", "start": "2026-12-16T10:00", "end": "2026-12-16T11:00",
            "timezone": "America/Chicago", "allDay": False, "repeat": "", "exceptions": []}

        with self.assertRaises(self.calendar.DomainError) as child_denied:
            self.calendar.write(self.engine, self.actor("child"), "calendar.update", event["id"], self.mutation(43, **fields))
        self.assertEqual(child_denied.exception.status, 403)
        with self.assertRaises(self.calendar.DomainError) as foreign_denied:
            self.calendar.write(self.engine, self.actor("foreign"), "calendar.update", event["id"], self.mutation(44, **fields))
        self.assertEqual(foreign_denied.exception.status, 404)
        with self.assertRaises(self.calendar.DomainError) as stale:
            self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], self.mutation(
                45, **{**fields, "expectedVersion": event["version"] + 1}))
        self.assertEqual(stale.exception.status, 409)
        with self.assertRaises(self.calendar.DomainError) as not_occurrence:
            self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], self.mutation(
                46, **{**fields, "occurrenceDate": "2026-12-16"}))
        self.assertEqual(not_occurrence.exception.status, 409)

    def test_edit_this_and_future_splits_series_and_preserves_remaining_count_and_exceptions(self):
        event_start = datetime(2026, 12, 8, 9, 0, tzinfo=ZoneInfo("America/Chicago"))
        start, end = self.event_times(event_start)
        event = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            47, title="Practice", start=start, end=end, timezone="America/Chicago",
            rule="FREQ=WEEKLY;COUNT=4", exceptions=["2026-12-22"]))[1]
        mutation = self.mutation(48, expectedVersion=event["version"], scope="future",
            occurrenceDate="2026-12-15", title="Practice updated", start="2026-12-15T10:00",
            end="2026-12-15T11:00", assignedTo="", timezone="America/Chicago", allDay=False,
            repeat="", rule="FREQ=WEEKLY;COUNT=4", exceptions=["2026-12-22"])

        _, future, _ = self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], mutation)
        self.assertNotEqual(future["id"], event["id"])
        self.assertEqual(future["title"], "Practice updated")
        self.assertEqual(future["rule"], "FREQ=WEEKLY;COUNT=3")
        self.assertEqual(future["exceptions"], ["2026-12-22"])
        loaded = self.calendar.load(self.engine, self.actor(), "2026-12-08", "2027-01-10")
        self.assertEqual([entry["title"] for entry in loaded["events"]].count("Practice"), 1)
        self.assertEqual([entry["title"] for entry in loaded["events"]].count("Practice updated"), 2)

        _, replayed, _ = self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], mutation)
        self.assertEqual(replayed["id"], future["id"])

    def test_future_series_split_preserves_event_wall_time_across_dst(self):
        event_start = datetime(2026, 3, 1, 9, 0, tzinfo=ZoneInfo("America/Chicago"))
        start, end = self.event_times(event_start)
        event = self.calendar.write(self.engine, self.actor(), "calendar.create", None, self.mutation(
            50, title="Sunday practice", start=start, end=end, timezone="America/Chicago",
            rule="FREQ=WEEKLY;COUNT=4"))[1]
        _, future, _ = self.calendar.write(self.engine, self.actor(), "calendar.update", event["id"], self.mutation(
            51, expectedVersion=event["version"], scope="future", occurrenceDate="2026-03-08",
            title="Later Sunday practice", start="2026-03-08T10:00", end="2026-03-08T11:00",
            timezone="America/Chicago", allDay=False, repeat="", rule="FREQ=WEEKLY;COUNT=4", exceptions=[]))
        self.assertEqual(future["rule"], "FREQ=WEEKLY;COUNT=3")
        loaded = self.calendar.load(self.engine, self.actor(), "2026-03-01", "2026-03-25")
        future_events = [entry for entry in loaded["events"] if entry["title"] == "Later Sunday practice"]
        self.assertEqual([entry["occurrenceStart"][-8:] for entry in future_events], ["10:00:00"] * 3)
        self.assertEqual([entry["utcOffset"] for entry in future_events], ["-05:00"] * 3)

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
