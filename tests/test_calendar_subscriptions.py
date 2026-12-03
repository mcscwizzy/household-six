"""Security boundary and additive schema for read-only calendar feeds."""
import tempfile
import threading
import unittest
import time
from unittest.mock import patch
from pathlib import Path
from datetime import datetime, timedelta, timezone
import uuid

from app import database
from app.calendar_subscriptions import (MAX_FEED_BYTES, _ACTIVE_FETCH, FeedFetchError, FeedResponse, create_subscription,
                                        delete_subscription, fetch_feed, get_subscription_for_household,
                                        load_subscriptions, start_worker, sync_due, sync_subscription,
                                        validate_feed_url)
from app.mutations import DomainError


class FakeResponse:
    def __init__(self, status=200, body=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n", headers=None):
        self.status = status
        self._body = body
        self._headers = headers or {}

    def getheader(self, name):
        return self._headers.get(name.lower())

    def read(self, limit=-1):
        if limit < 0:
            return self._body
        return self._body[:limit]


class FakeConnection:
    def __init__(self, response):
        self.response = response
        self.request_args = None
        self.closed = False

    def request(self, method, target, headers):
        self.request_args = (method, target, headers)

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class CalendarSubscriptionTransportTest(unittest.TestCase):
    def wait_for_fetch_slot(self):
        self.assertTrue(_ACTIVE_FETCH.acquire(timeout=0.2), "abandoned fetch should release its bounded slot")
        _ACTIVE_FETCH.release()

    def resolve(self, *addresses):
        return lambda _host: addresses

    def test_public_https_url_is_normalized_and_request_target_keeps_query(self):
        self.assertEqual(validate_feed_url(
            "https://Calendar.Example/feed.ics?key=secret", resolver=self.resolve("8.8.8.8")),
            ("calendar.example", "8.8.8.8", "/feed.ics?key=secret"))

    def test_http_userinfo_nonstandard_port_and_fragments_are_rejected(self):
        for url in (
            "http://calendar.example/feed.ics",
            "https://user:password@calendar.example/feed.ics",
            "https://calendar.example:8443/feed.ics",
            "https://calendar.example/feed.ics#fragment",
        ):
            with self.subTest(url=url), self.assertRaises(FeedFetchError):
                validate_feed_url(url, resolver=self.resolve("8.8.8.8"))

    def test_private_literal_and_mixed_public_private_dns_answers_are_rejected(self):
        for url, resolver in (
            ("https://127.0.0.1/feed.ics", self.resolve("127.0.0.1")),
            ("https://calendar.example/feed.ics", self.resolve("8.8.8.8", "10.0.0.9")),
            ("https://calendar.example/feed.ics", self.resolve("8.8.8.8", "fe80::1")),
        ):
            with self.subTest(url=url, answers=resolver("calendar.example")), self.assertRaises(FeedFetchError):
                validate_feed_url(url, resolver=resolver)

    def test_ipv4_translation_prefixes_are_rejected_for_literals_and_dns_answers(self):
        for url, resolver in (
            ("https://[64:ff9b::7f00:1]/feed.ics", self.resolve("8.8.8.8")),
            ("https://calendar.example/feed.ics", self.resolve("64:ff9b::7f00:1")),
            ("https://calendar.example/feed.ics", self.resolve("64:ff9b:1::7f00:1")),
        ):
            with self.subTest(url=url, addresses=resolver("calendar.example")), self.assertRaises(FeedFetchError):
                validate_feed_url(url, resolver=resolver)

    def test_fetch_pins_address_and_sends_conditional_headers(self):
        response = FakeResponse(headers={"etag": '"rev-4"', "last-modified": "Tue, 01 Dec 2026 12:00:00 GMT"})
        connection = FakeConnection(response)
        created = []

        def factory(host, address, timeout, context):
            created.append((host, address, timeout, context.check_hostname, context.verify_mode))
            return connection

        result = fetch_feed("https://calendar.example/team.ics?private=token", etag='"rev-3"',
                            last_modified="Mon, 30 Nov 2026 12:00:00 GMT",
                            resolver=self.resolve("8.8.4.4"), connection_factory=factory)
        self.assertEqual((result.status, result.body, result.etag, result.last_modified),
                         (200, response._body, '"rev-4"', "Tue, 01 Dec 2026 12:00:00 GMT"))
        self.assertEqual(created[0][:3], ("calendar.example", "8.8.4.4", 5))
        self.assertTrue(created[0][3])
        self.assertEqual(connection.request_args[0:2], ("GET", "/team.ics?private=token"))
        self.assertEqual(connection.request_args[2]["If-None-Match"], '"rev-3"')
        self.assertEqual(connection.request_args[2]["If-Modified-Since"], "Mon, 30 Nov 2026 12:00:00 GMT")
        self.assertTrue(connection.closed)

    def test_slow_dns_resolution_expires_at_the_fetch_deadline_before_connecting(self):
        finished = threading.Event()

        def slow_resolver(_host):
            try:
                time.sleep(0.15)
                return ["8.8.8.8"]
            finally:
                finished.set()

        created = []
        started = time.monotonic()
        with patch("app.calendar_subscriptions.FETCH_TIMEOUT_SECONDS", 0.02):
            with self.assertRaises(FeedFetchError) as caught:
                fetch_feed("https://calendar.example/feed.ics", resolver=slow_resolver,
                           connection_factory=lambda *_args: created.append(True))
        elapsed = time.monotonic() - started

        self.assertEqual(caught.exception.code, "network_error")
        self.assertLess(elapsed, 0.10)
        self.assertEqual(created, [])
        other_connections = []
        with self.assertRaises(FeedFetchError) as busy:
            fetch_feed("https://calendar.example/other.ics", resolver=self.resolve("8.8.8.8"),
                       connection_factory=lambda *_args: other_connections.append(True))
        self.assertEqual(busy.exception.code, "network_error")
        self.assertEqual(other_connections, [], "the timed-out resolver retains the single bounded fetch slot")
        self.assertTrue(finished.wait(0.2))
        self.wait_for_fetch_slot()

    def test_slow_response_expires_at_the_fetch_deadline_and_closes_connection(self):
        finished = threading.Event()
        connection_started = threading.Event()

        class SlowResponse(FakeResponse):
            def read(self, limit=-1):
                try:
                    time.sleep(0.25)
                    return super().read(limit)
                finally:
                    finished.set()

        connection = FakeConnection(SlowResponse())

        def factory(*_args):
            connection_started.set()
            return connection

        started = time.monotonic()
        with patch("app.calendar_subscriptions.FETCH_TIMEOUT_SECONDS", 0.10):
            with self.assertRaises(FeedFetchError) as caught:
                fetch_feed("https://calendar.example/feed.ics", resolver=self.resolve("8.8.8.8"),
                           connection_factory=factory)
        elapsed = time.monotonic() - started

        self.assertEqual(caught.exception.code, "network_error")
        self.assertLess(elapsed, 0.20)
        self.assertTrue(connection_started.is_set())
        self.assertTrue(connection.closed)
        self.assertTrue(finished.wait(0.4))

    def test_not_modified_is_returned_without_a_body(self):
        connection = FakeConnection(FakeResponse(status=304, body=b"must not be read"))
        result = fetch_feed("https://calendar.example/feed.ics", resolver=self.resolve("8.8.8.8"),
                            connection_factory=lambda *_args: connection)
        self.assertEqual((result.status, result.body), (304, b""))

    def test_redirect_is_rejected_without_following_location(self):
        connection = FakeConnection(FakeResponse(status=302, headers={"location": "http://127.0.0.1/secret"}))
        with self.assertRaises(FeedFetchError) as caught:
            fetch_feed("https://calendar.example/feed.ics", resolver=self.resolve("8.8.8.8"),
                       connection_factory=lambda *_args: connection)
        self.assertEqual(caught.exception.code, "redirect")
        self.assertTrue(connection.closed)

    def test_oversized_response_is_rejected_even_without_content_length(self):
        connection = FakeConnection(FakeResponse(body=b"x" * (MAX_FEED_BYTES + 1)))
        with self.assertRaises(FeedFetchError) as caught:
            fetch_feed("https://calendar.example/feed.ics", resolver=self.resolve("8.8.8.8"),
                       connection_factory=lambda *_args: connection)
        self.assertEqual(caught.exception.code, "too_large")
        self.assertNotIn("x" * 100, str(caught.exception))

    def test_migration_043_adds_household_scoped_subscription_and_event_mapping(self):
        with tempfile.TemporaryDirectory(prefix="household-six-calendar-subscriptions-") as temp:
            path = Path(temp) / "household.sqlite3"
            database.migrate(path)
            engine = database.engine(path)
            with engine.connect() as connection:
                tables = {row[0] for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'").all()}
                versions = {row[0] for row in connection.exec_driver_sql(
                    "SELECT version FROM schema_migrations").all()}
                subscription_columns = {row[1] for row in connection.exec_driver_sql(
                    "PRAGMA table_info(calendar_subscriptions)").all()}
                mapping_columns = {row[1] for row in connection.exec_driver_sql(
                    "PRAGMA table_info(calendar_subscription_events)").all()}
            self.assertTrue({"calendar_subscriptions", "calendar_subscription_events"} <= tables)
            self.assertIn(43, versions)
            self.assertTrue({"household_id", "calendar_id", "source_url", "status", "failure_count", "next_sync_at"}
                            <= subscription_columns)
            self.assertTrue({"subscription_id", "external_uid", "recurrence_id", "event_id"} <= mapping_columns)
            database.engine.cache_clear()


class CalendarSubscriptionServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import calendar_service
        cls.calendar = calendar_service

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-calendar-subscription-service-")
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
                      ('foreign','other','foreign','unused','Foreign','owner',NULL)""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as connection:
            return dict(connection.exec_driver_sql("""SELECT u.id,u.household_id,u.role,h.timezone
                FROM users u JOIN households h ON h.id=u.household_id WHERE u.id=?""", (member,)).mappings().one())

    def feed_calendar(self, household="home"):
        with self.engine.connect() as connection:
            return connection.exec_driver_sql("SELECT id FROM calendars WHERE household_id=? AND is_default=1",
                                              (household,)).scalar_one()

    def create_feed(self, name="School feed", *, actor=None):
        actor = actor or self.actor()
        data = {"name": name, "url": "https://calendar.example/feed.ics?secret=do-not-return",
                "calendarId": self.feed_calendar(actor["household_id"]), "mutationId": str(uuid.uuid4())}
        return create_subscription(self.engine, actor, data,
                                   resolver=lambda _host: ["8.8.8.8"])

    @staticmethod
    def ics(*events):
        return "\r\n".join(("BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Household Six//Test//EN",
                             *events, "END:VCALENDAR", ""))

    @staticmethod
    def event(uid, title, start="20261203T090000", end="20261203T100000"):
        return "\r\n".join(("BEGIN:VEVENT", f"UID:{uid}", f"SUMMARY:{title}",
                             f"DTSTART;TZID=America/Chicago:{start}", f"DTEND;TZID=America/Chicago:{end}",
                             "END:VEVENT"))

    def sync(self, subscription_id, body, *, now=None, etag='"v1"'):
        return sync_subscription(self.engine, subscription_id, household_id="home",
                                 now=now or datetime(2026, 12, 2, 15, tzinfo=timezone.utc),
                                 fetcher=lambda *_args: FeedResponse(200, body.encode(), etag, None))

    def test_sync_rejects_foreign_household_before_fetch(self):
        _, foreign_feed, _ = self.create_feed(actor=self.actor("foreign"))
        fetches = []
        with self.assertRaises(DomainError) as denied:
            sync_subscription(self.engine, foreign_feed["id"], household_id="home",
                              fetcher=lambda *_args: fetches.append(True))
        self.assertEqual(denied.exception.status, 404)
        self.assertEqual(fetches, [])

    def test_create_is_adult_only_idempotent_and_never_returns_url(self):
        data = {"name": "School", "url": "https://calendar.example/feed.ics?private=secret",
                "calendarId": self.feed_calendar(), "mutationId": str(uuid.uuid4())}
        with self.assertRaises(DomainError) as denied:
            create_subscription(self.engine, self.actor("child"), data, resolver=lambda _host: ["8.8.8.8"])
        self.assertEqual(denied.exception.status, 403)

        status, saved, entity = create_subscription(self.engine, self.actor(), data,
                                                    resolver=lambda _host: ["8.8.8.8"])
        self.assertEqual(status, 201)
        self.assertEqual(entity, saved["id"])
        self.assertNotIn("url", saved)
        self.assertNotIn("secret", repr(saved))
        replay_status, replayed, replay_id = create_subscription(self.engine, self.actor(), data,
                                                                 resolver=lambda _host: ["8.8.8.8"])
        self.assertEqual(replay_status, 201)
        self.assertEqual(replayed["id"], entity)
        self.assertIsNone(replay_id)
        self.assertNotIn("source_url", load_subscriptions(self.engine, self.actor())["subscriptions"][0])

    def test_sync_deduplicates_and_updates_changed_content_without_changing_event_id(self):
        _, feed, _ = self.create_feed()
        subscription_id = feed["id"]
        self.sync(subscription_id, self.ics(self.event("school-night", "School dinner")))
        with self.engine.connect() as connection:
            first = dict(connection.exec_driver_sql("""SELECT m.event_id,i.version,i.title FROM calendar_subscription_events m
                JOIN items i ON i.id=m.event_id WHERE m.subscription_id=?""", (subscription_id,)).mappings().one())

        self.sync(subscription_id, self.ics(self.event("school-night", "School dinner")))
        with self.engine.connect() as connection:
            repeated = dict(connection.exec_driver_sql("""SELECT m.event_id,i.version,i.title FROM calendar_subscription_events m
                JOIN items i ON i.id=m.event_id WHERE m.subscription_id=?""", (subscription_id,)).mappings().one())
        self.assertEqual(repeated, first)

        self.sync(subscription_id, self.ics(self.event("school-night", "School concert")))
        with self.engine.connect() as connection:
            changed = dict(connection.exec_driver_sql("""SELECT m.event_id,i.version,i.title FROM calendar_subscription_events m
                JOIN items i ON i.id=m.event_id WHERE m.subscription_id=?""", (subscription_id,)).mappings().one())
        self.assertEqual(changed["event_id"], first["event_id"])
        self.assertEqual(changed["title"], "School concert")
        self.assertEqual(changed["version"], first["version"] + 1)

    def test_detached_recurrence_instance_has_stable_read_only_mapping(self):
        _, feed, _ = self.create_feed()
        subscription_id = feed["id"]
        raw = self.ics(
            "\r\n".join(("BEGIN:VEVENT", "UID:weekly-library", "SUMMARY:Library visit",
                          "DTSTART;TZID=America/Chicago:20261208T090000", "DTEND;TZID=America/Chicago:20261208T100000",
                          "RRULE:FREQ=WEEKLY;COUNT=3", "END:VEVENT")),
            "\r\n".join(("BEGIN:VEVENT", "UID:weekly-library",
                          "RECURRENCE-ID;TZID=America/Chicago:20261215T090000", "SUMMARY:Library visit moved",
                          "DTSTART;TZID=America/New_York:20261216T103000", "DTEND;TZID=America/New_York:20261216T113000",
                          "END:VEVENT"))
        )
        self.sync(subscription_id, raw)
        with self.engine.connect() as connection:
            first = [tuple(row) for row in connection.exec_driver_sql("""SELECT external_uid,recurrence_id,event_id
                FROM calendar_subscription_events WHERE subscription_id=? ORDER BY recurrence_id""", (subscription_id,)).all()]
        self.assertEqual(len(first), 2)
        self.assertEqual(first[0][1], "")
        self.assertEqual(first[1][1], "2026-12-15T09:00:00")

        loaded = self.calendar.load(self.engine, self.actor(), "2026-12-08", "2026-12-24")
        self.assertEqual([event["occurrenceDate"] for event in loaded["events"] if event["title"] == "Library visit"],
                         ["2026-12-08", "2026-12-22"])
        moved = next(event for event in loaded["events"] if event["title"] == "Library visit moved")
        self.assertEqual((moved["start"], moved["end"], moved["readOnly"]),
                         ("2026-12-16T10:30:00", "2026-12-16T11:30:00", True))
        self.sync(subscription_id, raw)
        with self.engine.connect() as connection:
            repeated = [tuple(row) for row in connection.exec_driver_sql("""SELECT external_uid,recurrence_id,event_id
                FROM calendar_subscription_events WHERE subscription_id=? ORDER BY recurrence_id""", (subscription_id,)).all()]
        self.assertEqual(repeated, first)

        master_only = self.ics("\r\n".join(("BEGIN:VEVENT", "UID:weekly-library", "SUMMARY:Library visit",
                                            "DTSTART;TZID=America/Chicago:20261208T090000",
                                            "DTEND;TZID=America/Chicago:20261208T100000",
                                            "RRULE:FREQ=WEEKLY;COUNT=3", "END:VEVENT")))
        self.sync(subscription_id, master_only)
        with self.engine.connect() as connection:
            old_override = connection.exec_driver_sql("SELECT deleted_at FROM items WHERE id=?", (first[1][2],)).scalar_one()
            relation_count = connection.exec_driver_sql("SELECT count(*) FROM calendar_occurrence_overrides WHERE override_item_id=?",
                                                         (first[1][2],)).scalar_one()
        self.assertIsNotNone(old_override)
        self.assertEqual(relation_count, 0)
        restored = self.calendar.load(self.engine, self.actor(), "2026-12-14", "2026-12-17")
        originals = [item for item in restored["events"] if item["title"] == "Library visit"]
        self.assertEqual([item["occurrenceDate"] for item in originals], ["2026-12-15"])
        self.assertTrue(originals[0]["readOnly"])

    def test_removed_source_events_are_soft_deleted_without_touching_local_events(self):
        _, feed, _ = self.create_feed()
        local_start = "20261203T110000"
        local_event = self.calendar.write(self.engine, self.actor(), "calendar.create", None,
            {"mutationId": str(uuid.uuid4()), "title": "Local appointment", "start": "2026-12-03T11:00",
             "end": "2026-12-03T12:00", "timezone": "America/Chicago"})[1]
        self.sync(feed["id"], self.ics(self.event("keep", "Keep"), self.event("remove", "Remove")))
        self.sync(feed["id"], self.ics(self.event("keep", "Keep")))
        with self.engine.connect() as connection:
            removed = connection.exec_driver_sql("""SELECT i.deleted_at FROM calendar_subscription_events m
                JOIN items i ON i.id=m.event_id WHERE m.subscription_id=? AND m.external_uid='remove'""", (feed["id"],)).scalar_one()
            local_deleted = connection.exec_driver_sql("SELECT deleted_at FROM items WHERE id=?", (local_event["id"],)).scalar_one()
        self.assertIsNotNone(removed)
        self.assertIsNone(local_deleted)

        self.sync(feed["id"], self.ics())
        with self.engine.connect() as connection:
            all_feed_deleted = connection.exec_driver_sql("""SELECT count(*) FROM calendar_subscription_events m
                JOIN items i ON i.id=m.event_id WHERE m.subscription_id=? AND i.deleted_at IS NULL""", (feed["id"],)).scalar_one()
            still_local = connection.exec_driver_sql("SELECT title FROM items WHERE id=?", (local_event["id"],)).scalar_one()
        self.assertEqual(all_feed_deleted, 0)
        self.assertEqual(still_local, "Local appointment")

    def test_not_modified_preserves_events_and_success_resets_retry_state(self):
        _, feed, _ = self.create_feed()
        self.sync(feed["id"], self.ics(self.event("weekly", "School")))
        with self.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE calendar_subscriptions SET failure_count=4,status='error',safe_error_code='network_error' WHERE id=?",
                                       (feed["id"],))
        response = FeedResponse(304, b"", None, None)
        result = sync_subscription(self.engine, feed["id"], household_id="home",
                                   now=datetime(2026, 12, 2, 18, tzinfo=timezone.utc),
                                   fetcher=lambda *_args: response)
        with self.engine.connect() as connection:
            state = connection.exec_driver_sql("""SELECT status,safe_error_code,failure_count,etag,last_sync_at,next_sync_at
                FROM calendar_subscriptions WHERE id=?""", (feed["id"],)).mappings().one()
            event_count = connection.exec_driver_sql("SELECT count(*) FROM calendar_subscription_events WHERE subscription_id=?",
                                                      (feed["id"],)).scalar_one()
        self.assertEqual((state["status"], state["safe_error_code"], state["failure_count"], state["etag"]),
                         ("synced", None, 0, '"v1"'))
        self.assertEqual(event_count, 1)
        self.assertEqual(result["status"], "synced")

    def test_fetch_failures_use_bounded_backoff_and_later_sync_recovers(self):
        _, feed, _ = self.create_feed()
        moment = datetime(2026, 12, 2, 15, tzinfo=timezone.utc)
        for _ in range(15):
            sync_subscription(self.engine, feed["id"], household_id="home", now=moment,
                              fetcher=lambda *_args: (_ for _ in ()).throw(FeedFetchError("network_error")))
        with self.engine.connect() as connection:
            failed = connection.exec_driver_sql("SELECT status,safe_error_code,failure_count,next_sync_at FROM calendar_subscriptions WHERE id=?",
                                                (feed["id"],)).mappings().one()
        retry_at = datetime.fromisoformat(failed["next_sync_at"])
        self.assertEqual((failed["status"], failed["safe_error_code"], failed["failure_count"]),
                         ("error", "network_error", 12))
        self.assertLessEqual(retry_at - moment, timedelta(hours=6))

        result = self.sync(feed["id"], self.ics(self.event("recover", "Recovered")), now=moment + timedelta(minutes=1))
        self.assertEqual(result["status"], "synced")
        with self.engine.connect() as connection:
            recovered = connection.exec_driver_sql("SELECT status,safe_error_code,failure_count FROM calendar_subscriptions WHERE id=?",
                                                   (feed["id"],)).mappings().one()
        self.assertEqual(tuple(recovered.values()), ("synced", None, 0))

    def test_concurrent_manual_or_scheduled_sync_is_rejected_without_fetching_twice(self):
        _, feed, _ = self.create_feed()
        started = threading.Event()
        release = threading.Event()
        first_errors = []
        second_calls = []

        def blocked_fetcher(*_args):
            started.set()
            if not release.wait(1):
                raise AssertionError("the first sync test should be released")
            return FeedResponse(304, b"", None, None)

        def first_sync():
            try:
                sync_subscription(self.engine, feed["id"], household_id="home", fetcher=blocked_fetcher)
            except Exception as error:
                first_errors.append(error)

        worker = threading.Thread(target=first_sync)
        worker.start()
        self.assertTrue(started.wait(1), "the first sync should enter its feed fetch")
        try:
            scheduled = sync_due(self.engine, now=datetime.now(timezone.utc),
                                 fetcher=lambda *_args: second_calls.append(True))
            self.assertEqual(scheduled, [], "scheduled sync skips while a manual feed reconciliation is active")
            with self.assertRaises(DomainError) as caught:
                sync_subscription(self.engine, feed["id"], household_id="home",
                                  fetcher=lambda *_args: second_calls.append(True))
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(second_calls, [])
        finally:
            release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(first_errors, [])

    def test_source_events_cannot_be_manually_edited_or_deleted(self):
        _, feed, _ = self.create_feed()
        self.sync(feed["id"], self.ics(self.event("source", "Managed event")))
        with self.engine.connect() as connection:
            event_id, version = connection.exec_driver_sql("""SELECT m.event_id,i.version FROM calendar_subscription_events m
                JOIN items i ON i.id=m.event_id WHERE m.subscription_id=?""", (feed["id"],)).one()
        for operation in ("calendar.update", "calendar.delete"):
            with self.subTest(operation=operation), self.assertRaises(DomainError) as caught:
                self.calendar.write(self.engine, self.actor(), operation, event_id,
                                    {"mutationId": str(uuid.uuid4()), "expectedVersion": version,
                                     "title": "Changed", "start": "2026-12-03T10:00", "end": "2026-12-03T11:00",
                                     "timezone": "America/Chicago"})
            self.assertEqual(caught.exception.status, 403)

    def test_worker_is_opt_in_and_due_poll_is_bounded_to_two_feeds(self):
        self.assertIsNone(start_worker(self.engine, enabled=False, poll_seconds=0.01))
        feeds = [self.create_feed(f"Feed {index}")[1] for index in range(3)]
        now = datetime(2026, 12, 2, 15, tzinfo=timezone.utc)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE calendar_subscriptions SET next_sync_at=?", (now.isoformat(),))
        calls = []
        def fetcher(url, *_args):
            calls.append(url)
            return FeedResponse(304, b"", None, None)
        processed = sync_due(self.engine, now=now, max_jobs=100, fetcher=fetcher)
        self.assertEqual(len(processed), 2)
        self.assertEqual(len(calls), 2)

    def test_due_sync_recovers_from_database_reopen(self):
        _, feed, _ = self.create_feed()
        now = datetime(2026, 12, 2, 15, tzinfo=timezone.utc)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE calendar_subscriptions SET next_sync_at=? WHERE id=?",
                                       ((now - timedelta(seconds=1)).isoformat(), feed["id"]))
        database.engine.cache_clear()
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        completed = sync_due(self.engine, now=now,
                             fetcher=lambda *_args: FeedResponse(304, b"", None, None))
        self.assertEqual(len(completed), 1)
        with self.engine.connect() as connection:
            state = connection.exec_driver_sql("SELECT status,failure_count FROM calendar_subscriptions WHERE id=?",
                                               (feed["id"],)).mappings().one()
        self.assertEqual(tuple(state.values()), ("synced", 0))

    def test_subscription_management_scopes_ids_and_removes_private_url_on_delete(self):
        _, feed, _ = self.create_feed()
        with self.assertRaises(DomainError) as foreign:
            get_subscription_for_household(self.engine, self.actor("foreign"), feed["id"])
        self.assertEqual(foreign.exception.status, 404)
        self.assertEqual(load_subscriptions(self.engine, self.actor("foreign"))["subscriptions"], [])
        self.sync(feed["id"], self.ics(self.event("remove-me", "Imported school event")))
        with self.engine.connect() as connection:
            event_id = connection.exec_driver_sql("SELECT event_id FROM calendar_subscription_events WHERE subscription_id=?",
                                                  (feed["id"],)).scalar_one()

        request = {"mutationId": str(uuid.uuid4())}
        with self.assertRaises(DomainError) as denied:
            delete_subscription(self.engine, self.actor("child"), feed["id"], request)
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(delete_subscription(self.engine, self.actor(), feed["id"], request)[0], 204)
        self.assertEqual(delete_subscription(self.engine, self.actor(), feed["id"], request)[0], 204)
        with self.engine.connect() as connection:
            source_count = connection.exec_driver_sql("SELECT count(*) FROM calendar_subscriptions WHERE id=?",
                                                       (feed["id"],)).scalar_one()
            mapping_count = connection.exec_driver_sql("SELECT count(*) FROM calendar_subscription_events WHERE subscription_id=?",
                                                        (feed["id"],)).scalar_one()
            event = connection.exec_driver_sql("SELECT title,deleted_at FROM items WHERE id=?", (event_id,)).mappings().one()
        self.assertEqual((source_count, mapping_count), (0, 0))
        self.assertEqual((event["title"], bool(event["deleted_at"])), ("Imported school event", True))


if __name__ == "__main__":
    unittest.main()
