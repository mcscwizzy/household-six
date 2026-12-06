"""Security boundary and additive schema for read-only calendar feeds."""
import tempfile
import threading
import unittest
import time
from unittest.mock import patch
from pathlib import Path
from datetime import datetime, timedelta, timezone
import base64
import inspect
import os
import uuid

from app import database
from app import calendar_providers
import app.calendar_subscriptions as calendar_subscriptions
from app.calendar_subscriptions import (MAX_FEED_BYTES, _ACTIVE_FETCH, FeedFetchError, FeedResponse, create_subscription,
                                        decrypt_caldav_credentials, delete_subscription, fetch_feed, get_subscription_for_household,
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


class FakeCalDAVConnection(FakeConnection):
    def request(self, method, target, body=None, headers=None):
        self.request_args = (method, target, body, headers)


class CalendarSubscriptionTransportTest(unittest.TestCase):
    def wait_for_fetch_slot(self):
        self.assertTrue(_ACTIVE_FETCH.acquire(timeout=0.2), "abandoned fetch should release its bounded slot")
        _ACTIVE_FETCH.release()

    def resolve(self, *addresses):
        return lambda _host: addresses

    def test_caldav_discovery_uses_same_origin_principal_home_and_calendar_requests(self):
        ns = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"'
        responses = [
            FakeResponse(status=207, body=(
                f'<d:multistatus {ns}><d:response><d:propstat><d:prop>'
                '<d:current-user-principal><d:href>/principals/users/household/</d:href>'
                '</d:current-user-principal></d:prop><d:status>HTTP/1.1 200 OK</d:status>'
                '</d:propstat></d:response></d:multistatus>'
            ).encode()),
            FakeResponse(status=207, body=(
                f'<d:multistatus {ns}><d:response><d:propstat><d:prop>'
                '<c:calendar-home-set><d:href>/calendars/household/</d:href>'
                '</c:calendar-home-set></d:prop><d:status>HTTP/1.1 200 OK</d:status>'
                '</d:propstat></d:response></d:multistatus>'
            ).encode()),
            FakeResponse(status=207, body=(
                f'<d:multistatus {ns}>'
                '<d:response><d:href>/calendars/household/family/</d:href><d:propstat><d:prop>'
                '<d:displayname>Family &amp; school</d:displayname><d:resourcetype>'
                '<d:collection/><c:calendar/></d:resourcetype><c:supported-calendar-component-set>'
                '<c:comp name="VEVENT"/></c:supported-calendar-component-set>'
                '</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
                '<d:response><d:href>/calendars/household/tasks/</d:href><d:propstat><d:prop>'
                '<d:displayname>Tasks</d:displayname><d:resourcetype><d:collection/><c:calendar/>'
                '</d:resourcetype><c:supported-calendar-component-set><c:comp name="VTODO"/>'
                '</c:supported-calendar-component-set></d:prop><d:status>HTTP/1.1 200 OK</d:status>'
                '</d:propstat></d:response>'
                '</d:multistatus>'
            ).encode()),
        ]
        connections = []

        def connection_factory(*_args):
            connection = FakeCalDAVConnection(responses.pop(0))
            connections.append(connection)
            return connection

        calendars = calendar_subscriptions.discover_caldav_calendars(
            "https://calendar.example/", "family@example.test", "app-password",
            resolver=self.resolve("8.8.4.4"), connection_factory=connection_factory,
        )

        self.assertEqual(calendars, [{
            "name": "Family & school", "url": "https://calendar.example/calendars/household/family/",
        }])
        self.assertEqual(len(connections), 3)
        self.assertEqual([item.request_args[:2] for item in connections], [
            ("PROPFIND", "/"),
            ("PROPFIND", "/principals/users/household/"),
            ("PROPFIND", "/calendars/household/"),
        ])
        for connection, expected_depth in zip(connections, ("0", "0", "1")):
            method, _target, body, headers = connection.request_args
            self.assertEqual(method, "PROPFIND")
            self.assertEqual(headers["Depth"], expected_depth)
            self.assertEqual(headers["Authorization"], "Basic " + base64.b64encode(
                b"family@example.test:app-password").decode("ascii"))
            self.assertTrue(connection.closed)
        self.assertIn(b"current-user-principal", connections[0].request_args[2])
        self.assertIn(b"calendar-home-set", connections[1].request_args[2])
        self.assertIn(b"supported-calendar-component-set", connections[2].request_args[2])

    def test_caldav_discovery_rejects_cross_origin_hrefs_and_xml_declarations(self):
        ns = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"'
        outside = FakeCalDAVConnection(FakeResponse(status=207, body=(
            f'<d:multistatus {ns}><d:response><d:propstat><d:prop>'
            '<d:current-user-principal><d:href>https://other.example/principal/</d:href>'
            '</d:current-user-principal></d:prop><d:status>HTTP/1.1 200 OK</d:status>'
            '</d:propstat></d:response></d:multistatus>'
        ).encode()))
        with self.assertRaises(FeedFetchError) as rejected_origin:
            calendar_subscriptions.discover_caldav_calendars(
                "https://calendar.example/", "family@example.test", "app-password",
                resolver=self.resolve("8.8.4.4"), connection_factory=lambda *_args: outside,
            )
        self.assertEqual(rejected_origin.exception.code, "invalid_response")
        self.assertTrue(outside.closed)

        xml = (b'<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///etc/passwd">]>'
               b'<d:multistatus xmlns:d="DAV:"/>')
        with self.assertRaises(FeedFetchError) as rejected_xml:
            calendar_subscriptions._dav_multistatus(xml)
        self.assertEqual(rejected_xml.exception.code, "invalid_response")

    def test_caldav_write_uses_same_origin_href_and_etag_preconditions(self):
        response = FakeResponse(status=204, headers={"etag": '"revision-2"'})
        connection = FakeCalDAVConnection(response)
        body = b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"

        result = calendar_subscriptions.write_caldav_resource(
            "https://calendar.example/dav/family/", "events/event-1.ics",
            "family@example.test", "app-password", method="PUT", body=body,
            etag='"revision-1"', resolver=self.resolve("8.8.4.4"),
            connection_factory=lambda *_args: connection,
        )

        self.assertEqual((result.status, result.etag), (204, '"revision-2"'))
        method, target, sent_body, headers = connection.request_args
        self.assertEqual((method, target, sent_body), ("PUT", "/dav/family/events/event-1.ics", body))
        self.assertEqual(headers["If-Match"], '"revision-1"')
        self.assertNotIn("If-None-Match", headers)
        self.assertEqual(headers["Content-Type"], "text/calendar; charset=utf-8")
        self.assertTrue(connection.closed)

    def test_caldav_write_uses_create_guard_and_preserves_precondition_conflict(self):
        response = FakeResponse(status=412)
        connection = FakeCalDAVConnection(response)

        result = calendar_subscriptions.write_caldav_resource(
            "https://calendar.example/dav/family/", "/dav/family/events/new.ics",
            "family@example.test", "app-password", method="PUT", body=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
            etag=None, resolver=self.resolve("8.8.4.4"),
            connection_factory=lambda *_args: connection,
        )

        self.assertEqual(result.status, 412)
        self.assertEqual(connection.request_args[3]["If-None-Match"], "*")
        self.assertNotIn("If-Match", connection.request_args[3])

    def test_caldav_write_rejects_cross_origin_href_and_unconditional_delete(self):
        with self.assertRaises(FeedFetchError) as outside:
            calendar_subscriptions.write_caldav_resource(
                "https://calendar.example/dav/family/", "https://other.example/leak.ics",
                "family@example.test", "app-password", method="PUT", body=b"x",
                etag=None, resolver=self.resolve("8.8.4.4"),
                connection_factory=lambda *_args: self.fail("must not connect"),
            )
        self.assertEqual(outside.exception.code, "invalid_response")

        with self.assertRaises(FeedFetchError) as missing_etag:
            calendar_subscriptions.write_caldav_resource(
                "https://calendar.example/dav/family/", "event.ics", "family@example.test",
                "app-password", method="DELETE", body=None, etag=None,
                resolver=self.resolve("8.8.4.4"),
                connection_factory=lambda *_args: self.fail("must not connect"),
            )
        self.assertEqual(missing_etag.exception.code, "invalid_response")

        for path in ("/dav/family/%2e%2e/private.ics", "/dav/family/%252e%252e/private.ics"):
            with self.subTest(path=path), self.assertRaises(FeedFetchError) as traversal:
                calendar_subscriptions.write_caldav_resource(
                    "https://calendar.example/dav/family/", path, "family@example.test",
                    "app-password", method="PUT", body=b"x", etag=None,
                    resolver=self.resolve("8.8.4.4"),
                    connection_factory=lambda *_args: self.fail("must not connect"),
                )
            self.assertEqual(traversal.exception.code, "invalid_response")

    def test_caldav_delete_requires_and_sends_the_current_resource_etag(self):
        connection = FakeCalDAVConnection(FakeResponse(status=204))

        result = calendar_subscriptions.write_caldav_resource(
            "https://calendar.example/dav/family/", "events/event-1.ics",
            "family@example.test", "app-password", method="DELETE", etag='"revision-4"',
            resolver=self.resolve("8.8.4.4"),
            connection_factory=lambda *_args: connection,
        )

        self.assertEqual(result.status, 204)
        method, target, body, headers = connection.request_args
        self.assertEqual((method, target, body), ("DELETE", "/dav/family/events/event-1.ics", None))
        self.assertEqual(headers["If-Match"], '"revision-4"')
        self.assertNotIn("If-None-Match", headers)

    def test_caldav_conditional_writes_reject_weak_or_malformed_etags(self):
        for etag in ('W/"weak"', '"bad"etag"', '"line\nbreak"'):
            with self.subTest(etag=etag), self.assertRaises(FeedFetchError) as rejected:
                calendar_subscriptions.write_caldav_resource(
                    "https://calendar.example/dav/family/", "events/event-1.ics",
                    "family@example.test", "app-password", method="PUT",
                    body=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n", etag=etag,
                    resolver=self.resolve("8.8.4.4"),
                    connection_factory=lambda *_args: self.fail("must not connect"),
                )
            self.assertEqual(rejected.exception.code, "invalid_response")

    def test_caldav_discovery_supports_a_public_ip_literal_without_dns(self):
        connection = FakeCalDAVConnection(FakeResponse(status=207, body=(
            b'<d:multistatus xmlns:d="DAV:"/>'
        )))
        cancelled = threading.Event()
        connection_state = {"connection": None}
        response = calendar_subscriptions._discovery_request(
            "8.8.8.8", "8.8.8.8", "https://8.8.8.8/", 0,
            "family@example.test", "app-password", "principal",
            connection_factory=lambda *_args: connection, timeout=1, cancelled=cancelled,
            connection_state=connection_state, connection_lock=threading.Lock(),
        )

        self.assertEqual(response.tag, "{DAV:}multistatus")
        self.assertEqual(connection.request_args[0:2], ("PROPFIND", "/"))
        self.assertEqual(calendar_subscriptions._dav_href(
            "https://[2001:4860:4860::8888]/", "/calendar/", "2001:4860:4860::8888"),
            ("https://[2001:4860:4860::8888]/calendar/", "/calendar/"))

    def test_caldav_discovery_has_a_caller_deadline_even_if_dns_is_slow(self):
        connections = []

        def slow_resolver(_host):
            time.sleep(0.2)
            return ["8.8.4.4"]

        started = time.monotonic()
        with patch.object(calendar_subscriptions, "FETCH_TIMEOUT_SECONDS", 0.05):
            with self.assertRaises(FeedFetchError) as rejected:
                calendar_subscriptions.discover_caldav_calendars(
                    "https://calendar.example/", "family@example.test", "app-password",
                    resolver=slow_resolver,
                    connection_factory=lambda *_args: connections.append(True),
                )
        self.assertEqual(rejected.exception.code, "network_error")
        self.assertLess(time.monotonic() - started, 0.15)
        self.wait_for_fetch_slot()
        self.assertEqual(connections, [], "a DNS lookup finishing after timeout must not start a request")

    def test_subscription_parser_accepts_its_bounded_feed_limit_without_relaxing_manual_import(self):
        from zoneinfo import ZoneInfo
        from app.calendar_service import read_ics

        events = "".join(
            "BEGIN:VEVENT\r\nUID:event-{}@example.test\r\n".format(index)
            + "DTSTART:20261203T090000Z\r\nDTEND:20261203T100000Z\r\n"
            + "SUMMARY:Family event {}\r\nEND:VEVENT\r\n".format(index)
            for index in range(101)
        )
        feed = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + events + "END:VCALENDAR\r\n"

        self.assertEqual(len(calendar_subscriptions.calendar_service_read_ics(feed, "UTC")), 101)
        with self.assertRaises(DomainError):
            read_ics(feed, ZoneInfo("UTC"))

    def test_caldav_report_uses_pinned_basic_auth_and_extracts_calendar_data(self):
        ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
               "UID:one@example.test\r\nDTSTART;VALUE=DATE:20270309\r\n"
               "SUMMARY:School concert\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        xml = ("<?xml version='1.0'?><d:multistatus xmlns:d='DAV:' "
               "xmlns:c='urn:ietf:params:xml:ns:caldav'><d:response><d:href>/dav/family/event.ics</d:href>"
               "<d:propstat><d:prop><d:getetag>&quot;event-v1&quot;</d:getetag>"
               f"<c:calendar-data>{ics}</c:calendar-data>"
               "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>").encode()
        connection = FakeCalDAVConnection(FakeResponse(status=207, body=xml))

        fetcher = getattr(calendar_subscriptions, "fetch_caldav_feed", None)
        self.assertTrue(callable(fetcher), "read-only CalDAV transport is not implemented")
        result = fetcher(
            "https://calendar.example/dav/family/", "family@example.test", "app-password",
            resolver=self.resolve("8.8.4.4"),
            connection_factory=lambda *_args: connection,
        )

        self.assertEqual(result.status, 200)
        self.assertIn(b"UID:one@example.test", result.body)
        self.assertIn(b"DTSTART;VALUE=DATE:20270309", result.body)
        self.assertIn(b"SUMMARY:School concert", result.body)
        self.assertEqual(result.resource_metadata, {
            "one@example.test": {"href": "/dav/family/event.ics", "etag": '"event-v1"'},
        })
        method, target, body, headers = connection.request_args
        self.assertEqual((method, target), ("REPORT", "/dav/family/"))
        self.assertEqual(headers["Authorization"], "Basic " + base64.b64encode(
            b"family@example.test:app-password").decode("ascii"))
        self.assertEqual(headers["Depth"], "1")
        self.assertIn(b"calendar-query", body)
        self.assertTrue(connection.closed)

    def test_caldav_resource_metadata_rejects_foreign_and_escaped_collection_paths(self):
        ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
               "UID:event@example.test\r\nDTSTART;VALUE=DATE:20270309\r\n"
               "SUMMARY:School concert\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        for href in ("https://other.example/dav/family/event.ics",
                     "/dav/family/%2e%2e/private.ics"):
            with self.subTest(href=href), self.assertRaises(FeedFetchError) as rejected:
                xml = ("<d:multistatus xmlns:d='DAV:' xmlns:c='urn:ietf:params:xml:ns:caldav'>"
                       f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>"
                       f"<d:getetag>&quot;v1&quot;</d:getetag><c:calendar-data>{ics}</c:calendar-data>"
                       "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>"
                       "</d:response></d:multistatus>").encode()
                calendar_subscriptions._caldav_resource_metadata(
                    xml, "https://calendar.example/dav/family/")
            self.assertEqual(rejected.exception.code, "invalid_response")

    def test_caldav_rejects_redirects_and_xml_entity_declarations(self):
        redirect = FakeCalDAVConnection(FakeResponse(status=302, headers={
            "location": "https://other.example/dav/collection/",
        }))
        with self.assertRaises(FeedFetchError) as rejected_redirect:
            calendar_subscriptions.fetch_caldav_feed(
                "https://calendar.example/dav/family/", "member@example.test", "secret",
                resolver=self.resolve("8.8.4.4"), connection_factory=lambda *_args: redirect)
        self.assertEqual(rejected_redirect.exception.code, "redirect")
        self.assertTrue(redirect.closed)

        with self.assertRaises(FeedFetchError) as rejected_xml:
            calendar_subscriptions._caldav_ics(
                b'<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///etc/passwd">]>'
                b'<d:multistatus xmlns:d="DAV:"/>')
        self.assertEqual(rejected_xml.exception.code, "invalid_response")

        utf16_dtd = ('<?xml version="1.0" encoding="UTF-16"?>'
                     '<!DOCTYPE d:multistatus [<!ENTITY harmless "value">]>'
                     '<d:multistatus xmlns:d="DAV:"/>').encode("utf-16")
        with self.assertRaises(FeedFetchError) as rejected_encoded_xml:
            calendar_subscriptions._caldav_ics(utf16_dtd)
        self.assertEqual(rejected_encoded_xml.exception.code, "invalid_response")

    def test_caldav_credentials_are_encrypted_and_bound_to_the_household(self):
        with patch.dict(os.environ, {"CALDAV_CREDENTIALS_KEY": "61" * 32}):
            encrypt = getattr(calendar_subscriptions, "encrypt_caldav_credentials", None)
            decrypt = getattr(calendar_subscriptions, "decrypt_caldav_credentials", None)
            self.assertTrue(callable(encrypt), "CalDAV credential encryption is not implemented")
            self.assertTrue(callable(decrypt), "CalDAV credential decryption is not implemented")
            ciphertext = encrypt("subscription-one", "household-one", "family@example.test", "app-password")
            self.assertIsInstance(ciphertext, bytes)
            self.assertNotIn(b"family@example.test", ciphertext)
            self.assertNotIn(b"app-password", ciphertext)
            self.assertEqual(decrypt(ciphertext, "subscription-one", "household-one"),
                             ("family@example.test", "app-password"))
            with self.assertRaises(DomainError):
                decrypt(ciphertext, "subscription-one", "household-two")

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

    def test_public_page_fetch_uses_only_a_pinned_bounded_html_request(self):
        body = b'<script type="application/ld+json">{"@type":"Recipe"}</script>'
        response = FakeResponse(body=body, headers={
            "content-type": "text/html; charset=utf-8", "content-length": str(len(body)),
        })
        connection = FakeConnection(response)
        created = []

        def factory(host, address, timeout, context):
            created.append((host, address, timeout, context.check_hostname, context.verify_mode))
            return connection

        fetcher = getattr(calendar_subscriptions, "fetch_public_page", None)
        self.assertTrue(callable(fetcher), "bounded public page transport is missing")
        result = fetcher("https://recipes.example/dinner?ref=family", resolver=self.resolve("8.8.4.4"),
                         connection_factory=factory)

        self.assertEqual(result, body)
        self.assertEqual(created[0][:3], ("recipes.example", "8.8.4.4", 5))
        self.assertTrue(created[0][3])
        self.assertEqual(connection.request_args[0:2], ("GET", "/dinner?ref=family"))
        headers = connection.request_args[2]
        self.assertIn("text/html", headers["Accept"])
        self.assertEqual(headers["Accept-Encoding"], "identity")
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("Cookie", headers)
        self.assertNotIn("Referer", headers)
        self.assertTrue(connection.closed)

    def test_public_page_fetch_rejects_private_dns_before_opening_a_connection(self):
        created = []

        with self.assertRaises(FeedFetchError) as rejected:
            calendar_subscriptions.fetch_public_page(
                "https://recipes.example/dinner", resolver=self.resolve("8.8.8.8", "10.0.0.8"),
                connection_factory=lambda *_args: created.append(True),
            )

        self.assertEqual(rejected.exception.code, "unsafe_destination")
        self.assertEqual(created, [])

    def test_public_page_fetch_rejects_mixed_multicast_dns_before_connecting(self):
        created = []

        with self.assertRaises(FeedFetchError) as rejected:
            calendar_subscriptions.fetch_public_page(
                "https://recipes.example/dinner", resolver=self.resolve("8.8.8.8", "224.0.0.1"),
                connection_factory=lambda *_args: created.append(True),
            )

        self.assertEqual(rejected.exception.code, "unsafe_destination")
        self.assertEqual(created, [])

    def test_public_page_fetch_rejects_redirects_non_html_encodings_and_oversized_bodies(self):
        cases = (
            (FakeResponse(status=302, headers={"content-type": "text/html"}), "redirect"),
            (FakeResponse(headers={"content-type": "application/json"}), "invalid_response"),
            (FakeResponse(headers={"content-type": "text/html", "content-encoding": "gzip"}),
             "invalid_response"),
            (FakeResponse(body=b"x" * 11, headers={"content-type": "text/html"}), "too_large"),
        )
        for response, code in cases:
            with self.subTest(code=code), self.assertRaises(FeedFetchError) as rejected:
                calendar_subscriptions.fetch_public_page(
                    "https://recipes.example/dinner", resolver=self.resolve("8.8.4.4"),
                    connection_factory=lambda *_args, response=response: FakeConnection(response), max_bytes=10,
                )
            self.assertEqual(rejected.exception.code, code)

    def test_public_page_fetch_has_a_hard_deadline_for_slow_dns(self):
        finished = threading.Event()

        def slow_resolver(_host):
            try:
                time.sleep(0.15)
                return ["8.8.8.8"]
            finally:
                finished.set()

        created = []
        started = time.monotonic()
        with self.assertRaises(FeedFetchError) as rejected:
            calendar_subscriptions.fetch_public_page(
                "https://recipes.example/dinner", resolver=slow_resolver,
                connection_factory=lambda *_args: created.append(True), timeout=0.02,
            )

        self.assertEqual(rejected.exception.code, "network_error")
        self.assertLess(time.monotonic() - started, 0.10)
        self.assertEqual(created, [])
        self.assertTrue(finished.wait(0.3))
        self.wait_for_fetch_slot()

    def test_public_page_timeout_interrupts_close_delimited_body_and_releases_slot(self):
        finished = threading.Event()
        reader_started = threading.Event()

        class InterruptSocket:
            def shutdown(self, *_args):
                finished.set()

            def close(self):
                finished.set()

        class CloseDelimitedResponse(FakeResponse):
            def read(self, _limit=-1):
                reader_started.set()
                try:
                    if not finished.wait(1):
                        raise TimeoutError("body remained blocked")
                    return b""
                finally:
                    self.reader_finished.set()

            def __init__(self):
                super().__init__(headers={"content-type": "text/html", "connection": "close"})
                self.reader_finished = threading.Event()

            def close(self):
                finished.set()

        class CloseDelimitedConnection(FakeConnection):
            def __init__(self, response):
                super().__init__(response)
                self.sock = InterruptSocket()

            def getresponse(self):
                response = self.response
                self.sock = None  # HTTPConnection transfers a close-delimited response socket.
                return response

            def close(self):
                self.closed = True
                if self.sock is not None:
                    self.sock.close()

        slow = CloseDelimitedResponse()
        with self.assertRaises(FeedFetchError) as rejected:
            calendar_subscriptions.fetch_public_page(
                "https://recipes.example/slow", resolver=self.resolve("8.8.4.4"),
                connection_factory=lambda *_args: CloseDelimitedConnection(slow), timeout=0.15,
            )

        self.assertEqual(rejected.exception.code, "network_error")
        self.assertTrue(reader_started.is_set(), "test must reach the close-delimited body reader")
        self.assertTrue(slow.reader_finished.wait(0.3), "timed-out response reader should stop")
        self.wait_for_fetch_slot()
        good = FakeResponse(body=b"<html>ok</html>", headers={"content-type": "text/html"})
        self.assertEqual(calendar_subscriptions.fetch_public_page(
            "https://recipes.example/next", resolver=self.resolve("8.8.4.4"),
            connection_factory=lambda *_args: FakeConnection(good), timeout=0.2,
        ), b"<html>ok</html>")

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

    def test_migration_047_adds_provider_fields_without_changing_subscription_scope(self):
        from alembic import command, config

        with tempfile.TemporaryDirectory(prefix="household-six-calendar-subscriptions-") as temp:
            path = Path(temp) / "household.sqlite3"
            database.migrate(path)
            engine = database.engine(path)
            settings = config.Config()
            settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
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
            self.assertIn(46, versions)
            self.assertIn(47, versions)
            self.assertTrue({"household_id", "calendar_id", "source_url", "status", "failure_count", "next_sync_at"}
                            <= subscription_columns)
            self.assertTrue({"source_type", "credentials_ciphertext"} <= subscription_columns)
            self.assertTrue({"provider_account_id", "external_calendar_id"} <= subscription_columns)
            self.assertTrue({"subscription_id", "external_uid", "recurrence_id", "event_id"} <= mapping_columns)
            self.assertTrue({"remote_href", "remote_etag"} <= mapping_columns)
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.downgrade(settings, "045_budget_record_management")
                connection.commit()
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "INSERT INTO households(id,name,timezone) VALUES('preserved-home','Preserved home','UTC')")
                connection.exec_driver_sql("""INSERT INTO users
                    (id,household_id,username,password_hash,display_name,role)
                    VALUES('preserved-owner','preserved-home','preserved','hash','Owner','owner')""")
                connection.exec_driver_sql("""INSERT INTO calendar_subscriptions
                    (id,household_id,calendar_id,name,source_url,status,etag,last_modified,last_sync_at,
                     next_sync_at,failure_count,created_by,created_at,updated_at)
                    VALUES('preserved-feed','preserved-home','preserved-home:family','Legacy school',
                     'https://calendar.example/feed.ics?private=secret','synced','etag-1','modified-1',
                     '2026-12-02T12:00:00Z','2026-12-03T12:00:00Z',2,'preserved-owner',
                     '2026-12-01T10:00:00Z','2026-12-02T12:00:00Z')""")
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.upgrade(settings, "head")
                connection.commit()
            with engine.connect() as connection:
                preserved = connection.exec_driver_sql("""SELECT id,household_id,calendar_id,name,source_url,
                    status,etag,last_modified,last_sync_at,next_sync_at,failure_count,created_by,created_at,
                    updated_at,source_type,credentials_ciphertext FROM calendar_subscriptions
                    WHERE id='preserved-feed'""").mappings().one()
                version = connection.exec_driver_sql("SELECT max(version) FROM schema_migrations").scalar_one()
                event_trigger = connection.exec_driver_sql("""SELECT sql FROM sqlite_master
                    WHERE type='trigger' AND name='calendar_subscription_event_insert'""").scalar_one_or_none()
            self.assertEqual(tuple(preserved.values()), (
                "preserved-feed", "preserved-home", "preserved-home:family", "Legacy school",
                "https://calendar.example/feed.ics?private=secret", "synced", "etag-1", "modified-1",
                "2026-12-02T12:00:00Z", "2026-12-03T12:00:00Z", 2, "preserved-owner",
                "2026-12-01T10:00:00Z", "2026-12-02T12:00:00Z", "ics", None,
            ))
            self.assertEqual(version, 50)
            self.assertIn("calendar_subscriptions", event_trigger)
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.downgrade(settings, "046_caldav_read_only_sources")
                connection.commit()
            with engine.connect() as connection:
                downgraded_columns = {row[1] for row in connection.exec_driver_sql(
                    "PRAGMA table_info(calendar_subscriptions)").all()}
                self.assertNotIn("provider_account_id", downgraded_columns)
                self.assertIsNone(connection.exec_driver_sql(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='calendar_provider_accounts'").scalar_one_or_none())
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.upgrade(settings, "head")
                connection.commit()
            with engine.connect() as connection:
                preserved_after_cycle = connection.exec_driver_sql(
                    "SELECT id,source_type,source_url FROM calendar_subscriptions WHERE id='preserved-feed'").one()
            self.assertEqual(tuple(preserved_after_cycle), (
                "preserved-feed", "ics", "https://calendar.example/feed.ics?private=secret"))
            database.engine.cache_clear()

    def test_migration_049_preserves_existing_caldav_event_mappings(self):
        from alembic import command, config

        with tempfile.TemporaryDirectory(prefix="household-six-calendar-migration-049-") as temp:
            path = Path(temp) / "household.sqlite3"
            database.migrate(path)
            engine = database.engine(path)
            settings = config.Config()
            settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.downgrade(settings, "048_meal_leftovers")
                connection.commit()
            with engine.begin() as connection:
                connection.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home-49','Home','UTC')")
                connection.exec_driver_sql("""INSERT INTO users
                    (id,household_id,username,password_hash,display_name,role)
                    VALUES('owner-49','home-49','owner-49','hash','Owner','owner')""")
                connection.exec_driver_sql("""INSERT INTO calendar_subscriptions
                    (id,household_id,calendar_id,name,source_url,next_sync_at,created_by)
                    VALUES('feed-49','home-49','home-49:family','Calendar','https://calendar.example/dav/',
                           '2026-12-05T00:00:00Z','owner-49')""")
                connection.exec_driver_sql("""INSERT INTO items
                    (id,household_id,kind,title,created_by)
                    VALUES('event-49','home-49','event','School','owner-49')""")
                connection.exec_driver_sql("""INSERT INTO calendar_events
                    (item_id,household_id,starts_at,ends_at,all_day,exceptions,ics_uid,event_timezone,category,calendar_id)
                    VALUES('event-49','home-49','2026-12-05','2026-12-06',1,'[]','school-49',
                           'UTC','school','home-49:family')""")
                connection.exec_driver_sql("""INSERT INTO calendar_subscription_events
                    (subscription_id,household_id,external_uid,recurrence_id,event_id,last_seen_at)
                    VALUES('feed-49','home-49','school-49','','event-49','2026-12-04T00:00:00Z')""")
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.upgrade(settings, "head")
                connection.commit()
            with engine.connect() as connection:
                mapped = connection.exec_driver_sql("""SELECT m.subscription_id,m.household_id,m.external_uid,
                    m.recurrence_id,m.event_id,m.last_seen_at,m.remote_href,m.remote_etag,i.title,e.ics_uid
                    FROM calendar_subscription_events m JOIN items i ON i.id=m.event_id
                    JOIN calendar_events e ON e.item_id=m.event_id WHERE m.event_id='event-49'""").one()
                version = connection.exec_driver_sql("SELECT max(version) FROM schema_migrations").scalar_one()
            self.assertEqual(tuple(mapped), (
                "feed-49", "home-49", "school-49", "", "event-49", "2026-12-04T00:00:00Z",
                None, None, "School", "school-49",
            ))
            self.assertEqual(version, 50)
            database.engine.cache_clear()

    def test_migration_050_keeps_existing_sources_read_only_and_mappings_intact(self):
        from alembic import command, config

        with tempfile.TemporaryDirectory(prefix="household-six-calendar-migration-050-") as temp:
            path = Path(temp) / "household.sqlite3"
            database.migrate(path)
            engine = database.engine(path)
            settings = config.Config()
            settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.downgrade(settings, "049_caldav_resource_metadata")
                connection.commit()
            with engine.begin() as connection:
                connection.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home-50','Home','UTC')")
                connection.exec_driver_sql("""INSERT INTO users
                    (id,household_id,username,password_hash,display_name,role)
                    VALUES('owner-50','home-50','owner-50','hash','Owner','owner')""")
                connection.exec_driver_sql("""INSERT INTO calendar_subscriptions
                    (id,household_id,calendar_id,name,source_url,source_type,credentials_ciphertext,next_sync_at,created_by)
                    VALUES('feed-50','home-50','home-50:family','iCloud','https://calendar.example/dav/',
                           'caldav',X'010203','2026-12-05T00:00:00Z','owner-50')""")
                connection.exec_driver_sql("""INSERT INTO items
                    (id,household_id,kind,title,created_by)
                    VALUES('event-50','home-50','event','School','owner-50')""")
                connection.exec_driver_sql("""INSERT INTO calendar_events
                    (item_id,household_id,starts_at,ends_at,all_day,exceptions,ics_uid,event_timezone,category,calendar_id)
                    VALUES('event-50','home-50','2026-12-05','2026-12-06',1,'[]','school-50',
                           'UTC','school','home-50:family')""")
                connection.exec_driver_sql("""INSERT INTO calendar_subscription_events
                    (subscription_id,household_id,external_uid,recurrence_id,event_id,last_seen_at,remote_href,remote_etag)
                    VALUES('feed-50','home-50','school-50','','event-50','2026-12-04T00:00:00Z',
                           '/dav/legacy.ics','\"legacy-etag\"')""")
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.upgrade(settings, "head")
                connection.commit()
            with engine.connect() as connection:
                subscription = connection.exec_driver_sql("""SELECT id,household_id,source_type,sync_mode
                    FROM calendar_subscriptions WHERE id='feed-50'""").one()
                mapping = connection.exec_driver_sql("""SELECT subscription_id,household_id,external_uid,
                    recurrence_id,event_id,remote_href,remote_etag,origin FROM calendar_subscription_events
                    WHERE event_id='event-50'""").one()
                jobs = connection.exec_driver_sql("SELECT count(*) FROM calendar_outbound_jobs").scalar_one()
                version = connection.exec_driver_sql("SELECT max(version) FROM schema_migrations").scalar_one()
                with self.assertRaises(Exception):
                    connection.exec_driver_sql("UPDATE calendar_subscriptions SET sync_mode='unknown' WHERE id='feed-50'")
                connection.exec_driver_sql("""INSERT INTO calendar_subscriptions
                    (id,household_id,calendar_id,name,source_url,source_type,credentials_ciphertext,
                     sync_mode,next_sync_at,created_by)
                    VALUES('feed-50-write','home-50','home-50:family','Writable','https://calendar.example/dav/',
                           'caldav',X'010203','bidirectional','2026-12-05T00:00:00Z','owner-50')""")
                with self.assertRaises(Exception):
                    connection.exec_driver_sql("""INSERT INTO calendar_subscriptions
                        (id,household_id,calendar_id,name,source_url,source_type,credentials_ciphertext,
                         sync_mode,next_sync_at,created_by)
                        VALUES('feed-50-duplicate','home-50','home-50:family','Duplicate','https://calendar.example/dav/',
                               'caldav',X'010203','bidirectional','2026-12-05T00:00:00Z','owner-50')""")
            self.assertEqual(tuple(subscription), ("feed-50", "home-50", "caldav", "read_only"))
            self.assertEqual(tuple(mapping), (
                "feed-50", "home-50", "school-50", "", "event-50", "/dav/legacy.ics", '\"legacy-etag\"', "remote",
            ))
            self.assertEqual(jobs, 0)
            self.assertEqual(version, 50)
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

    def create_bidirectional_feed(self):
        data = {"name": "Writable calendar", "sourceType": "caldav",
                "url": "https://calendar.example/dav/family/", "username": "family@example.test",
                "appPassword": "disposable-app-password", "calendarId": self.feed_calendar(),
                "syncMode": "bidirectional", "mutationId": str(uuid.uuid4())}
        with patch.dict(os.environ, {"CALDAV_CREDENTIALS_KEY": "61" * 32}):
            status, saved, _entity = create_subscription(
                self.engine, self.actor(), data, resolver=lambda _host: ["8.8.8.8"],
                allow_bidirectional=True,
            )
        self.assertEqual(status, 201)
        return saved

    def create_outbound_event(self):
        status, event, _entity = self.calendar.write(self.engine, self.actor(), "calendar.create", None, {
            "mutationId": str(uuid.uuid4()), "title": "Local calendar version", "details": "Local notes",
            "start": "2035-04-06", "end": "2035-04-07", "allDay": True,
            "calendarId": self.feed_calendar(),
        })
        self.assertEqual(status, 201)
        with self.engine.connect() as connection:
            job_id = connection.exec_driver_sql(
                "SELECT id FROM calendar_outbound_jobs WHERE event_id=?", (event["id"],)
            ).scalar_one()
        return event, job_id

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

    def test_create_caldav_subscription_encrypts_credentials_and_scopes_them(self):
        data = {"name": "iCloud Family", "sourceType": "caldav",
                "url": "https://caldav.example/dav/family/", "username": "family@example.test",
                "appPassword": "secret-app-password", "calendarId": self.feed_calendar(),
                "mutationId": str(uuid.uuid4())}
        with patch.dict(os.environ, {"CALDAV_CREDENTIALS_KEY": "61" * 32}):
            status, saved, entity = create_subscription(self.engine, self.actor(), data,
                                                        resolver=lambda _host: ["8.8.8.8"])
            self.assertEqual(status, 201)
            self.assertEqual(saved["sourceType"], "caldav")
            self.assertNotIn("username", saved)
            self.assertNotIn("password", repr(saved))
            with self.engine.connect() as connection:
                record = connection.exec_driver_sql(
                    "SELECT source_type,credentials_ciphertext FROM calendar_subscriptions WHERE id=?", (entity,)
                ).mappings().one()
            self.assertEqual(record["source_type"], "caldav")
            self.assertNotIn(b"secret-app-password", record["credentials_ciphertext"])
            self.assertEqual(decrypt_caldav_credentials(record["credentials_ciphertext"], entity, "home"),
                             ("family@example.test", "secret-app-password"))
            with self.assertRaises(DomainError):
                decrypt_caldav_credentials(record["credentials_ciphertext"], entity, "other")

    def test_bidirectional_caldav_requires_feature_opt_in_and_an_isolated_source(self):
        data = {"name": "iCloud Writable", "sourceType": "caldav",
                "url": "https://calendar.example/dav/writable/", "username": "family@example.test",
                "appPassword": "application-password", "calendarId": self.feed_calendar(),
                "syncMode": "bidirectional", "mutationId": str(uuid.uuid4())}
        with patch.dict(os.environ, {"CALDAV_CREDENTIALS_KEY": "61" * 32}):
            with self.assertRaises(DomainError) as disabled:
                create_subscription(self.engine, self.actor(), data, resolver=lambda _host: ["8.8.8.8"])
            self.assertEqual(disabled.exception.status, 403)
            with self.assertRaises(DomainError) as non_caldav:
                create_subscription(self.engine, self.actor(), {**data, "sourceType": "ics",
                    "url": "https://calendar.example/feed.ics"}, resolver=lambda _host: ["8.8.8.8"],
                    allow_bidirectional=True)
            self.assertEqual(non_caldav.exception.status, 422)
            status, saved, _entity = create_subscription(
                self.engine, self.actor(), data, resolver=lambda _host: ["8.8.8.8"], allow_bidirectional=True)
            self.assertEqual(status, 201)
            self.assertEqual(saved["syncMode"], "bidirectional")
            with self.assertRaises(DomainError) as duplicate:
                create_subscription(self.engine, self.actor(), {**data, "mutationId": str(uuid.uuid4())},
                                    resolver=lambda _host: ["8.8.8.8"], allow_bidirectional=True)
            self.assertEqual(duplicate.exception.status, 409)

    def test_keep_local_conflict_resolution_requeues_with_remote_etag_and_replays_safely(self):
        feed = self.create_bidirectional_feed()
        event, job_id = self.create_outbound_event()
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""UPDATE calendar_outbound_jobs SET status='conflict',
                safe_error_code='precondition_failed',last_remote_etag='\"remote-v2\"'
                WHERE id=? AND household_id='home'""", (job_id,))

        data = {"mutationId": str(uuid.uuid4()), "choice": "keep_local",
                "expectedVersion": event["version"]}
        resolved = calendar_subscriptions.resolve_outbound_conflict(
            self.engine, self.actor(), feed["id"], job_id, data,
        )
        self.assertEqual(resolved, {"id": job_id, "status": "pending", "choice": "keep_local"})
        with self.engine.connect() as connection:
            job = connection.exec_driver_sql("""SELECT status,expected_etag,attempt_count,safe_error_code,
                remote_payload FROM calendar_outbound_jobs WHERE id=? AND household_id='home'""",
                (job_id,)).mappings().one()
            local = connection.exec_driver_sql(
                "SELECT title,details,version FROM items WHERE id=? AND household_id='home'",
                (event["id"],),
            ).one()
        self.assertEqual(tuple(job.values()), ("pending", '"remote-v2"', 0, None, None))
        self.assertEqual(tuple(local), ("Local calendar version", "Local notes", event["version"]))

        replayed = calendar_subscriptions.resolve_outbound_conflict(
            self.engine, self.actor(), feed["id"], job_id, data,
        )
        self.assertEqual(replayed, {"id": job_id, "status": "pending", "replayed": True})

    def test_use_remote_conflict_resolution_applies_remote_event_and_replays_safely(self):
        import json

        feed = self.create_bidirectional_feed()
        event, job_id = self.create_outbound_event()
        remote_payload = json.dumps({
            "master": {"title": "Remote calendar version", "details": "Provider notes",
                       "start": "2035-04-07", "end": "2035-04-08", "allDay": True,
                       "timezone": "America/Chicago", "repeat": "", "rule": None,
                       "exceptions": [], "category": "school"},
            "overrides": [],
        }, separators=(",", ":")).encode("utf-8")
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""UPDATE calendar_outbound_jobs SET status='conflict',
                safe_error_code='precondition_failed',last_remote_etag='\"remote-v2\"',remote_payload=?
                WHERE id=? AND household_id='home'""", (remote_payload, job_id))

        data = {"mutationId": str(uuid.uuid4()), "choice": "use_remote",
                "expectedVersion": event["version"]}
        resolved = calendar_subscriptions.resolve_outbound_conflict(
            self.engine, self.actor(), feed["id"], job_id, data,
        )
        self.assertEqual(resolved, {"id": job_id, "status": "complete", "choice": "use_remote"})
        with self.engine.connect() as connection:
            current = connection.exec_driver_sql("""SELECT i.household_id,i.title,i.details,i.version,
                i.deleted_at,c.starts_at,c.ends_at,c.category FROM items i JOIN calendar_events c
                  ON c.item_id=i.id AND c.household_id=i.household_id
                WHERE i.id=? AND i.household_id='home'""", (event["id"],)).one()
            mapping = connection.exec_driver_sql("""SELECT origin,remote_etag FROM calendar_subscription_events
                WHERE subscription_id=? AND household_id='home' AND event_id=?""",
                (feed["id"], event["id"])).one()
            job = connection.exec_driver_sql("""SELECT status,safe_error_code,remote_payload
                FROM calendar_outbound_jobs WHERE id=? AND household_id='home'""", (job_id,)).one()
        self.assertEqual(tuple(current), (
            "home", "Remote calendar version", "Provider notes", event["version"] + 1,
            None, "2035-04-07", "2035-04-08", "school",
        ))
        self.assertEqual(tuple(mapping), ("remote", '"remote-v2"'))
        self.assertEqual(tuple(job), ("complete", None, None))

        replayed = calendar_subscriptions.resolve_outbound_conflict(
            self.engine, self.actor(), feed["id"], job_id, data,
        )
        self.assertEqual(replayed, {"id": job_id, "status": "complete", "replayed": True})

    def test_google_subscription_is_household_bound_and_syncs_a_read_only_snapshot(self):
        tokens = {"access_token": "provider-access", "refresh_token": "provider-refresh",
                  "expires_at": "2027-01-01T00:00:00+00:00", "token_type": "Bearer"}
        event_data = {"name": "Google school", "sourceType": "google",
                      "providerAccountId": "account-home", "externalCalendarId": "school-calendar",
                      "calendarId": self.feed_calendar(), "mutationId": str(uuid.uuid4())}
        with patch.dict(os.environ, {"CALENDAR_PROVIDER_CREDENTIALS_KEY": "65" * 32}):
            account = calendar_providers.save_provider_account(
                self.engine, self.actor(), "google", tokens)
            with self.engine.begin() as connection:
                connection.exec_driver_sql(
                    "UPDATE calendar_provider_accounts SET id='account-home' WHERE id=?", (account["id"],))
            status, saved, entity = create_subscription(self.engine, self.actor(), event_data)
            self.assertEqual(status, 201)
            self.assertEqual(saved["sourceType"], "google")
            self.assertNotIn("externalCalendarId", saved)
            with self.engine.connect() as connection:
                stored = connection.exec_driver_sql("""SELECT provider_account_id,external_calendar_id,source_url
                    FROM calendar_subscriptions WHERE id=?""", (entity,)).mappings().one()
            self.assertEqual(stored["provider_account_id"], "account-home")
            self.assertEqual(stored["external_calendar_id"], "school-calendar")
            self.assertNotIn("school-calendar", stored["source_url"])

            snapshot = FeedResponse(200, self.ics(self.event("google-uid", "School event")).encode(),
                                   None, None)
            with patch.object(calendar_providers, "provider_subscription_snapshot",
                              return_value=snapshot) as provider_fetch:
                synced = sync_subscription(self.engine, entity, household_id="home",
                                           now=datetime(2026, 12, 3, 15, tzinfo=timezone.utc))
            provider_fetch.assert_called_once()
            self.assertEqual(synced["status"], "synced")
            event = next(item for item in self.calendar.load(
                self.engine, self.actor(), "2026-12-03", "2026-12-04")["events"]
                if item["title"] == "School event")
            self.assertTrue(event["readOnly"])

    def test_provider_subscription_rejects_an_account_from_another_household(self):
        tokens = {"access_token": "provider-access", "refresh_token": "provider-refresh",
                  "expires_at": "2027-01-01T00:00:00+00:00", "token_type": "Bearer"}
        with patch.dict(os.environ, {"CALENDAR_PROVIDER_CREDENTIALS_KEY": "65" * 32}):
            account = calendar_providers.save_provider_account(
                self.engine, self.actor("foreign"), "google", tokens)
            data = {"name": "Foreign calendar", "sourceType": "google",
                    "providerAccountId": account["id"], "externalCalendarId": "foreign-id",
                    "calendarId": self.feed_calendar(), "mutationId": str(uuid.uuid4())}
            with self.assertRaises(DomainError) as rejected:
                create_subscription(self.engine, self.actor(), data)
        self.assertEqual(rejected.exception.status, 422)

    def test_caldav_sync_uses_decrypted_household_credentials_and_keeps_events_read_only(self):
        data = {"name": "iCloud Family", "sourceType": "caldav",
                "url": "https://caldav.example/dav/family/", "username": "family@example.test",
                "appPassword": "secret-app-password", "calendarId": self.feed_calendar(),
                "mutationId": str(uuid.uuid4())}
        raw = self.ics(self.event("icloud-1", "Family dinner"))
        with patch.dict(os.environ, {"CALDAV_CREDENTIALS_KEY": "61" * 32}):
            _status, saved, _entity = create_subscription(
                self.engine, self.actor(), data, resolver=lambda _host: ["8.8.8.8"])
            with patch.object(calendar_subscriptions, "fetch_caldav_feed",
                              return_value=FeedResponse(200, raw.encode(), None, None)) as fetcher:
                result = sync_subscription(
                    self.engine, saved["id"], household_id="home",
                    fetcher=lambda *_args: FeedResponse(500, b"", None, None),
                    now=datetime(2026, 12, 3, 15, tzinfo=timezone.utc))

        fetcher.assert_called_once_with(data["url"], "family@example.test", "secret-app-password")
        self.assertEqual(result["status"], "synced")
        events = self.calendar.load(self.engine, self.actor(), "2026-12-03", "2026-12-04")["events"]
        event = next(item for item in events if item["title"] == "Family dinner")
        self.assertTrue(event["readOnly"])

    def test_caldav_sync_persists_remote_resource_href_and_etag_with_event_mapping(self):
        from alembic import command, config

        data = {"name": "iCloud Family", "sourceType": "caldav",
                "url": "https://caldav.example/dav/family/", "username": "family@example.test",
                "appPassword": "secret-app-password", "calendarId": self.feed_calendar(),
                "mutationId": str(uuid.uuid4())}
        raw = self.ics(self.event("icloud-resource-1", "Family dinner"))
        metadata = {"icloud-resource-1": {"href": "/dav/family/dinner.ics", "etag": '"v2"'}}
        with patch.dict(os.environ, {"CALDAV_CREDENTIALS_KEY": "61" * 32}):
            _status, saved, _entity = create_subscription(
                self.engine, self.actor(), data, resolver=lambda _host: ["8.8.8.8"])
            with patch.object(calendar_subscriptions, "fetch_caldav_feed",
                              return_value=FeedResponse(200, raw.encode(), None, None, metadata)):
                sync_subscription(self.engine, saved["id"], household_id="home",
                                  now=datetime(2026, 12, 3, 15, tzinfo=timezone.utc))
        with self.engine.connect() as connection:
            mapping = connection.exec_driver_sql("""SELECT external_uid,remote_href,remote_etag
                FROM calendar_subscription_events WHERE subscription_id=?""", (saved["id"],)).mappings().one()
        self.assertEqual(tuple(mapping.values()), ("icloud-resource-1", "/dav/family/dinner.ics", '"v2"'))
        settings = config.Config()
        settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
        with self.engine.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            settings.attributes["connection"] = connection
            with self.assertRaisesRegex(RuntimeError, "resource metadata while it is in use"):
                command.downgrade(settings, "048_meal_leftovers")
            connection.rollback()
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql(
                "SELECT remote_etag FROM calendar_subscription_events WHERE subscription_id=?",
                (saved["id"],)).scalar_one(), '"v2"')

    def test_scheduler_respects_enabled_provider_sources(self):
        if "allowed_sources" not in inspect.signature(sync_due).parameters:
            self.fail("calendar scheduler does not filter disabled provider sources")
        _, ics_feed, _ = self.create_feed("Public feed")
        data = {"name": "iCloud Family", "sourceType": "caldav",
                "url": "https://caldav.example/dav/family/", "username": "family@example.test",
                "appPassword": "secret-app-password", "calendarId": self.feed_calendar(),
                "mutationId": str(uuid.uuid4())}
        with patch.dict(os.environ, {"CALDAV_CREDENTIALS_KEY": "61" * 32}):
            _status, caldav_feed, _entity = create_subscription(
                self.engine, self.actor(), data, resolver=lambda _host: ["8.8.8.8"])
            moment = datetime.now(timezone.utc) + timedelta(minutes=1)
            raw = self.ics(self.event("caldav-due", "iCloud reminder"))
            from unittest.mock import Mock
            ics_fetcher = Mock(return_value=FeedResponse(200, self.ics().encode(), None, None))
            with patch.object(calendar_subscriptions, "fetch_caldav_feed",
                              return_value=FeedResponse(200, raw.encode(), None, None)) as caldav_fetcher:
                result = sync_due(self.engine, now=moment, max_jobs=2,
                                  fetcher=ics_fetcher, allowed_sources={"caldav"})

        ics_fetcher.assert_not_called()
        caldav_fetcher.assert_called_once_with(data["url"], data["username"], data["appPassword"])
        self.assertEqual([item["id"] for item in result], [caldav_feed["id"]])
        with self.engine.connect() as connection:
            public_status = connection.exec_driver_sql(
                "SELECT status FROM calendar_subscriptions WHERE id=?", (ics_feed["id"],)
            ).scalar_one()
        self.assertEqual(public_status, "pending")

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

    def test_global_due_feed_worker_keeps_imported_events_in_each_household(self):
        _, home_feed, _ = self.create_feed("Home feed")
        _, foreign_feed, _ = self.create_feed("Other feed", actor=self.actor("foreign"))
        now = datetime(2026, 12, 2, 15, tzinfo=timezone.utc)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""UPDATE calendar_subscriptions SET source_url=:url,next_sync_at=:due
                WHERE id=:id AND household_id=:household""", {
                "url": "https://calendar.example/home.ics", "due": now.isoformat(),
                "id": home_feed["id"], "household": "home",
            })
            connection.exec_driver_sql("""UPDATE calendar_subscriptions SET source_url=:url,next_sync_at=:due
                WHERE id=:id AND household_id=:household""", {
                "url": "https://calendar.example/other.ics", "due": now.isoformat(),
                "id": foreign_feed["id"], "household": "other",
            })

        fetched = []

        def fetcher(url, *_args):
            fetched.append(url)
            title = "Home calendar sentinel" if url.endswith("home.ics") else "Other calendar sentinel"
            return FeedResponse(200, self.ics(self.event(title, title)).encode(), '"scoped"', None)

        completed = sync_due(self.engine, now=now, max_jobs=2, fetcher=fetcher)

        self.assertEqual(len(completed), 2)
        self.assertEqual(set(fetched), {
            "https://calendar.example/home.ics", "https://calendar.example/other.ics",
        })
        with self.engine.connect() as connection:
            imported = connection.exec_driver_sql("""SELECT s.household_id,i.title
                FROM calendar_subscription_events mapping
                JOIN calendar_subscriptions s ON s.id=mapping.subscription_id
                    AND s.household_id=mapping.household_id
                JOIN items i ON i.id=mapping.event_id AND i.household_id=mapping.household_id
                ORDER BY s.household_id,i.title""").all()
        self.assertEqual(imported, [
            ("home", "Home calendar sentinel"),
            ("other", "Other calendar sentinel"),
        ], msg=f"completed={completed!r}")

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

    def test_unlinking_bidirectional_caldav_keeps_locally_created_calendar_events(self):
        calendar_id = self.feed_calendar()
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""INSERT INTO calendar_subscriptions
                (id,household_id,calendar_id,name,source_url,source_type,credentials_ciphertext,sync_mode,
                 next_sync_at,created_by)
                VALUES('writable-feed','home',?,'Writable feed','https://calendar.example/dav/',
                       'caldav',X'010203','bidirectional','2099-01-01T00:00:00Z','owner')""",
                (calendar_id,))
        _, local_event, _ = self.calendar.write(self.engine, self.actor(), "calendar.create", None, {
            "mutationId": str(uuid.uuid4()), "title": "Family-created event", "details": "",
            "start": "2026-12-04", "end": "2026-12-05", "allDay": True,
            "assignedTo": "", "timezone": "America/Chicago", "calendarId": calendar_id,
        })

        self.assertEqual(delete_subscription(self.engine, self.actor(), "writable-feed",
                                             {"mutationId": str(uuid.uuid4())})[0], 204)
        with self.engine.connect() as connection:
            event = connection.exec_driver_sql("SELECT title,deleted_at FROM items WHERE id=?",
                                               (local_event["id"],)).mappings().one()
            linked_rows = connection.exec_driver_sql("""SELECT
                (SELECT count(*) FROM calendar_subscription_events WHERE subscription_id='writable-feed'),
                (SELECT count(*) FROM calendar_outbound_jobs WHERE subscription_id='writable-feed')""").one()
        self.assertEqual((event["title"], event["deleted_at"]), ("Family-created event", None))
        self.assertEqual(tuple(linked_rows), (0, 0))


if __name__ == "__main__":
    unittest.main()
