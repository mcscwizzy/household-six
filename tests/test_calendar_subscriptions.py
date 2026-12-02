"""Security boundary and additive schema for read-only calendar feeds."""
import tempfile
import unittest
from pathlib import Path

from app import database
from app.calendar_subscriptions import MAX_FEED_BYTES, FeedFetchError, fetch_feed, validate_feed_url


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


if __name__ == "__main__":
    unittest.main()
