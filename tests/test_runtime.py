"""Run against Uvicorn with HOUSEHOLD_SIX_LIVE=1 and a disposable DB."""
import http.cookiejar
from io import BytesIO
import json
import os
import re
import shutil
import sqlite3
import socket
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, timedelta

from PIL import Image

from app.security import hash_password

VIDEO_MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41"
THUMBNAIL_JPEG = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x03\x01\x11\x00\x02\xff\xd9"


def small_valid_png():
    image = BytesIO()
    Image.new("RGBA", (1, 1), (35, 90, 60, 255)).save(image, format="PNG")
    return image.getvalue()


@unittest.skipUnless(os.environ.get("HOUSEHOLD_SIX_LIVE") == "1", "requires loopback sockets")
class RuntimeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database_path = Path(directory.name, "household.sqlite3")
        self.base = os.environ.get("HOUSEHOLD_SIX_TEST_URL", "http://127.0.0.1:18763")
        log = tempfile.TemporaryFile()
        self.addCleanup(log.close)
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("inline_server.py"))],
            env={**os.environ, "BIND_ADDRESS": "127.0.0.1", "APP_PORT": self.base.rsplit(":", 1)[1],
                 "DATA_DIR": directory.name, "APP_URL": self.base, "HOUSEHOLD_TIMEZONE": "America/Chicago",
                 "REMINDER_POLL_SECONDS": "1", "CALENDAR_ICS_SUBSCRIPTIONS_ENABLED": "false",
                 "CALENDAR_CALDAV_ENABLED": "false", "CALDAV_CREDENTIALS_KEY": "",
                 "CALENDAR_GOOGLE_ENABLED": "false", "CALENDAR_MICROSOFT_ENABLED": "false",
                 "GOOGLE_CALENDAR_CLIENT_ID": "", "GOOGLE_CALENDAR_CLIENT_SECRET": "",
                 "MICROSOFT_CALENDAR_CLIENT_ID": "", "MICROSOFT_CALENDAR_CLIENT_SECRET": "",
                 "CALENDAR_PROVIDER_CREDENTIALS_KEY": ""},
            stdout=log, stderr=log,
        )

        def stop():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)

        self.addCleanup(stop)
        for _ in range(100):
            if process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(self.base + "/api/health", timeout=1) as response:
                    if response.headers.get("Server") == "uvicorn" and Path(directory.name, "household.sqlite3").is_file():
                        return
            except OSError:
                pass
            time.sleep(.05)
        log.seek(0)
        raise AssertionError("Uvicorn did not start the app: " + log.read().decode()[-4000:])

    def client(self):
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(self, client, path, data=None, *, headers=None, method=None):
        body = json.dumps(data).encode() if data is not None else None
        request = urllib.request.Request(self.base + path, body,
                                         {"Content-Type": "application/json", **(headers or {})}, method=method)
        try:
            response = client.open(request, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            self.assertIn("no-store", response.headers["Cache-Control"])
            raw = response.read()
            return response.status, json.loads(raw) if raw else None

    def request_status(self, client, path, *, method=None):
        request = urllib.request.Request(self.base + path, method=method)
        try:
            response = client.open(request, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            self.assertIn("no-store", response.headers["Cache-Control"])
            return response.status

    def start_subscription_server(self, *, caldav_enabled=False, caldav_bidirectional_enabled=False,
                                  google_enabled=False, microsoft_enabled=False, trusted_proxy_ips=""):
        directory = tempfile.TemporaryDirectory(prefix="household-six-ics-runtime-")
        self.addCleanup(directory.cleanup)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        log = tempfile.TemporaryFile()
        self.addCleanup(log.close)
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("inline_server.py"))],
            env={**os.environ, "BIND_ADDRESS": "127.0.0.1", "APP_PORT": str(port), "DATA_DIR": directory.name,
                 "APP_URL": base, "TRUSTED_PROXY_IPS": trusted_proxy_ips,
                 "HOUSEHOLD_TIMEZONE": "America/Chicago", "REMINDER_POLL_SECONDS": "1",
                 "CALENDAR_ICS_SUBSCRIPTIONS_ENABLED": "true",
                 "CALENDAR_CALDAV_ENABLED": "true" if caldav_enabled else "false",
                 "CALENDAR_CALDAV_BIDIRECTIONAL_ENABLED": "true" if caldav_bidirectional_enabled else "false",
                 "CALDAV_CREDENTIALS_KEY": "61" * 32 if caldav_enabled else "",
                 "CALENDAR_GOOGLE_ENABLED": "true" if google_enabled else "false",
                 "CALENDAR_MICROSOFT_ENABLED": "true" if microsoft_enabled else "false",
                 "GOOGLE_CALENDAR_CLIENT_ID": "google-test-client" if google_enabled else "",
                 "GOOGLE_CALENDAR_CLIENT_SECRET": "google-test-secret" if google_enabled else "",
                 "MICROSOFT_CALENDAR_CLIENT_ID": "microsoft-test-client" if microsoft_enabled else "",
                 "MICROSOFT_CALENDAR_CLIENT_SECRET": "microsoft-test-secret" if microsoft_enabled else "",
                 "CALENDAR_PROVIDER_CREDENTIALS_KEY": "62" * 32
                     if google_enabled or microsoft_enabled else ""}, stdout=log, stderr=log,
        )

        def stop():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)

        self.addCleanup(stop)
        for _ in range(100):
            if process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(base + "/api/health", timeout=1) as response:
                    if response.headers.get("Server") == "uvicorn":
                        self.base = base
                        self.database_path = Path(directory.name, "household.sqlite3")
                        return
            except OSError:
                pass
            time.sleep(.05)
        log.seek(0)
        raise AssertionError("Subscription Uvicorn did not start: " + log.read().decode()[-4000:])

    def test_unauthenticated_requests_to_every_non_public_api_route_are_denied(self):
        from app import server

        public_routes = {
            ("GET", "/api/health"),
            ("GET", "/api/setup-state"),
            ("GET", "/api/me"),
            ("POST", "/api/setup"),
            ("POST", "/api/login"),
            ("POST", "/api/invitations/redeem"),
        }
        client = self.client()
        protected = 0
        for route in server.app.routes:
            path_template = getattr(route, "path", "")
            if not path_template.startswith("/api/"):
                continue
            methods = set(getattr(route, "methods", ()) or ()) & {"GET", "POST", "PUT", "PATCH", "DELETE"}
            for method in methods:
                if (method, path_template) in public_routes:
                    continue
                path = re.sub(r"\{[^{}]+\}", "route-audit-id", path_template)
                data = None if method == "GET" else {}
                status, _ = self.request(client, path, data, method=method)
                self.assertEqual(status, 401, f"unauthenticated {method} {path_template} should be denied")
                protected += 1

        self.assertGreater(protected, 50)

    def test_auth_throttle_uses_forwarded_ip_only_for_explicitly_trusted_proxy(self):
        from app import auth_limits

        forwarded_address = "203.0.113.9"

        def failed_login_and_buckets(trusted_proxy_ips):
            self.start_subscription_server(trusted_proxy_ips=trusted_proxy_ips)
            status, _ = self.request(
                self.client(), "/api/login", {"username": "unknown-proxy-test", "password": "invalid"},
                headers={"X-Forwarded-For": forwarded_address},
            )
            self.assertEqual(status, 401)
            with sqlite3.connect(self.database_path) as connection:
                return {row[0] for row in connection.execute(
                    "SELECT bucket_hash FROM auth_rate_limits").fetchall()}

        untrusted_buckets = failed_login_and_buckets("")
        self.assertIn(auth_limits._bucket_hash("ip:127.0.0.1"), untrusted_buckets)
        self.assertNotIn(auth_limits._bucket_hash(f"ip:{forwarded_address}"), untrusted_buckets)

        trusted_buckets = failed_login_and_buckets("127.0.0.1/32")
        self.assertIn(auth_limits._bucket_hash(f"ip:{forwarded_address}"), trusted_buckets)
        self.assertNotIn(auth_limits._bucket_hash("ip:127.0.0.1"), trusted_buckets)

    def test_calendar_subscriptions_are_default_off_and_feature_enabled_routes_are_scoped(self):
        owner, child, display, foreign = (self.client() for _ in range(4))
        owner_auth = self.setup_owner(owner)
        create_fields = {"name": "School feed", "url": "https://calendar.example/feed.ics?secret=private-value",
                         "calendarId": "", "mutationId": str(uuid.uuid4()), "csrf": owner_auth["csrf"]}
        self.assertEqual(self.request(owner, "/api/calendar/subscriptions")[0], 404)
        self.assertEqual(self.request(owner, "/api/calendar/providers/google/connect", {
            "csrf": owner_auth["csrf"],
        })[0], 404)
        self.assertEqual(self.request(owner, "/api/calendar/subscriptions", create_fields)[0], 404)
        self.assertEqual(self.request(owner, "/api/calendar/subscriptions/discover", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "url": "https://calendar.example/", "username": "family@example.test",
            "appPassword": "private-app-password",
        })[0], 404)

        self.start_subscription_server()
        clients = {role: self.client() for role in ("owner", "admin", "adult", "child", "display")}
        owner, child, display = clients["owner"], clients["child"], clients["display"]
        foreign = self.client()
        owner_auth = self.setup_owner(owner)
        calendar_id = self.request(owner, "/api/calendars")[1]["calendars"][0]["id"]
        for role in ("admin", "adult", "child", "display"):
            self.assertEqual(self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": role.title(), "username": role,
                "role": role, "password": "A disposable passphrase",
            })[0], 201)
        auth = {"owner": owner_auth}
        for role in ("admin", "adult", "child", "display"):
            status, auth[role] = self.request(clients[role], "/api/login", {
                "username": role, "password": "A disposable passphrase",
            })
            self.assertEqual(status, 200)

        for role, client in clients.items():
            status, visible = self.request(client, "/api/calendar/subscriptions")
            self.assertEqual(status, 200, role)
            self.assertNotIn("url", repr(visible))

        for role in ("admin", "adult"):
            status, managed = self.request(clients[role], "/api/calendar/subscriptions", {
                "csrf": auth[role]["csrf"], "mutationId": str(uuid.uuid4()),
                "name": f"{role.title()} feed", "url": f"https://calendar.example/{role}.ics?secret={role}",
                "calendarId": calendar_id,
            })
            self.assertEqual(status, 201, role)
            self.assertNotIn("secret", repr(managed))
            self.assertEqual(self.request(clients[role], f"/api/calendar/subscriptions/{managed['id']}", {
                "csrf": auth[role]["csrf"], "mutationId": str(uuid.uuid4()),
            }, method="DELETE")[0], 204, role)

        for role in ("child", "display"):
            self.assertEqual(self.request(clients[role], "/api/calendar/subscriptions", {
                "csrf": auth[role]["csrf"], "mutationId": str(uuid.uuid4()),
                "name": f"{role.title()} feed", "url": f"https://calendar.example/{role}.ics",
                "calendarId": calendar_id,
            })[0], 403, role)

        disabled_caldav = {"csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
                           "name": "Disabled CalDAV", "sourceType": "caldav",
                           "url": "https://calendar.example/dav/family/", "username": "family@example.test",
                           "appPassword": "private-app-password", "calendarId": calendar_id}
        self.assertEqual(self.request(owner, "/api/calendar/subscriptions", disabled_caldav)[0], 404)

        fields = {"name": "School feed", "url": "https://calendar.example/feed.ics?secret=private-value",
                  "calendarId": calendar_id, "mutationId": str(uuid.uuid4()), "csrf": owner_auth["csrf"]}
        status, created = self.request(owner, "/api/calendar/subscriptions", fields)
        self.assertEqual(status, 201)
        self.assertNotIn("private-value", repr(created))
        listed = self.request(owner, "/api/calendar/subscriptions")[1]["subscriptions"]
        self.assertEqual([item["id"] for item in listed], [created["id"]])
        self.assertNotIn("url", listed[0])
        self.assertNotIn("private-value", repr(listed))

        sync_path = f"/api/calendar/subscriptions/{created['id']}/sync"
        delete_path = f"/api/calendar/subscriptions/{created['id']}"
        self.assertEqual(self.request(owner, sync_path, {"csrf": "wrong"})[0], 403)
        self.assertEqual(self.request(child, sync_path, {"csrf": auth["child"]["csrf"]})[0], 403)
        self.assertEqual(self.request(display, sync_path, {"csrf": auth["display"]["csrf"]})[0], 403)
        self.assertEqual(self.request(child, delete_path, {
            "csrf": auth["child"]["csrf"], "mutationId": str(uuid.uuid4()),
        }, method="DELETE")[0], 403)

        foreign_auth = self.setup_foreign_owner(foreign)
        foreign_create_status, _foreign_create = self.request(foreign, "/api/calendar/subscriptions", {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "name": "Foreign feed on another household calendar",
            "url": "https://calendar.example/foreign.ics", "calendarId": calendar_id,
        })
        self.assertEqual(foreign_create_status, 422)
        self.assertEqual(self.request(foreign, "/api/calendar/subscriptions")[1]["subscriptions"], [])
        self.assertEqual([item["id"] for item in
                          self.request(owner, "/api/calendar/subscriptions")[1]["subscriptions"]], [created["id"]])
        self.assertEqual(self.request(foreign, sync_path, {"csrf": foreign_auth["csrf"]})[0], 404)
        self.assertEqual(self.request(foreign, delete_path, {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()),
        }, method="DELETE")[0], 404)

        with sqlite3.connect(self.database_path) as connection:
            connection.execute("UPDATE calendar_subscriptions SET source_url=? WHERE id=?",
                               ("https://127.0.0.1/feed.ics?private=transport-secret", created["id"]))
        status, rejected = self.request(owner, sync_path, {"csrf": owner_auth["csrf"]})
        self.assertEqual((status, rejected["status"], rejected["safeErrorCode"]), (200, "error", "unsafe_destination"))
        self.assertNotIn("transport-secret", repr(rejected))

        self.assertEqual(self.request(owner, delete_path, {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
        }, method="DELETE")[0], 204)
        self.assertEqual(self.request(owner, "/api/calendar/subscriptions")[1]["subscriptions"], [])

    def test_google_provider_oauth_is_adult_only_one_use_and_session_bound(self):
        self.start_subscription_server(google_enabled=True)
        owner = self.client()
        owner_auth = self.setup_owner(owner)
        status, enabled = self.request(owner, "/api/calendar/subscriptions")
        self.assertEqual(status, 200)
        self.assertTrue(enabled["googleEnabled"])
        self.assertEqual(enabled["providers"], [])

        self.assertEqual(self.request(owner, "/api/calendar/providers/google/connect", {
            "csrf": "bad",
        })[0], 403)
        status, data = self.request(owner, "/api/calendar/providers/google/connect", {
            "csrf": owner_auth["csrf"],
        })
        self.assertEqual(status, 200)
        authorization = urllib.parse.urlsplit(data["authorizationUrl"])
        self.assertEqual(authorization.hostname, "accounts.google.com")
        values = urllib.parse.parse_qs(authorization.query)
        self.assertEqual(values["scope"], ["https://www.googleapis.com/auth/calendar.readonly"])
        self.assertEqual(values["code_challenge_method"], ["S256"])
        self.assertEqual(values["redirect_uri"], [
            self.base + "/api/calendar/providers/google/callback",
        ])
        state = values["state"][0]
        with sqlite3.connect(self.database_path) as connection:
            stored_state = connection.execute(
                "SELECT state_hash,session_id_hash FROM calendar_oauth_states").fetchone()
        self.assertNotIn(state, stored_state[0])
        self.assertEqual(len(stored_state[0]), 64)
        malformed_state = urllib.parse.urlencode({"error": "access_denied", "state": "é" * 32})
        self.assertEqual(self.request(owner,
            f"/api/calendar/providers/google/callback?{malformed_state}")[0], 400)

        child = self.client()
        self.assertEqual(self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "oauth-child",
            "role": "child", "password": "A disposable passphrase",
        })[0], 201)
        child_auth = self.request(child, "/api/login", {
            "username": "oauth-child", "password": "A disposable passphrase",
        })[1]
        self.assertEqual(self.request(child, "/api/calendar/providers/google/connect", {
            "csrf": child_auth["csrf"],
        })[0], 403)
        foreign = self.client()
        foreign_auth = self.setup_foreign_owner(foreign)
        foreign_connect_status, foreign_connect = self.request(foreign, "/api/calendar/providers/google/connect", {
            "csrf": foreign_auth["csrf"],
        })
        self.assertEqual(foreign_connect_status, 200)
        foreign_state = urllib.parse.parse_qs(
            urllib.parse.urlsplit(foreign_connect["authorizationUrl"]).query
        )["state"][0]
        self.assertNotEqual(foreign_state, state)
        self.assertEqual(self.request(owner,
            f"/api/calendar/providers/google/callback?error=access_denied&state={foreign_state}")[0], 400)
        self.assertEqual(self.request(foreign, f"/api/calendar/providers/google/callback?error=access_denied&state={state}")[0], 400)

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        jar = next(handler.cookiejar for handler in owner.handlers
                   if isinstance(handler, urllib.request.HTTPCookieProcessor))
        no_redirect = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect())
        callback = urllib.request.Request(
            self.base + f"/api/calendar/providers/google/callback?error=access_denied&state={state}")
        try:
            response = no_redirect.open(callback, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            self.assertEqual(response.status, 303)
            self.assertEqual(response.headers["Location"], self.base + "/?calendarProvider=cancelled")
            self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(self.request(owner,
            f"/api/calendar/providers/google/callback?error=access_denied&state={state}")[0], 400)

    def test_provider_accounts_and_disconnects_are_scoped_to_the_request_household(self):
        from unittest.mock import patch

        from app import calendar_providers

        self.start_subscription_server(google_enabled=True)
        owner, foreign = self.client(), self.client()
        self.setup_owner(owner)
        owner_user = self.request(owner, "/api/me")[1]["user"]
        with sqlite3.connect(self.database_path) as connection:
            owner_household_id = connection.execute(
                "SELECT household_id FROM users WHERE id=?", (owner_user["id"],)).fetchone()[0]
        foreign_auth = self.setup_foreign_owner(foreign)
        account_id = "private-provider-account"
        tokens = {"access_token": "private-access-token", "refresh_token": "private-refresh-token",
                  "expires_at": "2035-04-06T00:00:00Z", "token_type": "Bearer"}
        with patch.dict(os.environ, {"CALENDAR_PROVIDER_CREDENTIALS_KEY": "62" * 32}):
            ciphertext = calendar_providers.encrypt_provider_tokens(
                account_id, owner_household_id, "google", tokens)
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("""INSERT INTO calendar_provider_accounts
                (id,household_id,provider,display_name,token_ciphertext,expires_at,created_by)
                VALUES(?,?,'google','Google Calendar',?,?,?)""",
                (account_id, owner_household_id, ciphertext, tokens["expires_at"], owner_user["id"]))

        owner_accounts = self.request(owner, "/api/calendar/subscriptions")[1]["providers"]
        foreign_accounts = self.request(foreign, "/api/calendar/subscriptions")[1]["providers"]
        self.assertEqual([record["id"] for record in owner_accounts], [account_id])
        self.assertEqual(foreign_accounts, [])
        self.assertNotIn("private-access-token", repr(owner_accounts))
        self.assertEqual(self.request(foreign, "/api/calendar/providers/google/calendars")[0], 404)
        self.assertEqual(self.request(foreign, f"/api/calendar/providers/accounts/{account_id}", {
            "csrf": foreign_auth["csrf"],
        }, method="DELETE")[0], 404)
        self.assertEqual([record["id"] for record in
                          self.request(owner, "/api/calendar/subscriptions")[1]["providers"]], [account_id])

    def test_caldav_routes_require_explicit_enablement_and_hide_credentials(self):
        self.start_subscription_server(caldav_enabled=True)
        owner, child, display, foreign = self.client(), self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        calendar_id = self.request(owner, "/api/calendars")[1]["calendars"][0]["id"]
        status, child_profile = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child",
            "role": "child", "password": "A disposable passphrase",
        })
        self.assertEqual(status, 201)
        child_auth = self.request(child, "/api/login", {
            "username": "child", "password": "A disposable passphrase",
        })[1]
        status, display_profile = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Display", "username": "display",
            "role": "display", "password": "A disposable passphrase",
        })
        self.assertEqual(status, 201)
        display_auth = self.request(display, "/api/login", {
            "username": "display", "password": "A disposable passphrase",
        })[1]
        visible = self.request(owner, "/api/calendar/subscriptions")[1]
        self.assertTrue(visible["caldavEnabled"])
        self.assertFalse(visible["caldavBidirectionalEnabled"])
        self.assertTrue(visible["icsEnabled"])

        discover_fields = {"csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
                           "url": "https://127.0.0.1/", "username": "family@example.test",
                           "appPassword": "private-app-password"}
        status, rejected_discovery = self.request(owner, "/api/calendar/subscriptions/discover", discover_fields)
        self.assertEqual(status, 422)
        self.assertNotIn("family@example.test", repr(rejected_discovery))
        self.assertNotIn("private-app-password", repr(rejected_discovery))
        for actor, auth in ((child, child_auth), (display, display_auth)):
            self.assertEqual(self.request(actor, "/api/calendar/subscriptions/discover", {
                **discover_fields, "csrf": auth["csrf"], "mutationId": str(uuid.uuid4()),
            })[0], 403)

        secret_fields = {"csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
                         "name": "Family account", "sourceType": "caldav",
                         "url": "https://calendar.example/dav/family/", "username": "family@example.test",
                         "appPassword": "private-app-password", "calendarId": calendar_id}
        status, created = self.request(owner, "/api/calendar/subscriptions", secret_fields)
        self.assertEqual(status, 201)
        self.assertEqual(created["sourceType"], "caldav")
        self.assertNotIn("family@example.test", repr(created))
        self.assertNotIn("private-app-password", repr(created))
        listed = self.request(owner, "/api/calendar/subscriptions")[1]["subscriptions"]
        self.assertNotIn("family@example.test", repr(listed))
        self.assertNotIn("private-app-password", repr(listed))
        self.assertEqual(self.request(child, "/api/calendar/subscriptions", {
            **secret_fields, "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
        })[0], 403)
        foreign_auth = self.setup_foreign_owner(foreign)
        foreign_discovery = self.request(foreign, "/api/calendar/subscriptions/discover", {
            **discover_fields, "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()),
        })
        self.assertEqual(foreign_discovery[0], 422)
        self.assertNotIn("family@example.test", repr(foreign_discovery[1]))
        self.assertNotIn("private-app-password", repr(foreign_discovery[1]))
        self.assertEqual(self.request(foreign, f"/api/calendar/subscriptions/{created['id']}/sync", {
            "csrf": foreign_auth["csrf"],
        })[0], 404)
        with sqlite3.connect(self.database_path) as connection:
            encrypted = connection.execute(
                "SELECT credentials_ciphertext FROM calendar_subscriptions WHERE id=?", (created["id"],)
            ).fetchone()[0]
        self.assertNotIn(b"private-app-password", encrypted)
        self.assertNotIn(b"family@example.test", encrypted)
        denied_writeback = {**secret_fields, "mutationId": str(uuid.uuid4()), "syncMode": "bidirectional"}
        self.assertEqual(self.request(owner, "/api/calendar/subscriptions", denied_writeback)[0], 403)

    def test_bidirectional_caldav_creation_requires_a_separate_default_off_flag(self):
        self.start_subscription_server(caldav_enabled=True, caldav_bidirectional_enabled=True)
        owner = self.client()
        owner_auth = self.setup_owner(owner)
        calendar_id = self.request(owner, "/api/calendars")[1]["calendars"][0]["id"]
        visible = self.request(owner, "/api/calendar/subscriptions")[1]
        self.assertTrue(visible["caldavBidirectionalEnabled"])
        status, subscription = self.request(owner, "/api/calendar/subscriptions", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "name": "Writable local test", "sourceType": "caldav", "syncMode": "bidirectional",
            "url": "https://calendar.example/dav/family/", "username": "family@example.test",
            "appPassword": "private-app-password", "calendarId": calendar_id,
        })
        self.assertEqual(status, 201)
        self.assertEqual(subscription["syncMode"], "bidirectional")
        self.assertNotIn("private-app-password", repr(subscription))
        conflict_path = f"/api/calendar/subscriptions/{subscription['id']}/conflicts"
        event_day = "2035-04-06"
        status, event = self.request(owner, "/api/calendar", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Private CalDAV conflict", "start": event_day,
            "end": "2035-04-07", "allDay": True, "calendarId": calendar_id,
        })
        self.assertEqual(status, 201)
        with sqlite3.connect(self.database_path) as connection:
            job_id = connection.execute(
                "SELECT id FROM calendar_outbound_jobs WHERE subscription_id=? AND event_id=?",
                (subscription["id"], event["id"]),
            ).fetchone()[0]
            connection.execute("""UPDATE calendar_outbound_jobs SET status='conflict',
                safe_error_code='precondition_failed',last_remote_etag='synthetic-remote-etag'
                WHERE id=?""", (job_id,))
        status, conflict_list = self.request(owner, conflict_path)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in conflict_list["conflicts"]], [job_id])
        self.assertEqual(conflict_list["conflicts"][0]["localTitle"], "Private CalDAV conflict")
        child = self.client()
        child_status, _child_profile = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "bidichild",
            "role": "child", "password": "A disposable passphrase",
        })
        self.assertEqual(child_status, 201)
        child_auth = self.request(child, "/api/login", {
            "username": "bidichild", "password": "A disposable passphrase",
        })[1]
        self.assertEqual(self.request(child, conflict_path)[0], 403)
        self.assertEqual(self.request(child, conflict_path + f"/{job_id}/resolve", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "choice": "keep_local",
            "expectedVersion": event["version"],
        })[0], 403)
        foreign = self.client()
        foreign_auth = self.setup_foreign_owner(foreign)
        self.assertEqual(self.request(foreign, conflict_path)[0], 404)
        self.assertEqual(self.request(foreign, conflict_path + f"/{job_id}/resolve", {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()), "choice": "keep_local",
            "expectedVersion": event["version"],
        })[0], 404)
        foreign_calendar_id = self.request(foreign, "/api/calendars")[1]["calendars"][0]["id"]
        status, foreign_subscription = self.request(foreign, "/api/calendar/subscriptions", {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "name": "Foreign writable calendar", "sourceType": "caldav", "syncMode": "bidirectional",
            "url": "https://calendar.example/dav/foreign/", "username": "foreign@example.test",
            "appPassword": "foreign-private-app-password", "calendarId": foreign_calendar_id,
        })
        self.assertEqual(status, 201)
        foreign_path = f"/api/calendar/subscriptions/{foreign_subscription['id']}/conflicts"
        self.assertEqual(self.request(foreign, foreign_path)[1], {"conflicts": []})
        self.assertEqual(self.request(foreign, foreign_path + f"/{job_id}/resolve", {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()), "choice": "keep_local",
            "expectedVersion": event["version"],
        })[0], 404)
        with sqlite3.connect(self.database_path) as connection:
            owner_job = connection.execute(
                "SELECT household_id,status FROM calendar_outbound_jobs WHERE id=?", (job_id,)
            ).fetchone()
        self.assertEqual(owner_job, (owner_auth["user"]["householdId"], "conflict"))

    def test_authenticated_workflow(self):
        owner, child = self.client(), self.client()
        password = "A disposable passphrase"
        self.assertEqual(self.request(owner, "/api/members")[0], 401)
        self.assertEqual(self.request(owner, "/requirements.lock")[0], 404)
        self.assertEqual(self.request(owner, "/api/setup", ["invalid"]), (400, {"error": "Expected a JSON object."}))
        status, setup = self.request(owner, "/api/setup", {
            "household": "Runtime Test", "displayName": "Parent", "username": "parent", "password": password,
        })
        self.assertEqual(status, 200)
        csrf = setup["csrf"]
        status, member = self.request(owner, "/api/members", {
            "csrf": csrf, "displayName": "Child", "username": "child", "role": "child", "password": password,
        })
        self.assertEqual(status, 201)
        status, task = self.request(owner, "/api/items", {
            "csrf": csrf, "kind": "task", "title": "Water plants", "assignedTo": member["id"], "points": 3,
        })
        self.assertEqual(status, 201)
        status, login = self.request(child, "/api/login", {"username": "child", "password": password})
        self.assertEqual(status, 200)
        self.assertEqual(login["user"]["role"], "child")
        path = f"/api/items/{task['id']}/complete"
        change = {"csrf": login["csrf"], "expectedVersion": 1, "mutationId": str(uuid.uuid4())}
        self.assertEqual(self.request(child, path, change, headers={"Origin": "https://example.com"})[0], 403)
        self.assertEqual(self.request(child, path, {**change, "csrf": "invalid"})[0], 403)
        with owner.open(self.base + "/api/events", timeout=5) as events:
            self.assertEqual(events.headers["Content-Type"], "text/event-stream; charset=utf-8")
            self.assertEqual(events.readline(), b"retry: 3000\n")
            self.assertEqual(events.readline(), b"\n")
            self.assertEqual(self.request(child, path, change)[0], 200)
            self.assertTrue(events.readline().startswith(b"id: "))
            self.assertEqual(events.readline(), b"event: household-change\n")
            self.assertEqual(json.loads(events.readline()[6:])["id"], task["id"])
        stale_stream = urllib.request.Request(self.base + "/api/events", headers={"Last-Event-ID": "0"})
        with owner.open(stale_stream, timeout=5) as events:
            self.assertEqual(events.readline(), b"retry: 3000\n")
            self.assertEqual(events.readline(), b"\n")
            self.assertTrue(events.readline().startswith(b"id: "))
            self.assertEqual(events.readline(), b"event: household-change\n")
            replay = json.loads(events.readline()[6:])
            self.assertEqual(replay["kind"], "sync")
            self.assertEqual(events.readline(), b"\n")
        self.assertEqual(self.request(child, path, change)[1]["version"], 2)
        self.assertEqual(self.request(child, path, {**change, "mutationId": str(uuid.uuid4())})[0], 409)
        _, summary = self.request(owner, "/api/summary")
        self.assertEqual(next(m for m in summary["members"] if m["id"] == member["id"])["points"], 3)
        self.assertEqual(self.request(child, "/api/logout", {"csrf": login["csrf"]})[0], 204)
        self.assertEqual(self.request(child, "/api/items?kind=task")[0], 401)

    def test_household_sse_fanout_and_revision_replay_are_isolated(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        owner_stream = owner.open(self.base + "/api/events", timeout=5)
        self.addCleanup(owner_stream.close)
        foreign_stream = foreign.open(self.base + "/api/events", timeout=2.5)
        self.addCleanup(foreign_stream.close)
        for stream in (owner_stream, foreign_stream):
            self.assertEqual(stream.readline(), b"retry: 3000\n")
            self.assertEqual(stream.readline(), b"\n")

        status, event = self.request(owner, "/api/calendar", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Owner-only stream event", "start": "2035-04-06T15:00",
            "end": "2035-04-06T16:00",
        })
        self.assertEqual(status, 201)
        self.assertTrue(owner_stream.readline().startswith(b"id: "))
        self.assertEqual(owner_stream.readline(), b"event: household-change\n")
        owner_notice = json.loads(owner_stream.readline()[6:])
        self.assertEqual((owner_notice["kind"], owner_notice["id"], owner_notice["action"]),
                         ("event", event["id"], "calendar.create"))
        self.assertEqual(owner_stream.readline(), b"\n")

        self.assertNotEqual(foreign_auth["user"]["householdId"], owner_auth["user"]["householdId"])
        # The foreign stream started before the owner write; it must not receive the
        # owner fanout or observe the owner's durable revision as a reconnect event.
        with self.assertRaises(socket.timeout):
            foreign_stream.readline()

    def test_open_sse_stream_closes_when_its_session_is_revoked(self):
        owner, adult = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A separate synthetic password"
        status, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Adult", "username": "adult",
            "role": "adult", "password": password,
        })
        self.assertEqual(status, 201)
        adult_auth = self.request(adult, "/api/login", {"username": "adult", "password": password})[1]
        stream = owner.open(self.base + "/api/events", timeout=4)
        self.addCleanup(stream.close)
        self.assertEqual(stream.readline(), b"retry: 3000\n")
        self.assertEqual(stream.readline(), b"\n")

        self.assertEqual(self.request(owner, "/api/logout", {"csrf": owner_auth["csrf"]})[0], 204)
        status, _ = self.request(adult, "/api/calendar", {
            "csrf": adult_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "After parent sign-out", "start": "2035-04-06T15:00",
            "end": "2035-04-06T16:00",
        })
        self.assertEqual(status, 201)
        self.assertEqual(stream.readline(), b"", "revoked SSE sessions must close without another update")

    def test_open_sse_stream_closes_when_its_member_is_disabled(self):
        owner, adult = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A separate synthetic password"
        status, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Adult", "username": "adult",
            "role": "adult", "password": password,
        })
        self.assertEqual(status, 201)
        adult_auth = self.request(adult, "/api/login", {"username": "adult", "password": password})[1]
        self.assertEqual(adult_auth["user"]["id"], member["id"])
        stream = adult.open(self.base + "/api/events", timeout=5)
        self.addCleanup(stream.close)
        self.assertEqual(stream.readline(), b"retry: 3000\n")
        self.assertEqual(stream.readline(), b"\n")

        status, _ = self.request(owner, "/api/members/status", {
            "csrf": owner_auth["csrf"], "targetId": member["id"], "disabled": True,
        })
        self.assertEqual(status, 200)
        self.assertIsNone(self.request(adult, "/api/me")[1]["user"])
        self.assertEqual(stream.readline(), b"", "disabled member streams must close without household data")

    def test_shopping_workflow(self):
        owner, child = self.client(), self.client()
        password = "A disposable passphrase"
        login = self.setup_owner(owner)
        self.assertEqual(self.request(owner, "/api/members", {
            "csrf": login["csrf"], "displayName": "Child", "username": "child", "role": "child", "password": password,
        })[0], 201)
        _, child_login = self.request(child, "/api/login", {"username": "child", "password": password})

        def change(client, path, data, auth=login, *, method="POST", mutation_id=None):
            return self.request(client, path, {
                **data, "csrf": auth["csrf"], "mutationId": mutation_id or str(uuid.uuid4()),
            }, method=method)

        status, initial = self.request(owner, "/api/shopping?list=default")
        self.assertEqual(status, 200)
        self.assertEqual(initial["list"]["id"], "default")
        status, grocery_list = change(owner, "/api/shopping/lists", {"name": "Market"})
        self.assertEqual(status, 201)
        self.assertEqual(change(child, "/api/shopping/lists", {"name": "Forbidden"}, child_login)[0], 403)
        url = f"/api/shopping?list={grocery_list['id']}"
        path = f"/api/shopping/lists/{grocery_list['id']}/items"
        request_id = str(uuid.uuid4())
        data = {"title": "Oats", "quantity": "2 bags", "category": "Dry goods"}
        status, item = change(child, path, data, child_login, mutation_id=request_id)
        self.assertEqual(status, 201)
        self.assertEqual(change(child, path, data, child_login, mutation_id=request_id)[1]["id"], item["id"])
        self.assertEqual(len(self.request(owner, url)[1]["items"]), 1)
        self.assertFalse(self.request(owner, "/api/shopping?list=default")[1]["items"])
        edits = {**data, "quantity": "3 bags", "expectedVersion": 1}
        item_path = f"/api/shopping/items/{item['id']}"
        status, updated = change(child, item_path, edits, child_login, method="PUT")
        self.assertEqual((status, updated["quantity"], updated["version"]), (200, "3 bags", 2))
        self.assertEqual(change(owner, item_path, edits, method="PUT")[0], 409)
        legacy_path = f"/api/items/{item['id']}/complete"
        self.assertEqual(change(child, legacy_path, {"expectedVersion": 2}, child_login)[0], 200)
        self.assertEqual(self.request(owner, url)[1]["items"][0]["completed"], 1)
        self.assertEqual(change(owner, item_path, {"expectedVersion": 3}, method="DELETE")[0], 204)
        self.assertEqual(change(child, legacy_path, {"expectedVersion": 3}, child_login)[0], 404)
        self.assertEqual(self.request(owner, url)[1]["items"], [])

    def test_reminders_deliver_to_selected_member_and_enforce_role_scope(self):
        from datetime import datetime, timedelta, timezone

        owner, child, display = self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        _, child_member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child",
            "role": "child", "password": password,
        })
        _, display_member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Display", "username": "display",
            "role": "display", "password": password,
        })
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        _, display_auth = self.request(display, "/api/login", {"username": "display", "password": password})

        with owner.open(self.base + "/api/events", timeout=5) as events:
            self.assertEqual(events.readline(), b"retry: 3000\n")
            self.assertEqual(events.readline(), b"\n")
            due = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            status, reminder = self.request(owner, "/api/reminders", {
                "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
                "title": "Pickup reminder", "body": "Meet by the library", "category": "calendar",
                "dueAt": due, "memberIds": [child_member["id"]], "recurrence": "once", "interval": 1,
            })
            self.assertEqual(status, 201)
            self.assertEqual(reminder["createdBy"], owner_auth["user"]["id"])
            self.assertTrue(events.readline().startswith(b"id: "))
            self.assertEqual(events.readline(), b"event: household-change\n")
            self.assertEqual(json.loads(events.readline()[6:])["action"], "reminder.created")
            self.assertEqual(events.readline(), b"\n")

            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                child_inbox = self.request(child, "/api/notifications")[1]
                if child_inbox["notifications"]:
                    break
                time.sleep(.05)
            self.assertEqual(len(child_inbox["notifications"]), 1)
            self.assertEqual(child_inbox["notifications"][0]["title"], "Pickup reminder")
            self.assertEqual(child_inbox["unreadCount"], 1)
            self.assertEqual(self.request(owner, "/api/notifications")[1]["notifications"], [])
            self.assertEqual(self.request(display, "/api/notifications")[0], 403)

            notification_id = child_inbox["notifications"][0]["id"]
            self.assertEqual(self.request(owner, f"/api/notifications/{notification_id}/read",
                                          {"csrf": owner_auth["csrf"]})[0], 404)
            self.assertEqual(self.request(child, f"/api/notifications/{notification_id}/read",
                                          {"csrf": child_auth["csrf"]})[0], 200)
            self.assertEqual(self.request(child, "/api/notifications")[1]["unreadCount"], 0)

            self.assertTrue(events.readline().startswith(b"id: "))
            self.assertEqual(events.readline(), b"event: household-change\n")
            delivered = json.loads(events.readline()[6:])
            self.assertEqual((delivered["kind"], delivered["action"]), ("notification", "delivered"))
            self.assertEqual(events.readline(), b"\n")

        forbidden = {"csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
                     "title": "Private budget", "category": "calendar", "dueAt": due,
                     "memberIds": [owner_auth["user"]["id"]]}
        self.assertEqual(self.request(child, "/api/reminders", forbidden)[0], 403)
        self.assertEqual(self.request(display, "/api/reminders", {
            "csrf": display_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "No",
            "category": "calendar", "dueAt": due,
        })[0], 403)
        self.assertEqual(self.request(child, "/api/reminders", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Wrong category",
            "category": "inventory.low_stock", "dueAt": due,
        })[0], 403)
        self.assertNotEqual(child_member["id"], display_member["id"])

    def test_manual_reminder_edit_http_is_versioned_and_enforces_household_roles(self):
        from datetime import datetime, timedelta, timezone
        from app import database, notifications

        owner, adult, child = self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        _, adult_member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Adult", "username": "adult",
            "role": "adult", "password": password,
        })
        _, child_member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child",
            "role": "child", "password": password,
        })
        _, adult_auth = self.request(adult, "/api/login", {"username": "adult", "password": password})
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        due = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()

        status, reminder = self.request(owner, "/api/reminders", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "School pickup", "body": "Use the south gate", "category": "calendar",
            "dueAt": due, "memberIds": [adult_member["id"]], "recurrence": "once", "interval": 1,
        })
        self.assertEqual(status, 201)
        path = f"/api/reminders/{reminder['id']}"
        changes = {"csrf": adult_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": reminder["version"], "title": "Pickup from the library",
            "body": "Wait by the west entrance", "category": "calendar", "dueAt": due,
            "memberIds": [adult_member["id"], child_member["id"]], "recurrence": "weekly", "interval": 2}
        status, updated = self.request(adult, path, changes, method="PUT")
        self.assertEqual(status, 200)
        self.assertEqual((updated["title"], updated["version"], updated["recurrence"], updated["interval"]),
                         ("Pickup from the library", reminder["version"] + 1, "weekly", 2))
        self.assertEqual(updated["memberIds"], sorted([adult_member["id"], child_member["id"]]))

        self.assertEqual(self.request(child, path, {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": updated["version"],
            "title": "Child changed adult reminder", "category": "routine", "dueAt": due,
            "memberIds": [child_member["id"]],
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(adult, path, {
            **changes, "mutationId": str(uuid.uuid4()), "expectedVersion": reminder["version"],
        }, method="PUT")[0], 409)
        self.assertEqual(self.request(adult, path, {
            "csrf": adult_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": updated["version"], "title": "Audience must be explicit",
            "category": "calendar", "dueAt": due, "recurrence": "once", "interval": 1,
        }, method="PUT")[0], 422)
        self.assertEqual(self.request(adult, path, {
            **changes, "csrf": "invalid-csrf", "mutationId": str(uuid.uuid4()),
        }, method="PUT")[0], 403)

        _, personal = self.request(child, "/api/reminders", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Pack my lunch", "category": "habit", "dueAt": due,
            "memberIds": [child_member["id"]],
        })
        self.assertTrue(personal["id"])
        own_update = self.request(child, f"/api/reminders/{personal['id']}", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": personal["version"],
            "title": "Pack my lunch and water", "category": "habit", "dueAt": due,
            "memberIds": [child_member["id"]],
        }, method="PUT")
        self.assertEqual((own_update[0], own_update[1]["title"]), (200, "Pack my lunch and water"))
        self.assertEqual(self.request(child, f"/api/reminders/{personal['id']}", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": own_update[1]["version"], "title": "Retargeted", "category": "habit",
            "dueAt": due, "memberIds": [adult_member["id"]],
        }, method="PUT")[0], 403)
        self.assertEqual(self.request(owner, f"/api/reminders/{personal['id']}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": own_update[1]["version"], "title": "Parent cannot widen audience",
            "category": "calendar", "dueAt": due, "memberIds": [owner_auth["user"]["id"]],
        }, method="PUT")[0], 403)
        parent_safe_edit = self.request(owner, f"/api/reminders/{personal['id']}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": own_update[1]["version"], "title": "Parent edited the child's reminder",
            "category": "routine", "dueAt": due, "memberIds": [child_member["id"]],
        }, method="PUT")
        self.assertEqual((parent_safe_edit[0], parent_safe_edit[1]["memberIds"]), (200, [child_member["id"]]))
        child_notifications = self.request(child, "/api/notifications")[1]
        self.assertEqual([item["id"] for item in child_notifications["reminders"]], [personal["id"]])

        with database.engine(self.database_path).begin() as connection:
            notifications.sync_source_reminder(connection,
                {"household_id": owner_auth["user"]["householdId"], "id": owner_auth["user"]["id"]},
                key="test.generated:calendar", category="calendar", signature="event-v1",
                title="Calendar event", body="", due_at=due, recipient_ids=[adult_member["id"]])
        with database.engine(self.database_path).connect() as connection:
            generated = connection.exec_driver_sql("""SELECT id,version FROM scheduled_reminders
                WHERE source_key='test.generated:calendar'""").mappings().one()
        self.assertEqual(self.request(adult, f"/api/reminders/{generated['id']}", {
            **changes, "mutationId": str(uuid.uuid4()), "expectedVersion": generated["version"],
        }, method="PUT")[0], 409)

    def test_notification_preferences_are_member_scoped_and_display_cannot_change_them(self):
        clients = {role: self.client() for role in ("owner", "adult", "child", "display")}
        owner_auth = self.setup_owner(clients["owner"])
        foreign = self.client()
        foreign_auth = self.setup_foreign_owner(foreign)
        auth = {"owner": owner_auth}
        for role in ("adult", "child", "display"):
            self.assertEqual(self.request(clients["owner"], "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": role.title(), "username": role,
                "role": role, "password": "A disposable passphrase",
            })[0], 201)
            status, auth[role] = self.request(clients[role], "/api/login", {
                "username": role, "password": "A disposable passphrase",
            })
            self.assertEqual(status, 200)

        adult_settings = {"csrf": auth["adult"]["csrf"], "enabled": False,
                          "quietStart": "21:00", "quietEnd": "07:00", "timezone": "America/Chicago"}
        child_settings = {"csrf": auth["child"]["csrf"], "enabled": True,
                          "quietStart": "20:30", "quietEnd": "06:30", "timezone": "America/Chicago"}
        self.assertEqual(self.request(clients["adult"], "/api/notifications/preferences", adult_settings,
                                      method="PUT")[0], 200)
        self.assertEqual(self.request(clients["child"], "/api/notifications/preferences", child_settings,
                                      method="PUT")[0], 200)
        self.assertEqual(self.request(clients["adult"], "/api/notifications")[1]["preferences"]["enabled"], False)
        self.assertEqual(self.request(clients["child"], "/api/notifications")[1]["preferences"]["quietStart"], "20:30")
        self.assertEqual(self.request(clients["owner"], "/api/notifications")[1]["preferences"]["enabled"], True)
        foreign_preferences_status, foreign_preferences = self.request(foreign, "/api/notifications/preferences", {
            "csrf": foreign_auth["csrf"], "enabled": False, "quietStart": "22:30",
            "quietEnd": "06:30", "timezone": "America/Chicago",
        }, method="PUT")
        self.assertEqual(foreign_preferences_status, 200)
        self.assertEqual(foreign_preferences["enabled"], False)
        self.assertEqual(self.request(foreign, "/api/notifications")[1]["preferences"]["quietStart"], "22:30")
        self.assertEqual(self.request(clients["owner"], "/api/notifications")[1]["preferences"]["enabled"], True)
        self.assertEqual(self.request(clients["display"], "/api/notifications/preferences", {
            "csrf": auth["display"]["csrf"], "enabled": False,
        }, method="PUT")[0], 403)
        self.assertEqual(self.request(clients["child"], "/api/notifications/preferences", {
            **child_settings, "memberId": auth["owner"]["user"]["id"],
        }, method="PUT")[0], 422)

    def test_notification_read_and_reminder_cancel_are_scoped_to_the_member(self):
        from datetime import datetime, timedelta, timezone
        from app import database, notifications

        owner, child, sibling, foreign = self.client(), self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        password = "A disposable passphrase"
        member_ids = {}
        auth = {"owner": owner_auth}
        clients = {"owner": owner, "child": child, "sibling": sibling}
        for role in ("child", "sibling"):
            status, member = self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": role.title(), "username": role,
                "role": "child", "password": password,
            })
            self.assertEqual(status, 201)
            member_ids[role] = member["id"]
            status, auth[role] = self.request(clients[role], "/api/login", {
                "username": role, "password": password,
            })
            self.assertEqual(status, 200)

        due = datetime.now(timezone.utc) - timedelta(seconds=1)
        status, shared = self.request(owner, "/api/reminders", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Family reminder", "category": "routine", "dueAt": due.isoformat(),
            "memberIds": [member_ids["child"], member_ids["sibling"]],
        })
        self.assertEqual(status, 201)
        notifications.process_due(database.engine(self.database_path), now=due)
        child_inbox = self.request(child, "/api/notifications")[1]
        sibling_inbox = self.request(sibling, "/api/notifications")[1]
        self.assertEqual(len(child_inbox["notifications"]), 1)
        self.assertEqual(len(sibling_inbox["notifications"]), 1)
        child_notification = child_inbox["notifications"][0]["id"]
        sibling_notification = sibling_inbox["notifications"][0]["id"]
        self.assertNotEqual(child_notification, sibling_notification)
        self.assertEqual(self.request(sibling, f"/api/notifications/{child_notification}/read", {
            "csrf": auth["sibling"]["csrf"],
        })[0], 404)
        self.assertEqual(self.request(owner, f"/api/notifications/{child_notification}/read", {
            "csrf": owner_auth["csrf"],
        })[0], 404)
        self.assertEqual(self.request(foreign, f"/api/notifications/{child_notification}/read", {
            "csrf": foreign_auth["csrf"],
        })[0], 404)
        self.assertEqual(self.request(child, f"/api/notifications/{child_notification}/read", {
            "csrf": auth["child"]["csrf"],
        })[0], 200)
        self.assertEqual(self.request(sibling, "/api/notifications")[1]["unreadCount"], 1)

        shared_path = f"/api/reminders/{shared['id']}"
        self.assertEqual(self.request(child, shared_path, {
            "csrf": auth["child"]["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": shared["version"],
        }, method="DELETE")[0], 404)
        personal_status, personal = self.request(child, "/api/reminders", {
            "csrf": auth["child"]["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Pack school bag", "category": "routine", "dueAt": (due + timedelta(days=1)).isoformat(),
            "memberIds": [member_ids["child"]],
        })
        self.assertEqual(personal_status, 201)
        cancel = {"csrf": auth["child"]["csrf"], "mutationId": str(uuid.uuid4()),
                  "expectedVersion": personal["version"]}
        self.assertEqual(self.request(sibling, f"/api/reminders/{personal['id']}", {
            "csrf": auth["sibling"]["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": personal["version"],
        }, method="DELETE")[0], 404)
        self.assertEqual(self.request(foreign, f"/api/reminders/{personal['id']}", {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": personal["version"],
        }, method="DELETE")[0], 404)
        self.assertEqual(self.request(child, f"/api/reminders/{personal['id']}", cancel, method="DELETE"),
                         (200, {"cancelled": True, "id": personal["id"]}))
        self.assertEqual(self.request(child, f"/api/reminders/{personal['id']}", cancel, method="DELETE"),
                         (200, {"cancelled": True, "id": personal["id"]}))

    def test_cross_household_reminder_review_and_habit_writes_are_hidden(self):
        from datetime import datetime, timedelta, timezone
        from zoneinfo import ZoneInfo

        owner, child, foreign = self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        password = "A disposable child passphrase"
        status, child_member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Assigned Child", "username": "assigned-child",
            "role": "child", "password": password,
        })
        self.assertEqual(status, 201)
        child_auth = self.request(child, "/api/login", {"username": "assigned-child", "password": password})[1]
        today = datetime.now(ZoneInfo(owner_auth["user"]["timezone"])).date().isoformat()
        due_at = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
        mutation_ids = []

        reminder_status, reminder = self.request(owner, "/api/reminders", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Owner household pickup", "body": "Use the front entrance", "category": "calendar",
            "dueAt": due_at, "memberIds": [owner_auth["user"]["id"]],
            "recurrence": "once", "interval": 1,
        })
        self.assertEqual(reminder_status, 201)
        reminder_mutation = str(uuid.uuid4())
        mutation_ids.append(reminder_mutation)
        reminder_update = self.request(foreign, f"/api/reminders/{reminder['id']}", {
            "csrf": foreign_auth["csrf"], "mutationId": reminder_mutation,
            "expectedVersion": reminder["version"], "title": "Foreign reminder overwrite",
            "body": "Changed by another home", "category": "routine", "dueAt": due_at,
            "memberIds": [foreign_auth["user"]["id"]], "recurrence": "once", "interval": 1,
        }, method="PUT")
        self.assertEqual(reminder_update[0], 404)
        with sqlite3.connect(self.database_path) as connection:
            stored_reminder = connection.execute(
                "SELECT title,version FROM scheduled_reminders WHERE id=? AND household_id=?",
                (reminder["id"], owner_auth["user"]["householdId"]),
            ).fetchone()
        self.assertEqual(stored_reminder, ("Owner household pickup", reminder["version"]))
        foreign_reminder_status, foreign_reminder = self.request(foreign, "/api/reminders", {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Foreign household pickup", "category": "routine", "dueAt": due_at,
            "memberIds": [foreign_auth["user"]["id"]], "recurrence": "once", "interval": 1,
        })
        self.assertEqual(foreign_reminder_status, 201)
        self.assertIn(foreign_reminder["id"], {
            entry["id"] for entry in self.request(foreign, "/api/notifications")[1]["reminders"]
        })
        self.assertNotIn(foreign_reminder["id"], {
            entry["id"] for entry in self.request(owner, "/api/notifications")[1]["reminders"]
        })

        chore_status, chore = self.request(owner, "/api/chores", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Owner household chore", "start": today, "repeat": "once", "routine": "anytime",
            "assignees": [child_member["id"]], "points": 5, "approvalRequired": True,
        })
        self.assertEqual(chore_status, 201)
        completion_status, completion = self.request(child, f"/api/chores/{chore['id']}/complete", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "date": today, "assignedTo": child_member["id"], "expectedVersion": chore["version"],
        })
        self.assertEqual((completion_status, completion["status"]), (200, "pending"))
        chore_review_mutation = str(uuid.uuid4())
        mutation_ids.append(chore_review_mutation)
        chore_review = self.request(foreign, f"/api/chores/occurrences/{completion['id']}/review", {
            "csrf": foreign_auth["csrf"], "mutationId": chore_review_mutation,
            "expectedVersion": completion["version"], "approved": True,
        })
        self.assertEqual(chore_review[0], 404)
        owner_pending = self.request(owner, f"/api/chores/history?date_from={today}&date_to={today}&status=pending")[1]
        self.assertEqual([(entry["id"], entry["status"]) for entry in owner_pending["entries"]],
                         [(completion["id"], "pending")])
        owner_review = self.request(owner, f"/api/chores/occurrences/{completion['id']}/review", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": completion["version"], "approved": True,
        })
        self.assertEqual((owner_review[0], owner_review[1]["status"]), (200, "approved"))

        reward_status, reward = self.request(owner, "/api/rewards", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Owner household reward", "points": 5,
        })
        self.assertEqual(reward_status, 201)
        reward_request_mutation = str(uuid.uuid4())
        mutation_ids.append(reward_request_mutation)
        foreign_reward_request = self.request(foreign, f"/api/rewards/{reward['id']}/request", {
            "csrf": foreign_auth["csrf"], "mutationId": reward_request_mutation,
            "expectedVersion": reward["version"],
        })
        self.assertEqual(foreign_reward_request[0], 404)
        child_reward_request = self.request(child, f"/api/rewards/{reward['id']}/request", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": reward["version"],
        })
        self.assertEqual((child_reward_request[0], child_reward_request[1]["status"]), (201, "pending"))
        reward_review_mutation = str(uuid.uuid4())
        mutation_ids.append(reward_review_mutation)
        foreign_reward_review = self.request(foreign,
            f"/api/rewards/redemptions/{child_reward_request[1]['id']}/review", {
                "csrf": foreign_auth["csrf"], "mutationId": reward_review_mutation,
                "expectedVersion": child_reward_request[1]["version"], "approved": True,
            })
        self.assertEqual(foreign_reward_review[0], 404)
        owner_rewards = self.request(owner, "/api/rewards")[1]
        self.assertEqual([(entry["id"], entry["status"]) for entry in owner_rewards["requests"]],
                         [(child_reward_request[1]["id"], "pending")])

        habit_status, habit = self.request(child, "/api/habits", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Owner child habit",
        })
        self.assertEqual(habit_status, 201)
        habit_mutation = str(uuid.uuid4())
        mutation_ids.append(habit_mutation)
        foreign_habit_check = self.request(foreign, f"/api/habits/{habit['id']}/check", {
            "csrf": foreign_auth["csrf"], "mutationId": habit_mutation,
            "expectedVersion": habit["version"], "date": today,
        })
        self.assertEqual(foreign_habit_check[0], 404)
        child_habits = self.request(child, "/api/habits")[1]["habits"]
        self.assertEqual([(entry["id"], entry["checked"], entry["days"]) for entry in child_habits],
                         [(habit["id"], False, [])])
        child_check = self.request(child, f"/api/habits/{habit['id']}/check", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": habit["version"], "date": today,
        })
        self.assertEqual((child_check[0], child_check[1]["streak"]), (200, 1))

        with sqlite3.connect(self.database_path) as connection:
            placeholders = ",".join("?" for _ in mutation_ids)
            foreign_receipts = connection.execute(
                f"SELECT mutation_id FROM mutation_receipts WHERE household_id=? AND mutation_id IN ({placeholders})",
                (foreign_auth["user"]["householdId"], *mutation_ids),
            ).fetchall()
            foreign_redemptions = connection.execute(
                "SELECT COUNT(*) FROM reward_redemptions WHERE household_id=? AND reward_id=?",
                (foreign_auth["user"]["householdId"], reward["id"]),
            ).fetchone()[0]
        self.assertEqual(foreign_receipts, [])
        self.assertEqual(foreign_redemptions, 0)


    def setup_owner(self, client):
        status, result = self.request(client, "/api/setup", {
            "household": "Runtime Test", "displayName": "Parent", "username": "parent",
            "password": "A disposable passphrase",
        })
        self.assertEqual(status, 200)
        return result

    def setup_foreign_owner(self, client):
        household_id, user_id = f"foreign-{uuid.uuid4()}", f"foreign-owner-{uuid.uuid4()}"
        username = f"foreign-{uuid.uuid4().hex}"
        password = "A separate synthetic password"
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("INSERT INTO households(id,name,timezone) VALUES(?, 'Separate', 'UTC')", (household_id,))
            connection.execute("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES(?,?,?,?, 'Foreign owner','owner')""",
                               (user_id, household_id, username, hash_password(password)))
        status, login = self.request(client, "/api/login", {"username": username, "password": password})
        self.assertEqual(status, 200)
        return login

    def test_mutation_receipts_are_isolated_when_households_reuse_an_operation_id(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        mutation_id = str(uuid.uuid4())

        def create(client, auth, title):
            return self.request(client, "/api/items", {
                "kind": "task", "title": title, "csrf": auth["csrf"],
                "mutationId": mutation_id,
            })

        owner_status, owner_item = create(owner, owner_auth, "Owner scoped task")
        foreign_status, foreign_item = create(foreign, foreign_auth, "Foreign scoped task")
        self.assertEqual((owner_status, foreign_status), (201, 201))
        self.assertNotEqual(owner_item["id"], foreign_item["id"])
        self.assertEqual(create(owner, owner_auth, "Owner scoped task")[1]["id"], owner_item["id"])
        self.assertEqual(create(foreign, foreign_auth, "Foreign scoped task")[1]["id"], foreign_item["id"])

        owner_rows = self.request(owner, "/api/items?kind=task")[1]["items"]
        foreign_rows = self.request(foreign, "/api/items?kind=task")[1]["items"]
        self.assertIn(owner_item["id"], {item["id"] for item in owner_rows})
        self.assertNotIn(foreign_item["id"], {item["id"] for item in owner_rows})
        self.assertIn(foreign_item["id"], {item["id"] for item in foreign_rows})
        self.assertNotIn(owner_item["id"], {item["id"] for item in foreign_rows})

        with sqlite3.connect(self.database_path) as connection:
            receipts = connection.execute(
                "SELECT household_id,actor_id,entity_id FROM mutation_receipts WHERE mutation_id=?",
                (mutation_id,),
            ).fetchall()
        self.assertEqual(set(map(tuple, receipts)), {
            (owner_auth["user"]["householdId"], owner_auth["user"]["id"], owner_item["id"]),
            (foreign_auth["user"]["householdId"], foreign_auth["user"]["id"], foreign_item["id"]),
        })

    def test_six_enqueue_rejects_forged_household_fields_over_http(self):
        owner, other = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        other_auth = self.setup_foreign_owner(other)
        with sqlite3.connect(self.database_path) as connection:
            foreign_household = connection.execute(
                "SELECT household_id FROM users WHERE id=?", (other_auth["user"]["id"],)
            ).fetchone()[0]

        for field_name in ("householdId", "household_id"):
            with self.subTest(field=field_name):
                status, _ = self.request(owner, "/api/six", {
                    "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
                    "kind": "question", "text": "How many grocery items?",
                    field_name: foreign_household,
                })
                self.assertEqual(status, 422)

        for client in (owner, other):
            status, inbox = self.request(client, "/api/six")
            self.assertEqual((status, inbox["jobs"]), (200, []))
        with sqlite3.connect(self.database_path) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM assistant_jobs").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM mutation_receipts").fetchone()[0], 0)

    def test_six_proposal_edit_is_adult_only_and_confirmation_uses_edited_version(self):
        owner, child, other = self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        other_household, other_owner = str(uuid.uuid4()), str(uuid.uuid4())
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("INSERT INTO households(id,name,timezone) VALUES(?,?,?)",
                               (other_household, "Separate Test Home", "America/Chicago"))
            connection.execute("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                               VALUES(?,?,?,?,?,'owner')""",
                               (other_owner, other_household, "other-parent", hash_password("A disposable passphrase"), "Other Parent"))
        status, other_auth = self.request(other, "/api/login", {
            "username": "other-parent", "password": "A disposable passphrase",
        })
        self.assertEqual(status, 200)
        _, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child", "role": "child",
            "password": "A disposable passphrase",
        })
        _, child_auth = self.request(child, "/api/login", {
            "username": "child", "password": "A disposable passphrase",
        })
        job_id = str(uuid.uuid4())
        actor = owner_auth["user"]
        with sqlite3.connect(self.database_path) as connection:
            household_id = connection.execute("SELECT household_id FROM users WHERE id=?", (actor["id"],)).fetchone()[0]
            connection.execute("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,result,expires_at)
                VALUES(?,?,?,'calendar','proposal',?,datetime('now','+1 day'))""",
                (job_id, household_id, actor["id"], json.dumps({"kind": "calendar", "data": {"events": [{
                    "title": "School concert", "start": "2035-04-05T18:00", "end": "2035-04-05T19:00",
                }]}})))

        status, inbox = self.request(owner, "/api/six")
        self.assertEqual((status, inbox["modelEnabled"], [job["id"] for job in inbox["jobs"]]),
                         (200, False, [job_id]))
        foreign_inbox = self.request(other, "/api/six")[1]
        self.assertEqual(foreign_inbox["jobs"], [])
        self.assertNotIn(job_id, json.dumps(foreign_inbox))
        path = f"/api/six/{job_id}/proposal"
        payload = {"expectedVersion": 1, "proposal": {"kind": "calendar", "data": {"events": [{
            "title": "Updated concert", "start": "2035-04-06T18:30", "end": "2035-04-06T19:30",
        }]}}}
        status, _ = self.request(child, path, {**payload, "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4())})
        self.assertEqual(status, 403)
        status, _ = self.request(other, path, {**payload, "csrf": other_auth["csrf"], "mutationId": str(uuid.uuid4())})
        self.assertEqual(status, 404)
        status, edited = self.request(owner, path, {**payload, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4())})
        self.assertEqual((status, edited["state"], edited["version"]), (200, "proposal", 2))
        foreign_decision_id = str(uuid.uuid4())
        status, _ = self.request(other, f"/api/six/{job_id}/decision", {
            "csrf": other_auth["csrf"], "mutationId": foreign_decision_id,
            "expectedVersion": edited["version"], "confirm": True,
        })
        self.assertEqual(status, 404)
        with sqlite3.connect(self.database_path) as connection:
            unchanged = connection.execute(
                "SELECT state,version,result FROM assistant_jobs WHERE id=? AND household_id=?",
                (job_id, household_id),
            ).fetchone()
            foreign_receipt = connection.execute(
                "SELECT COUNT(*) FROM mutation_receipts WHERE household_id=? AND mutation_id=?",
                (other_auth["user"]["householdId"], foreign_decision_id),
            ).fetchone()[0]
        self.assertEqual(unchanged[:2], ("proposal", 2))
        self.assertIn("Updated concert", unchanged[2])
        self.assertEqual(foreign_receipt, 0)
        status, _ = self.request(owner, f"/api/six/{job_id}/decision", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1, "confirm": True,
        })
        self.assertEqual(status, 409)
        status, saved = self.request(owner, f"/api/six/{job_id}/decision", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 2, "confirm": True,
        })
        self.assertEqual((status, saved["state"]), (200, "applied"))
        _, events = self.request(owner, "/api/calendar?from=2035-04-06&to=2035-04-07")
        self.assertEqual([event["title"] for event in events["events"]], ["Updated concert"])

    def test_calendar_occurrence_and_future_edit_scopes(self):
        owner = self.client()
        csrf = self.setup_owner(owner)["csrf"]

        def mutate(path, fields, method="POST"):
            return self.request(owner, path, {**fields, "csrf": csrf, "mutationId": str(uuid.uuid4())}, method=method)

        path = "/api/calendar"
        status, series = mutate(path, {
            "title": "Practice", "start": "2026-12-08T09:00", "end": "2026-12-08T10:00",
            "timezone": "America/Chicago", "rule": "FREQ=WEEKLY;COUNT=4", "exceptions": [],
        })
        self.assertEqual(status, 201)
        series_path = f"{path}/{series['id']}"
        status, override = mutate(series_path, {
            "expectedVersion": series["version"], "scope": "occurrence", "occurrenceDate": "2026-12-15",
            "title": "Practice moved", "start": "2026-12-16T10:00", "end": "2026-12-16T11:00",
            "timezone": "America/Chicago", "allDay": False, "repeat": "", "exceptions": [],
        }, "PUT")
        self.assertEqual(status, 200)
        self.assertEqual((override["sourceSeriesId"], override["sourceOccurrenceDate"]),
                         (series["id"], "2026-12-15"))
        _, occurrences = self.request(owner, path + "?from=2026-12-08&to=2027-01-10")
        self.assertEqual([entry["title"] for entry in occurrences["events"]].count("Practice moved"), 1)

        status, future = mutate(series_path, {
            "expectedVersion": series["version"] + 1, "scope": "future", "occurrenceDate": "2026-12-22",
            "title": "Family practice", "start": "2026-12-22T11:00", "end": "2026-12-22T12:00",
            "timezone": "America/Chicago", "allDay": False, "repeat": "",
            "rule": "FREQ=WEEKLY;COUNT=4", "exceptions": ["2026-12-15"],
        }, "PUT")
        self.assertEqual(status, 200)
        self.assertEqual(future["rule"], "FREQ=WEEKLY;COUNT=2")
        self.assertNotEqual(future["id"], series["id"])
        _, occurrences = self.request(owner, path + "?from=2026-12-08&to=2027-01-10")
        titles = [entry["title"] for entry in occurrences["events"]]
        self.assertEqual(titles.count("Practice"), 1)
        self.assertEqual(titles.count("Practice moved"), 1)
        self.assertEqual(titles.count("Family practice"), 2)

    def test_calendar_collections_are_adult_managed_and_household_scoped(self):
        owner, child = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        self.assertEqual(self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child",
            "role": "child", "password": password,
        })[0], 201)
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        _, calendars = self.request(child, "/api/calendars")
        self.assertEqual([item["name"] for item in calendars["calendars"]], ["Family"])
        self.assertEqual(self.request(child, "/api/calendars", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "name": "Child calendar",
            "color": "#54768C",
        })[0], 403)

        status, school = self.request(owner, "/api/calendars", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "name": "School",
            "color": "#54768C",
        })
        self.assertEqual((status, school["name"]), (201, "School"))
        event_status, event = self.request(owner, "/api/calendar", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Concert",
            "start": "2027-05-01", "end": "2027-05-02", "allDay": True,
            "calendarId": school["id"],
        })
        self.assertEqual((event_status, event["calendarName"]), (201, "School"))
        _, filtered = self.request(owner, f"/api/calendar?from=2027-05-01&to=2027-05-02&calendar={school['id']}")
        self.assertEqual([item["id"] for item in filtered["events"]], [event["id"]])
        self.assertEqual(self.request(child, "/api/calendar?from=2027-05-01&to=2027-05-02&calendar=foreign-id")[0], 404)

    def test_video_upload_and_direct_playback_use_private_authenticated_routes(self):
        owner = self.client()
        owner_auth = self.setup_owner(owner)
        metadata = {"album": "Family", "caption": "Birthday clip", "accessScope": "household",
            "displayAllowed": True, "originalName": "birthday.mp4", "contentType": "video/mp4",
            "fileSize": len(VIDEO_MP4), "thumbnailSize": len(THUMBNAIL_JPEG)}
        payload = json.dumps(metadata).encode() + b"\n" + VIDEO_MP4 + THUMBNAIL_JPEG
        upload = urllib.request.Request(self.base + "/api/photos", payload, {
            "Content-Type": "application/octet-stream", "X-CSRF-Token": owner_auth["csrf"],
            "X-Mutation-Id": str(uuid.uuid4()),
        }, method="POST")
        try:
            response = owner.open(upload, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            result = json.loads(response.read())
            self.assertEqual(response.status, 201)
            self.assertEqual((result["mediaType"], result["contentType"]), ("video", "video/mp4"))

        playback = urllib.request.Request(self.base + result["imageUrl"])
        with owner.open(playback, timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), "video/mp4")
            self.assertIn("no-store", response.headers.get("Cache-Control", ""))
            self.assertIn("inline; filename=\"household-media.mp4\"", response.headers.get("Content-Disposition", ""))
            self.assertEqual(response.read(), VIDEO_MP4)

        partial_playback = urllib.request.Request(self.base + result["imageUrl"], headers={"Range": "bytes=4-11"})
        with owner.open(partial_playback, timeout=5) as response:
            self.assertEqual(response.status, 206)
            self.assertEqual(response.headers.get("Content-Range"), f"bytes 4-11/{len(VIDEO_MP4)}")
            self.assertEqual(response.read(), VIDEO_MP4[4:12])

    def test_calendar_series_and_exchange(self):
        owner = self.client()
        csrf = self.setup_owner(owner)["csrf"]

        def mutate(path, fields, method="POST"):
            return self.request(owner, path, {**fields, "csrf": csrf, "mutationId": str(uuid.uuid4())}, method=method)

        path = "/api/calendar"
        invalid = {"title": "Missing hour", "start": "2026-03-08T02:00", "end": "2026-03-08T03:30"}
        self.assertEqual(mutate(path, invalid)[0], 422)
        event = {
            "title": "Swim practice", "start": "2026-03-01T09:00", "end": "2026-03-01T10:00",
            "repeat": "weekly", "exceptions": ["2026-03-15"],
        }
        status, series = mutate(path, event)
        self.assertEqual(status, 201)
        url = path + "?from=2026-03-01&to=2026-03-25"
        _, result = self.request(owner, url)
        self.assertEqual([item["occurrenceStart"] for item in result["events"]],
                         ["2026-03-01T09:00:00", "2026-03-08T09:00:00", "2026-03-22T09:00:00"])
        self.assertEqual([item["occurrenceLocalStart"] for item in result["events"]],
                         ["2026-03-01T09:00:00", "2026-03-08T09:00:00", "2026-03-22T09:00:00"])
        self.assertEqual([item["utcOffset"] for item in result["events"]], ["-06:00", "-05:00", "-05:00"])

        all_day = {"title": "Family trip", "start": "2026-03-10", "end": "2026-03-12", "allDay": True}
        self.assertEqual(mutate(path, all_day)[0], 201)
        _, result = self.request(owner, path + "?from=2026-03-11&to=2026-03-12")
        self.assertEqual([(item["title"], item["occurrenceEnd"]) for item in result["events"]],
                         [("Family trip", "2026-03-12")])
        series_url = f"{path}/{series['id']}"
        self.assertEqual(mutate(series_url, {**event, "title": "Swim team", "expectedVersion": 1}, "PUT")[0], 200)
        self.assertEqual(mutate(series_url, {"expectedVersion": 1}, "DELETE")[0], 409)

        with owner.open(self.base + path + "/export", timeout=5) as response:
            self.assertEqual(response.headers["Content-Type"], "text/calendar; charset=utf-8")
            self.assertIn("no-store", response.headers["Cache-Control"])
            exported = response.read().decode()
        self.assertIn("SUMMARY:Swim team", exported)
        self.assertIn("RRULE:FREQ=WEEKLY", exported)
        self.assertIn("EXDATE", exported)
        self.assertEqual(mutate(series_url, {"expectedVersion": 2}, "DELETE")[0], 204)
        self.assertEqual(mutate(path + "/import", {"ics": exported})[0], 201)
        self.assertEqual(mutate(path + "/import", {"ics": exported})[1]["created"], 0)
        utc_series = "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Verification//EN",
                                    "BEGIN:VEVENT", "UID:synthetic-utc-series", "SUMMARY:UTC class",
                                    "DTSTART:20260301T150000Z", "DTEND:20260301T160000Z",
                                    "RRULE:FREQ=WEEKLY;COUNT=3", "END:VEVENT", "END:VCALENDAR", ""])
        self.assertEqual(mutate(path + "/import", {"ics": utc_series})[0], 201)
        _, expanded = self.request(owner, url)
        utc_events = [item for item in expanded["events"] if item["title"] == "UTC class"]
        self.assertEqual([item["occurrenceStart"] for item in utc_events],
                         ["2026-03-01T09:00:00", "2026-03-08T10:00:00", "2026-03-15T10:00:00"])
        self.assertEqual([item["occurrenceLocalStart"] for item in utc_events],
                         ["2026-03-01T15:00:00", "2026-03-08T15:00:00", "2026-03-15T15:00:00"])

        modified_ics = "\r\n".join([
            "BEGIN:VCALENDAR", "VERSION:2.0",
            "BEGIN:VEVENT", "UID:http-modified-series", "SUMMARY:Library visit",
            "DTSTART;TZID=America/Chicago:20261103T090000", "DTEND;TZID=America/Chicago:20261103T100000",
            "RRULE:FREQ=WEEKLY;COUNT=3", "END:VEVENT",
            "BEGIN:VEVENT", "UID:http-modified-series", "RECURRENCE-ID;TZID=America/Chicago:20261110T090000",
            "SUMMARY:Library visit moved", "DTSTART;TZID=America/New_York:20261111T103000",
            "DTEND;TZID=America/New_York:20261111T113000", "END:VEVENT",
            "END:VCALENDAR", "",
        ])
        status, imported = mutate(path + "/import", {"ics": modified_ics})
        self.assertEqual((status, imported["created"]), (201, 2))
        _, imported_events = self.request(owner, path + "?from=2026-11-03&to=2026-11-19")
        base_events = [item for item in imported_events["events"] if item["title"] == "Library visit"]
        detached = [item for item in imported_events["events"] if item["title"] == "Library visit moved"]
        self.assertEqual([item["occurrenceDate"] for item in base_events], ["2026-11-03", "2026-11-17"])
        self.assertEqual(len(detached), 1)
        self.assertEqual((detached[0]["sourceOccurrenceDate"], detached[0]["timezone"], detached[0]["start"]),
                         ("2026-11-10", "America/New_York", "2026-11-11T10:30:00"))


    def test_today_uses_household_date_and_separates_old_records(self):
        from datetime import datetime, timedelta, timezone
        from zoneinfo import ZoneInfo

        owner = self.client()
        login = self.setup_owner(owner)
        zone = ZoneInfo(login["user"]["timezone"])
        local_today = datetime.now(zone).date()
        today = local_today.isoformat()
        yesterday = (local_today - timedelta(days=1)).isoformat()
        tomorrow = (local_today + timedelta(days=1)).isoformat()
        next_midnight = datetime.combine(local_today + timedelta(days=1), datetime.min.time(), zone)
        last_local_hour = (next_midnight - timedelta(hours=1)).astimezone(timezone.utc).isoformat()
        for kind, title, due in [
            ("task", "Due late today", last_local_hour), ("task", "Overdue", yesterday),
            ("task", "Due tomorrow", tomorrow), ("meal", "Tonight", today),
            ("meal", "Yesterday's meal", yesterday), ("event", "Scheduled tomorrow", tomorrow),
        ]:
            self.assertEqual(self.request(owner, "/api/items", {
                "csrf": login["csrf"], "kind": kind, "title": title, "dueAt": due,
            })[0], 201)
        status, dashboard = self.request(owner, "/api/dashboard")
        self.assertEqual(status, 200)
        self.assertEqual(dashboard["date"], today)
        self.assertEqual([item["title"] for item in dashboard["chores"]], ["Due late today"])
        self.assertEqual([item["title"] for item in dashboard["overdue"]], ["Overdue"])
        self.assertEqual([item["title"] for item in dashboard["meals"]], ["Tonight"])
        self.assertEqual([item["title"] for item in dashboard["upcoming"]], ["Scheduled tomorrow"])

    def test_recurring_chore_approval_and_reward_redemption(self):
        owner, child = self.client(), self.client()
        password = "A disposable passphrase"
        owner_auth = self.setup_owner(owner)
        _, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child", "role": "child", "password": password,
        })
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})

        def write(client, auth, path, fields, mutation_id=None):
            return self.request(client, path, {**fields, "csrf": auth["csrf"], "mutationId": mutation_id or str(uuid.uuid4())})

        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        today = datetime.now(ZoneInfo(owner_auth["user"]["timezone"])).date()
        date = today.isoformat()
        tomorrow = (today + timedelta(days=1)).isoformat()
        status, chore = write(owner, owner_auth, "/api/chores", {
            "title": "Brush teeth", "start": date, "repeat": "daily", "routine": "bedtime",
            "assignees": [member["id"]], "points": 7, "approvalRequired": True,
            "checklist": ["Brush for two minutes", "Put toothbrush away"],
        })
        self.assertEqual(status, 201)
        _, board = self.request(child, f"/api/chores?date={tomorrow}")
        self.assertEqual(board["routineOrder"], ["morning", "anytime", "bedtime"])
        reorder = {"csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
                   "order": ["bedtime", "morning", "anytime"],
                   "reminderTimes": {"morning": "07:15", "anytime": "10:30", "bedtime": "20:45"}}
        status, updated_order = self.request(owner, "/api/chores/routines/order", reorder, method="PUT")
        self.assertEqual((status, updated_order["routineOrder"], updated_order["routineOrderVersion"]),
                         (200, ["bedtime", "morning", "anytime"], 2))
        self.assertEqual(updated_order["routineTimes"], reorder["reminderTimes"])
        child_reorder = {**reorder, "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
                         "expectedVersion": 2, "order": ["morning", "anytime", "bedtime"]}
        self.assertEqual(self.request(child, "/api/chores/routines/order", child_reorder, method="PUT")[0], 403)
        _, board = self.request(child, f"/api/chores?date={tomorrow}")
        self.assertEqual(board["routineOrder"], ["bedtime", "morning", "anytime"])
        self.assertEqual(board["scheduled"][0]["routine"], "bedtime")
        self.assertEqual(board["scheduled"][0]["status"], "open")
        self.assertEqual([step["title"] for step in board["scheduled"][0]["checklist"]],
                         ["Brush for two minutes", "Put toothbrush away"])
        finish_path = f"/api/chores/{chore['id']}/complete"
        completion = {"date": date, "assignedTo": member["id"], "expectedVersion": 1}
        self.assertEqual(write(child, child_auth, finish_path, completion)[0], 409)
        step_path = f"/api/chores/{chore['id']}/steps/toggle"
        for step in board["scheduled"][0]["checklist"]:
            status, checked = write(child, child_auth, step_path, {
                "date": date, "assignedTo": member["id"], "stepId": step["id"], "checked": True,
                "expectedVersion": step["version"], "expectedScheduleVersion": chore["version"],
            })
            self.assertEqual((status, checked["checked"]), (200, True))
        request_id = str(uuid.uuid4())
        status, done = write(child, child_auth, finish_path, completion, request_id)
        self.assertEqual((status, done["status"]), (200, "pending"))
        self.assertEqual(write(child, child_auth, finish_path, completion, request_id)[1]["id"], done["id"])
        deadline = time.monotonic() + 8
        approval_notice = None
        while time.monotonic() < deadline:
            _, adult_inbox = self.request(owner, "/api/notifications")
            approval_notice = next((item for item in adult_inbox["notifications"]
                                    if item["category"] == "reward.approval"
                                    and item["title"] == "Chore approval needed: Brush teeth"), None)
            if approval_notice:
                break
            time.sleep(.1)
        self.assertIsNotNone(approval_notice, "a pending chore should alert its adult reviewers")
        self.assertNotIn("Brush for two minutes", approval_notice["body"])
        self.assertFalse(any(item["category"] == "reward.approval"
                             for item in self.request(child, "/api/notifications")[1]["notifications"]))
        self.assertEqual(self.request(child, "/api/summary")[1]["members"][1]["points"], 0)
        approval = f"/api/chores/occurrences/{done['id']}/review"
        self.assertEqual(write(child, child_auth, approval, {"approved": True, "expectedVersion": done["version"]})[0], 403)
        self.assertEqual(write(owner, owner_auth, approval, {"approved": True, "expectedVersion": done["version"]})[1]["status"], "approved")
        self.assertEqual(write(owner, owner_auth, approval, {"approved": True, "expectedVersion": done["version"]})[0], 409)
        from urllib.parse import urlencode
        history_query = urlencode({"date_from": date, "date_to": date, "status": "approved",
                                   "member": member["id"], "limit": 1})
        history_status, history = self.request(owner, f"/api/chores/history?{history_query}")
        self.assertEqual(history_status, 200)
        self.assertEqual([(entry["id"], entry["beneficiary"], entry["status"])
                          for entry in history["entries"]], [(done["id"], member["id"], "approved")])
        own_history = self.request(child, "/api/chores/history?status=approved")[1]
        self.assertEqual({entry["beneficiary"] for entry in own_history["entries"]}, {member["id"]})
        self.assertEqual(self.request(child, f"/api/chores/history?member=owner")[0], 403)
        status, reward = write(owner, owner_auth, "/api/rewards", {"title": "Choose a movie", "points": 5})
        self.assertEqual(status, 201)
        status, request = write(child, child_auth, f"/api/rewards/{reward['id']}/request", {"expectedVersion": 1})
        self.assertEqual((status, request["status"]), (201, "pending"))
        self.assertEqual(write(child, child_auth, f"/api/rewards/{reward['id']}/request", {"expectedVersion": 1})[0], 409)
        deadline = time.monotonic() + 8
        reward_notice = None
        while time.monotonic() < deadline:
            _, adult_inbox = self.request(owner, "/api/notifications")
            reward_notice = next((item for item in adult_inbox["notifications"]
                                  if item["category"] == "reward.approval"
                                  and item["title"] == "Reward approval needed"), None)
            if reward_notice:
                break
            time.sleep(.1)
        self.assertIsNotNone(reward_notice, "a pending reward redemption should alert adults")
        self.assertFalse(any(item["category"] == "reward.approval"
                             and item["title"] == "Reward approval needed"
                             for item in self.request(child, "/api/notifications")[1]["notifications"]))
        with sqlite3.connect(self.database_path) as con:
            source_id, source_version = con.execute("""SELECT id,version FROM scheduled_reminders
                WHERE household_id=(SELECT id FROM households LIMIT 1) AND source_key=?""",
                (f"reward.approval:{request['id']}",)).fetchone()
        _, child_inbox = self.request(child, "/api/notifications")
        self.assertNotIn(source_id, {item["id"] for item in child_inbox["reminders"]})
        self.assertEqual(self.request(child, f"/api/reminders/{source_id}", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": source_version,
        }, method="DELETE")[0], 404)
        review_path = f"/api/rewards/redemptions/{request['id']}/review"
        self.assertEqual(write(owner, owner_auth, review_path, {"approved": True, "expectedVersion": 1})[1]["status"], "approved")
        with sqlite3.connect(self.database_path) as con:
            source_state, source_signature = con.execute("""SELECT state,source_signature FROM scheduled_reminders
                WHERE household_id=(SELECT id FROM households LIMIT 1) AND source_key=?""",
                (f"reward.approval:{request['id']}",)).fetchone()
        self.assertEqual((source_state, source_signature), ("complete", None))
        _, store = self.request(child, "/api/rewards")
        self.assertEqual(store["balance"], 2)
        self.assertEqual(store["requests"][0]["title"], "Choose a movie")

    def test_meal_plan_scales_and_synchronizes_groceries(self):
        owner = self.client()
        auth = self.setup_owner(owner)

        def write(path, fields, method="POST"):
            return self.request(owner, path, {**fields, "csrf": auth["csrf"], "mutationId": str(uuid.uuid4())},
                                method=method)

        status, recipe = write("/api/recipes", {
            "title": "Breakfast oats", "servings": 2, "instructions": "Cook oats. Add milk.", "tags": ["quick", "breakfast"],
            "ingredients": [{"name": "Oats", "quantity": "1.5", "unit": "cups", "category": "Pantry"}],
        })
        self.assertEqual(status, 201)
        _, found = self.request(owner, "/api/recipes?q=oats&tag=quick")
        self.assertEqual((found["recipes"][0]["id"], found["recipes"][0]["tags"]),
                         (recipe["id"], ["breakfast", "quick"]))
        child = self.client()
        password = "Recipe child passphrase"
        _, child_member = self.request(owner, "/api/members", {
            "csrf": auth["csrf"], "displayName": "Recipe Child", "username": "recipe-child",
            "role": "child", "password": password,
        })
        _, child_auth = self.request(child, "/api/login", {"username": "recipe-child", "password": password})
        favorite_body = {"csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
                         "expectedVersion": 1, "favorite": True}
        status, favorite = self.request(child, f"/api/recipes/{recipe['id']}/favorite", favorite_body)
        self.assertEqual((status, favorite["favorite"]), (200, True))
        self.assertEqual(self.request(owner, "/api/recipes")[1]["recipes"][0]["favorite"], False)
        self.assertTrue(self.request(child, "/api/recipes?q=OATS")[1]["recipes"][0]["favorite"])
        self.assertEqual(self.request(child, f"/api/recipes/{recipe['id']}", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="PUT")[0], 403)
        fields = {"date": "2026-11-23", "slot": "breakfast", "recipeId": recipe["id"], "servings": 4}
        status, meal = write("/api/meals", fields)
        self.assertEqual(status, 201)
        _, plan = self.request(owner, "/api/meals?date=2026-11-25")
        self.assertEqual((plan["weekStart"], plan["meals"][0]["title"], plan["meals"][0]["servings"]),
                         ("2026-11-23", "Breakfast oats", 4))
        sync = {"date": "2026-11-23", "listId": "default"}
        self.assertEqual(write("/api/meals/groceries", sync)[1]["created"], 1)
        self.assertEqual(write("/api/meals/groceries", sync)[1]["created"], 0)
        _, groceries = self.request(owner, "/api/shopping")
        self.assertEqual([item["quantity"] for item in groceries["items"]], ["3 cups"])
        self.assertEqual(write(f"/api/meals/{meal['id']}", {**fields, "servings": 2, "expectedVersion": 1}, "PUT")[0], 200)
        self.assertEqual(write("/api/meals/groceries", sync)[1]["updated"], 1)
        _, groceries = self.request(owner, "/api/shopping")
        self.assertEqual([item["quantity"] for item in groceries["items"]], ["1.5 cups"])
        self.assertEqual(write(f"/api/meals/{meal['id']}", {"expectedVersion": 2}, "DELETE")[0], 204)
        self.assertEqual(write("/api/meals/groceries", sync)[1]["removed"], 1)
        self.assertEqual(self.request(owner, "/api/shopping")[1]["items"], [])

    def test_foreign_household_cannot_generate_groceries_into_another_household_list(self):
        first, second = self.client(), self.client()
        first_auth = self.setup_owner(first)
        second_auth = self.setup_foreign_owner(second)
        status, recipe = self.request(first, "/api/recipes", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Private grocery recipe", "servings": 2,
            "instructions": "Cook the oats.",
            "ingredients": [{"name": "Oats", "quantity": "2", "unit": "cups", "category": "Pantry"}],
        })
        self.assertEqual(status, 201)
        status, _ = self.request(first, "/api/meals", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "date": "2026-12-07", "slot": "dinner", "recipeId": recipe["id"], "servings": 2,
        })
        self.assertEqual(status, 201)
        status, foreign_list = self.request(second, "/api/shopping/lists", {
            "csrf": second_auth["csrf"], "mutationId": str(uuid.uuid4()), "name": "Foreign groceries",
        })
        self.assertEqual(status, 201)

        status, _ = self.request(first, "/api/meals/groceries", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "date": "2026-12-07", "listId": foreign_list["id"],
        })
        self.assertEqual(status, 404)
        own_groceries_status, own_groceries = self.request(second, "/api/meals/groceries", {
            "csrf": second_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "date": "2026-12-07", "listId": foreign_list["id"],
        })
        self.assertEqual((own_groceries_status, own_groceries["created"]), (200, 0))
        self.assertEqual(self.request(first, "/api/shopping")[1]["items"], [])
        foreign_groceries = self.request(second, f"/api/shopping?list={foreign_list['id']}")[1]
        self.assertEqual((foreign_groceries["list"]["id"], foreign_groceries["items"]),
                         (foreign_list["id"], []))
        with sqlite3.connect(self.database_path) as connection:
            sources = connection.execute(
                "SELECT household_id,list_key,item_id FROM grocery_sources WHERE week_start=?",
                ("2026-12-07",),
            ).fetchall()
            shopping_items = connection.execute(
                "SELECT id,household_id FROM items WHERE kind='shopping'",
            ).fetchall()
        self.assertEqual(sources, [])
        self.assertEqual(shopping_items, [])

    def test_leftover_meals_stay_in_the_plan_without_creating_grocery_items(self):
        owner = self.client()
        auth = self.setup_owner(owner)

        def write(path, fields, method="POST"):
            return self.request(owner, path, {**fields, "csrf": auth["csrf"], "mutationId": str(uuid.uuid4())},
                                method=method)

        _, recipe = write("/api/recipes", {
            "title": "Roast chicken", "servings": 4, "instructions": "Roast.",
            "ingredients": [{"name": "Chicken", "quantity": "1", "unit": "whole", "category": "Meat"}],
        })
        fields = {"date": "2026-12-07", "slot": "lunch", "recipeId": recipe["id"], "servings": 2,
                  "leftover": True}
        status, meal = write("/api/meals", fields)
        self.assertEqual(status, 201)
        self.assertTrue(meal["leftover"])
        _, plan = self.request(owner, "/api/meals?date=2026-12-07")
        self.assertTrue(next(entry for entry in plan["meals"] if entry["id"] == meal["id"])["leftover"])
        grocery_sync = {"date": "2026-12-07", "listId": "default"}
        self.assertEqual(write("/api/meals/groceries", grocery_sync)[1]["created"], 0)
        self.assertEqual(self.request(owner, "/api/shopping")[1]["items"], [])

        updated = {**fields, "leftover": False, "expectedVersion": 1}
        status, meal = write(f"/api/meals/{meal['id']}", updated, "PUT")
        self.assertEqual((status, meal["leftover"]), (200, False))
        self.assertEqual(write("/api/meals/groceries", grocery_sync)[1]["created"], 1)
        updated = {**fields, "leftover": True, "expectedVersion": 2}
        self.assertEqual(write(f"/api/meals/{meal['id']}", updated, "PUT")[0], 200)
        self.assertEqual(write("/api/meals/groceries", grocery_sync)[1]["removed"], 1)
        self.assertEqual(self.request(owner, "/api/shopping")[1]["items"], [])

    @unittest.skipUnless(os.environ.get("HOUSEHOLD_SIX_AI_LIVE") == "1", "requires a configured local Ollama model")
    def test_six_real_model_and_explicit_confirmation(self):
        owner = self.client()
        auth = self.setup_owner(owner)

        def write(path, fields, request_id=None):
            return self.request(owner, path, {**fields, "csrf": auth["csrf"], "mutationId": request_id or str(uuid.uuid4())})

        cases = [
            ("grocery", "Add 2 bags of rolled oats to groceries.", "proposal", "deterministic"),
            ("calendar", "Schedule Library visit tomorrow from 09:00 to 10:00.", "proposal", "local_model"),
            ("calendar", "Create two events: school concert on 2027-03-09 and class trip on 2027-03-11.", "proposal", "deterministic"),
            ("chore", "Every morning starting tomorrow, feed the cat.", "proposal", "local_model"),
            ("question", "How many items are on the shopping list?", "result", "deterministic"),
            ("recipe", "Banana oats. Serves 2. Ingredients: 1 cup oats; 2 bananas. Bring to a simmer and serve.", "proposal", "local_model"),
            ("document", "Library reminder: book club meets on the first Friday. Bring your library card.", "result", "deterministic"),
        ]
        for kind, prompt, expected, mode in cases:
            with self.subTest(kind=kind):
                status, created = write("/api/six", {"kind": kind, "text": prompt})
                self.assertEqual(status, 202)
                for _ in range(150):
                    _, result = self.request(owner, "/api/six")
                    job = next(item for item in result["jobs"] if item["id"] == created["id"])
                    if job["state"] not in {"queued", "running"}:
                        break
                    time.sleep(.5)
                self.assertEqual(job["state"], expected, job["result"])
                self.assertEqual(job["result"]["processingMode"], mode)
                if kind == "calendar" and "two events:" in prompt:
                    events = job["result"]["data"]["events"]
                    self.assertEqual(len(events), 2)
                    self.assertFalse(self.request(owner, "/api/calendar?from=2027-03-09&to=2027-03-12")[1]["events"])
                    status, applied = write(f"/api/six/{job['id']}/decision", {
                        "confirm": True, "expectedVersion": job["version"],
                    })
                    self.assertEqual((status, applied["state"]), (200, "applied"))
                    _, saved = self.request(owner, "/api/calendar?from=2027-03-09&to=2027-03-12")
                    self.assertEqual([event["title"] for event in saved["events"]], ["school concert", "class trip"])
                if kind == "grocery":
                    self.assertEqual(self.request(owner, "/api/shopping")[1]["items"], [])
                    proposal_path = f"/api/six/{job['id']}/proposal"
                    decision_path = f"/api/six/{job['id']}/decision"
                    stale_version = job["version"]
                    status, job = write(proposal_path, {
                        "expectedVersion": stale_version,
                        "proposal": {"kind": "grocery", "data": {"items": [
                            {"title": "Rolled oats for pancakes", "quantity": "3 bags", "category": "Pantry"},
                        ]}},
                    })
                    self.assertEqual((status, job["state"], job["version"]), (200, "proposal", stale_version + 1))
                    status, stale = write(decision_path, {"confirm": True, "expectedVersion": stale_version})
                    self.assertEqual(status, 409)
                    decision = {"confirm": True, "expectedVersion": job["version"]}
                    request_id = str(uuid.uuid4())
                    self.assertEqual(write(decision_path, decision, request_id)[1]["state"], "applied")
                    self.assertEqual(write(decision_path, decision, request_id)[1]["state"], "applied")
                    self.assertEqual(len(self.request(owner, "/api/shopping")[1]["items"]), 1)
                    self.assertEqual(self.request(owner, "/api/shopping")[1]["items"][0]["title"],
                                     "Rolled oats for pancakes")
                if kind == "question":
                    self.assertEqual(job["result"]["topic"], "shopping")
                    self.assertIn("1 to get", job["result"]["lines"][0])

    def test_inventory_preserves_stock_and_rejects_stale_changes(self):
        owner = self.client()
        auth = self.setup_owner(owner)

        def write(path, fields, method="POST", request_id=None):
            return self.request(owner, path, {**fields, "csrf": auth["csrf"], "mutationId": request_id or str(uuid.uuid4())},
                                method=method)

        status, item = write("/api/inventory", {
            "title": "Yogurt", "location": "refrigerator", "quantity": "1.5",
            "unit": "containers", "threshold": "1", "expiresOn": "2027-04-30",
        })
        self.assertEqual(status, 201)
        destination = f"/api/inventory/{item['id']}/stock"
        operation = str(uuid.uuid4())
        fields = {"direction": "use", "amount": "0.75", "expectedVersion": 1}
        self.assertEqual(write(destination, fields, request_id=operation)[1]["quantity"], "0.75")
        self.assertEqual(write(destination, fields, request_id=operation)[1]["quantity"], "0.75")
        self.assertEqual(write(destination, fields)[0], 409)
        self.assertEqual(write(destination, {"direction": "use", "amount": "1", "expectedVersion": 2})[0], 409)
        _, inventory = self.request(owner, "/api/inventory?location=refrigerator")
        self.assertTrue(inventory["items"][0]["low"])
        self.assertEqual(inventory["history"][0]["amount"], "0.75")
        self.assertFalse(self.request(owner, "/api/inventory?location=freezer")[1]["items"])

    def test_inventory_history_http_search_and_role_permissions(self):
        owner, child = self.client(), self.client()
        auth = self.setup_owner(owner)
        child_password = "A disposable child passphrase"
        self.assertEqual(self.request(owner, "/api/members", {
            "csrf": auth["csrf"], "displayName": "Child", "username": "child",
            "role": "child", "password": child_password,
        })[0], 201)
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": child_password})

        def write(path, fields, method="POST"):
            return self.request(owner, path, {**fields, "csrf": auth["csrf"], "mutationId": str(uuid.uuid4())},
                                method=method)

        status, item = write("/api/inventory", {
            "title": "Brown rice", "location": "pantry", "quantity": "3", "unit": "bags", "threshold": "1",
        })
        self.assertEqual(status, 201)
        self.assertEqual(write(f"/api/inventory/{item['id']}/stock", {
            "direction": "use", "amount": "1", "expectedVersion": 1,
        })[0], 200)

        query = urllib.parse.urlencode({"item": "rice", "location": "pantry", "direction": "use"})
        status, history = self.request(owner, f"/api/inventory/history?{query}")
        self.assertEqual(status, 200)
        self.assertEqual([(entry["title"], entry["amount"], entry["direction"])
                          for entry in history["entries"]], [("Brown rice", "1", "use")])
        self.assertEqual(self.request(owner, "/api/inventory/history?location=garage")[0], 422)
        self.assertEqual(self.request(child, "/api/inventory/history")[0], 403)

    def test_inventory_barcode_is_saved_and_validated(self):
        owner = self.client()
        auth = self.setup_owner(owner)

        def write(path, fields, method="POST"):
            return self.request(owner, path, {**fields, "csrf": auth["csrf"], "mutationId": str(uuid.uuid4())},
                                method=method)

        status, item = write("/api/inventory", {
            "title": "Cereal", "location": "pantry", "quantity": "1", "unit": "box",
            "threshold": "0", "barcode": "0036000291452",
        })
        self.assertEqual(status, 201)
        self.assertEqual(item["barcode"], "0036000291452")
        status, updated = write(f"/api/inventory/{item['id']}", {
            "title": "Cereal", "location": "pantry", "quantity": "1", "unit": "box",
            "threshold": "0", "barcode": "UPC-A:0036000291452", "expectedVersion": 1,
        }, method="PUT")
        self.assertEqual(status, 200)
        self.assertEqual(updated["barcode"], "UPC-A:0036000291452")
        self.assertEqual(self.request(owner, "/api/inventory")[1]["items"][0]["barcode"], "UPC-A:0036000291452")
        self.assertEqual(write("/api/inventory", {
            "title": "Invalid barcode", "location": "pantry", "quantity": "1", "unit": "box",
            "threshold": "0", "barcode": "x" * 129,
        })[0], 422)
        self.assertEqual(write("/api/inventory", {
            "title": "Invalid control", "location": "pantry", "quantity": "1", "unit": "box",
            "threshold": "0", "barcode": "bad\x01code",
        })[0], 422)

    def test_cross_household_api_cannot_read_or_modify_identified_records(self):
        import sqlite3

        from app.server import pw_hash

        first, second = self.client(), self.client()
        auth = self.setup_owner(first)
        password = "A separate synthetic password"
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("INSERT INTO households(id,name) VALUES('separate','Separate')")
            connection.execute("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('second','separate','second',?,'Second','owner')""", (pw_hash(password),))
        _, second_login = self.request(second, "/api/login", {"username": "second", "password": password})
        fields = {"csrf": auth["csrf"], "mutationId": str(uuid.uuid4()), "name": "Private list"}
        _, first_list = self.request(first, "/api/shopping/lists", fields)
        item_status, first_item = self.request(first, f"/api/shopping/lists/{first_list['id']}/items", {
            "csrf": auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Private oats",
            "quantity": "2 bags", "category": "Dry goods",
        })
        self.assertEqual(item_status, 201)
        status, _ = self.request(second, "/api/shopping?list=" + first_list["id"])
        self.assertEqual(status, 404)
        foreign_default_list = self.request(second, "/api/shopping")[1]
        self.assertNotIn(first_list["id"], json.dumps(foreign_default_list))
        self.assertNotIn("Private list", json.dumps(foreign_default_list))
        self.assertNotIn(first_item["id"], json.dumps(foreign_default_list))
        status, _ = self.request(second, f"/api/shopping/lists/{first_list['id']}/items", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "title": "Foreign change",
        })
        self.assertEqual(status, 404)
        item_path = f"/api/shopping/items/{first_item['id']}"
        for method, fields in (
            ("PUT", {"title": "Foreign overwrite", "quantity": "99 bags", "category": "Changed",
                     "expectedVersion": 1}),
            ("DELETE", {"expectedVersion": 1}),
        ):
            status, _ = self.request(second, item_path, {
                **fields, "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()),
            }, method=method)
            self.assertEqual(status, 404, f"foreign shopping item {method} was not hidden")
        self.assertEqual(self.request(second, f"/api/items/{first_item['id']}/complete", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        })[0], 404)
        owner_list = self.request(first, "/api/shopping?list=" + first_list["id"])[1]
        self.assertEqual([(item["id"], item["title"], item["quantity"], item["completed"])
                          for item in owner_list["items"]],
                         [(first_item["id"], "Private oats", "2 bags", 0)])
        replay = {"csrf": auth["csrf"], "mutationId": str(uuid.uuid4()), "kind": "task", "title": "Private task"}
        status, original = self.request(first, "/api/items", replay)
        self.assertEqual(status, 201)
        self.assertEqual(self.request(first, "/api/items", replay)[1]["id"], original["id"])
        self.assertEqual(self.request(first, "/api/items", {**replay, "title": "Changed content"})[0], 409)
        foreign_task_status, foreign_task = self.request(second, "/api/items", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()),
            "kind": "task", "title": "Second household task",
        })
        self.assertEqual(foreign_task_status, 201)
        owner_tasks = self.request(first, "/api/items?kind=task")[1]["items"]
        foreign_tasks = self.request(second, "/api/items?kind=task")[1]["items"]
        self.assertIn(original["id"], {item["id"] for item in owner_tasks})
        self.assertNotIn(foreign_task["id"], {item["id"] for item in owner_tasks})
        self.assertEqual([item["id"] for item in foreign_tasks], [foreign_task["id"]])

    def test_foreign_household_cannot_change_recipe_favorite_over_http(self):
        first, second = self.client(), self.client()
        first_auth = self.setup_owner(first)
        second_auth = self.setup_foreign_owner(second)
        status, recipe = self.request(first, "/api/recipes", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Private household recipe", "servings": 4,
            "instructions": "Bake until done.",
            "ingredients": [{"name": "Oats", "quantity": "2", "unit": "cups", "category": "Pantry"}],
        })
        self.assertEqual(status, 201)

        status, _ = self.request(second, f"/api/recipes/{recipe['id']}/favorite", {
            "csrf": second_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": 1, "favorite": True,
        })
        self.assertEqual(status, 404)
        self.assertEqual(self.request(second, "/api/recipes")[1]["recipes"], [])
        owner_recipe = self.request(first, "/api/recipes")[1]["recipes"][0]
        self.assertEqual((owner_recipe["id"], owner_recipe["favorite"]), (recipe["id"], False))
        with sqlite3.connect(self.database_path) as connection:
            favorites = connection.execute(
                "SELECT household_id,member_id,favorite FROM recipe_favorites WHERE recipe_id=?",
                (recipe["id"],),
            ).fetchall()
        self.assertEqual(favorites, [])

    def test_cross_household_profile_and_parent_pin_writes_stay_in_actor_home(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        foreign_profile_before = self.request(foreign, "/api/me")[1]["user"]

        status, _ = self.request(owner, "/api/members/profile", {
            "csrf": owner_auth["csrf"], "targetId": foreign_profile_before["id"],
            "displayName": "Cross-household profile overwrite",
        }, method="PUT")
        self.assertEqual(status, 404)
        foreign_profile_after = self.request(foreign, "/api/me")[1]["user"]
        self.assertEqual(foreign_profile_after["displayName"], foreign_profile_before["displayName"])

        spoofed_pin = self.request(owner, "/api/parent-pin", {
            "csrf": owner_auth["csrf"], "pin": "539182",
            "householdId": foreign_auth["user"]["householdId"],
            "household_id": foreign_auth["user"]["householdId"],
        }, method="PUT")
        self.assertEqual(spoofed_pin[0], 422)
        self.assertFalse(self.request(owner, "/api/parent-pin/status")[1]["configured"])
        self.assertFalse(self.request(foreign, "/api/parent-pin/status")[1]["configured"])

        self.assertEqual(self.request(owner, "/api/parent-pin", {
            "csrf": owner_auth["csrf"], "pin": "539182",
        }, method="PUT")[0], 200)
        self.assertTrue(self.request(owner, "/api/parent-pin/status")[1]["configured"])
        self.assertFalse(self.request(foreign, "/api/parent-pin/status")[1]["configured"])

    def test_cross_household_http_scopes_calendar_property_budget_and_emergency_records(self):
        import sqlite3

        from app.server import pw_hash

        first, second = self.client(), self.client()
        first_auth = self.setup_owner(first)
        password = "A separate synthetic password"
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("INSERT INTO households(id,name,timezone) VALUES('separate','Separate','UTC')")
            connection.execute("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('second','separate','second',?,'Second','owner')""", (pw_hash(password),))
        second_login = self.request(second, "/api/login", {"username": "second", "password": password})[1]

        event_status, event = self.request(first, "/api/calendar", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Private calendar entry",
            "start": "2035-04-06T15:00", "end": "2035-04-06T16:00",
        })
        self.assertEqual(event_status, 201)
        event_range = "/api/calendar?from=2035-04-06&to=2035-04-07"
        self.assertEqual(self.request(second, event_range)[1]["events"], [])
        self.assertEqual(self.request(second, f"/api/calendar/{event['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "title": "Cross-household edit", "start": "2035-04-06T15:00", "end": "2035-04-06T16:00",
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(second, f"/api/calendar/{event['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="DELETE")[0], 404)
        owner_events = self.request(first, event_range)[1]["events"]
        self.assertEqual([(item["id"], item["title"], item["version"]) for item in owner_events],
                         [(event["id"], "Private calendar entry", 1)])

        inventory_status, inventory = self.request(first, "/api/inventory", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Private pantry item",
            "location": "pantry", "quantity": "2", "unit": "cans", "threshold": "0",
        })
        self.assertEqual(inventory_status, 201)
        self.assertEqual(self.request(second, "/api/inventory")[1]["items"], [])
        self.assertEqual(self.request(second, f"/api/inventory/{inventory['id']}/stock", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "direction": "use",
            "amount": "1", "expectedVersion": 1,
        })[0], 404)
        for method, fields in (
            ("PUT", {"title": "Foreign overwrite", "details": "Changed", "location": "freezer",
                     "quantity": "99", "unit": "cans", "threshold": "0", "expectedVersion": 1}),
            ("DELETE", {"expectedVersion": 1}),
        ):
            status, _ = self.request(second, f"/api/inventory/{inventory['id']}", {
                **fields, "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()),
            }, method=method)
            self.assertEqual(status, 404, f"foreign inventory {method} was not hidden")
        owner_items = self.request(first, "/api/inventory")[1]["items"]
        unchanged = next(item for item in owner_items if item["id"] == inventory["id"])
        self.assertEqual((unchanged["title"], unchanged["quantity"], unchanged["location"], unchanged["version"]),
                         ("Private pantry item", "2", "pantry", 1))
        movement_status, _ = self.request(first, f"/api/inventory/{inventory['id']}/stock", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "direction": "use",
            "amount": "1", "expectedVersion": 1,
        })
        self.assertEqual(movement_status, 200)
        owner_history_status, owner_history = self.request(first, "/api/inventory/history")
        foreign_history_status, foreign_history = self.request(second, "/api/inventory/history")
        self.assertEqual((owner_history_status, foreign_history_status), (200, 200))
        self.assertEqual([(entry["title"], entry["direction"], entry["amount"])
                          for entry in owner_history["entries"]], [("Private pantry item", "use", "1")])
        self.assertEqual(foreign_history["entries"], [])

        maintenance_status, schedule = self.request(first, "/api/maintenance", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Private HVAC filter",
            "category": "hvac", "dueOn": "2035-04-06", "frequency": "once",
        })
        self.assertEqual(maintenance_status, 201)
        self.assertEqual(self.request(second, "/api/maintenance")[1]["schedules"], [])
        self.assertEqual(self.request(second, f"/api/maintenance/{schedule['id']}/complete", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "performedOn": "2035-04-06", "costCents": 0,
        })[0], 404)
        self.assertEqual(self.request(second, f"/api/maintenance/{schedule['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "title": "Foreign maintenance edit", "category": "hvac", "dueOn": "2035-04-06",
            "frequency": "once",
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(second, f"/api/maintenance/{schedule['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="DELETE")[0], 404)
        self.assertEqual(self.request(first, "/api/maintenance")[1]["schedules"][0]["title"], "Private HVAC filter")

        vehicle_status, vehicle = self.request(first, "/api/vehicles", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "make": "Toyota", "model": "Prius",
            "year": 2022, "fuel": "hybrid", "odometer": 28000,
        })
        self.assertEqual(vehicle_status, 201)
        self.assertEqual(self.request(second, "/api/vehicles")[1]["vehicles"], [])
        self.assertEqual(self.request(second, f"/api/vehicles/{vehicle['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "make": "Cross-household", "model": "Edit", "year": 2022, "fuel": "hybrid", "odometer": 28000,
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(second, f"/api/vehicles/{vehicle['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="DELETE")[0], 404)
        self.assertEqual(self.request(first, "/api/vehicles")[1]["vehicles"][0]["make"], "Toyota")
        self.assertEqual(self.request(second, "/api/vehicles/services", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "vehicleId": vehicle["id"],
            "serviceType": "Tire rotation", "performedOn": "2035-04-06", "odometer": 28000,
            "costCents": 0,
        })[0], 404)

        income_status, income = self.request(first, "/api/budget/income", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "month": "2035-04",
            "source": "Private paycheck", "amount": "250.00",
        })
        self.assertEqual(income_status, 201)
        self.assertEqual(self.request(second, "/api/budget?month=2035-04")[1]["summary"]["incomeCents"], 0)
        self.assertEqual(self.request(second, f"/api/budget/income/{income['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": income["version"],
            "month": "2035-04", "source": "Cross-household edit", "amount": "1.00",
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(second, f"/api/budget/income/{income['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": income["version"],
        }, method="DELETE")[0], 404)
        owner_budget = self.request(first, "/api/budget?month=2035-04")[1]
        self.assertEqual(owner_budget["summary"]["incomeCents"], 25000)
        self.assertEqual(owner_budget["income"][0]["source"], "Private paycheck")

        expense_status, expense = self.request(first, "/api/budget/expenses", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "date": "2035-04-06",
            "category": "Utilities", "description": "Private expense", "amount": "31.27",
        })
        self.assertEqual(expense_status, 201)
        self.assertEqual(self.request(second, f"/api/budget/expenses/{expense['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "date": "2035-04-06", "category": "Utilities", "description": "Cross-household edit",
            "amount": "1.00",
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(second, f"/api/budget/expenses/{expense['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="DELETE")[0], 404)

        bill_status, bill = self.request(first, "/api/budget/bills", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Private bill",
            "category": "Utilities", "amount": "84.15", "dueOn": "2035-04-10", "frequency": "monthly",
        })
        self.assertEqual(bill_status, 201)
        self.assertEqual(self.request(second, f"/api/budget/bills/{bill['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "title": "Cross-household edit", "category": "Utilities", "amount": "1.00",
            "dueOn": "2035-04-10", "frequency": "monthly",
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(second, f"/api/budget/bills/{bill['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="DELETE")[0], 404)
        self.assertEqual(self.request(second, f"/api/budget/bills/{bill['id']}/pay", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "paidOn": "2035-04-06", "amount": "84.15",
        })[0], 404)

        target_status, target = self.request(first, "/api/budget/targets", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "month": "2035-04",
            "category": "Utilities", "amount": "200.00",
        })
        self.assertEqual(target_status, 201)
        self.assertEqual(self.request(second, f"/api/budget/targets/{target['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "amount": "1.00",
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(second, f"/api/budget/targets/{target['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="DELETE")[0], 404)

        goal_status, goal = self.request(first, "/api/budget/goals", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Private savings goal",
            "targetAmount": "1000.00", "savedAmount": "50.00", "targetDate": "2035-12-31",
            "notes": "Private note",
        })
        self.assertEqual(goal_status, 201)
        self.assertEqual(self.request(second, f"/api/budget/goals/{goal['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "title": "Cross-household edit", "targetAmount": "1.00", "targetDate": "2035-12-31",
            "notes": "Changed",
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(second, f"/api/budget/goals/{goal['id']}/deposit", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "amount": "1.00",
        })[0], 404)
        self.assertEqual(self.request(second, f"/api/budget/goals/{goal['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="DELETE")[0], 404)

        owner_budget = self.request(first, "/api/budget?month=2035-04")[1]
        self.assertEqual(owner_budget["income"][0]["source"], "Private paycheck")
        self.assertEqual(owner_budget["expenses"][0]["description"], "Private expense")
        self.assertEqual(owner_budget["bills"][0]["title"], "Private bill")
        self.assertEqual(owner_budget["billPayments"], [])
        self.assertEqual(owner_budget["targets"][0]["amountCents"], 20000)
        self.assertEqual((owner_budget["goals"][0]["title"], owner_budget["goals"][0]["savedCents"]),
                         ("Private savings goal", 5000))
        for collection, record in (("income", income), ("expenses", expense)):
            owner_archive = self.request(first, f"/api/budget/{collection}/{record['id']}", {
                "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            }, method="DELETE")
            self.assertEqual(owner_archive[0], 200)
            self.assertEqual(self.request(second, f"/api/budget/{collection}/{record['id']}/restore", {
                "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 2,
            })[0], 404)
        archived_budget = self.request(first, "/api/budget?month=2035-04")[1]
        self.assertEqual(archived_budget["summary"]["incomeCents"], 0)
        self.assertEqual(archived_budget["summary"]["expenseCents"], 0)
        self.assertFalse(archived_budget["archivedIncome"][0]["active"])
        self.assertFalse(archived_budget["archivedExpenses"][0]["active"])

        contact_status, contact = self.request(first, "/api/emergency", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "category": "emergency_contact",
            "title": "Private emergency contact", "contactName": "Synthetic contact", "phone": "555-0182",
        })
        self.assertEqual(contact_status, 201)
        self.assertEqual(self.request(second, "/api/emergency")[1]["records"], [])
        self.assertEqual(self.request(second, f"/api/emergency/{contact['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "category": "emergency_contact", "title": "Cross-household edit", "contactName": "Changed",
            "phone": "555-0182",
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(second, f"/api/emergency/{contact['id']}", {
            "csrf": second_login["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="DELETE")[0], 404)
        owner_emergency = self.request(first, "/api/emergency")[1]["records"]
        self.assertEqual([record["id"] for record in owner_emergency], [contact["id"]])
        self.assertEqual(owner_emergency[0]["title"], "Private emergency contact")

    def test_foreign_household_can_create_domain_records_in_its_own_scope(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        foreign_user = foreign_auth["user"]

        def write(client, auth, path, fields, method="POST", forge_scope=False):
            payload = {**fields, "csrf": auth["csrf"], "mutationId": str(uuid.uuid4())}
            if forge_scope:
                owner_household = owner_auth["user"]["householdId"]
                payload.update({"household_id": owner_household, "householdId": owner_household})
            return self.request(client, path, payload, method=method)

        def assert_foreign_only(collection_path, record_id):
            _, foreign_records = self.request(foreign, collection_path)
            _, owner_records = self.request(owner, collection_path)
            self.assertIn(record_id, json.dumps(foreign_records, sort_keys=True), collection_path)
            self.assertNotIn(record_id, json.dumps(owner_records, sort_keys=True), collection_path)

        # Importing a calendar and creating a separate calendar collection are
        # both household writes, even though imported events are read-only later.
        ics = "\r\n".join([
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Household Six Scope Test//EN",
            "BEGIN:VEVENT", "UID:foreign-household-import", "SUMMARY:Foreign imported event",
            "DTSTART:20350406T150000Z", "DTEND:20350406T160000Z", "END:VEVENT",
            "END:VCALENDAR", "",
        ])
        import_status, imported = write(foreign, foreign_auth, "/api/calendar/import", {"ics": ics})
        self.assertEqual((import_status, imported["created"]), (201, 1))
        event_range = "/api/calendar?from=2035-04-06&to=2035-04-07"
        _, foreign_events = self.request(foreign, event_range)
        _, owner_events = self.request(owner, event_range)
        self.assertIn("Foreign imported event", json.dumps(foreign_events))
        self.assertNotIn("Foreign imported event", json.dumps(owner_events))

        calendar_status, calendar = write(foreign, foreign_auth, "/api/calendars", {
            "name": "Foreign calendar", "color": "#54768C",
        })
        self.assertEqual(calendar_status, 201)
        assert_foreign_only("/api/calendars", calendar["id"])

        # Routine ordering is household state; a child-profile creation here
        # gives chores and allowance operations a valid foreign beneficiary.
        routine_status, routine_order = write(foreign, foreign_auth, "/api/chores/routines/order", {
            "expectedVersion": 1,
            "order": ["bedtime", "morning", "anytime"],
        }, method="PUT")
        self.assertEqual((routine_status, routine_order["routineOrder"]),
                         (200, ["bedtime", "morning", "anytime"]))
        _, foreign_chores = self.request(foreign, "/api/chores?date=2035-04-06")
        _, owner_chores = self.request(owner, "/api/chores?date=2035-04-06")
        self.assertEqual(foreign_chores["routineOrder"], ["bedtime", "morning", "anytime"])
        self.assertEqual(owner_chores["routineOrder"], ["morning", "anytime", "bedtime"])

        child_password = "A separate synthetic password"
        member_status, child_member = write(foreign, foreign_auth, "/api/members", {
            "displayName": "Foreign child", "username": "foreign-child", "role": "child",
            "password": child_password,
        })
        self.assertEqual(member_status, 201)

        chore_status, chore = write(foreign, foreign_auth, "/api/chores", {
            "title": "Foreign household chore", "start": "2035-04-06", "repeat": "once",
            "routine": "anytime", "assignees": [child_member["id"]], "points": 1,
        })
        self.assertEqual(chore_status, 201)
        chore_path = "/api/chores?date=2035-04-06"
        _, foreign_chores = self.request(foreign, chore_path)
        _, owner_chores = self.request(owner, chore_path)
        self.assertIn("Foreign household chore", json.dumps(foreign_chores))
        self.assertNotIn("Foreign household chore", json.dumps(owner_chores))

        reward_status, reward = write(foreign, foreign_auth, "/api/rewards", {
            "title": "Foreign household reward", "points": 5,
        })
        self.assertEqual(reward_status, 201)
        assert_foreign_only("/api/rewards", reward["id"])

        recipe_status, recipe = write(foreign, foreign_auth, "/api/recipes", {
            "title": "Foreign household recipe", "servings": 2, "instructions": "Mix and bake.",
            "ingredients": [{"name": "Flour", "quantity": "1", "unit": "cup"}],
        })
        self.assertEqual(recipe_status, 201)
        assert_foreign_only("/api/recipes", recipe["id"])

        meal_status, meal = write(foreign, foreign_auth, "/api/meals", {
            "date": "2035-04-06", "slot": "dinner", "recipeId": recipe["id"], "servings": 2,
        })
        self.assertEqual(meal_status, 201)
        assert_foreign_only("/api/meals?date=2035-04-06", meal["id"])

        # Six is default-off; when locally enabled, this request creates a job
        # visible only to its authenticated household. No inference is awaited.
        six_status, six_job = write(foreign, foreign_auth, "/api/six", {
            "kind": "question", "text": "What is on the household schedule?",
        })
        if six_status == 202:
            assert_foreign_only("/api/six", six_job["id"])
        else:
            self.assertEqual(six_status, 404)
            self.assertEqual(write(owner, owner_auth, "/api/six", {
                "kind": "question", "text": "What is on the household schedule?",
            })[0], 404)

        budget_path = "/api/budget?month=2035-04"
        # Caller-supplied tenant IDs must not rebind inserts to the owner's home.
        income_status, income = write(foreign, foreign_auth, "/api/budget/income", {
            "month": "2035-04", "source": "Foreign household income", "amount": "1250.05",
        }, forge_scope=True)
        self.assertEqual(income_status, 201)
        bill_status, bill = write(foreign, foreign_auth, "/api/budget/bills", {
            "title": "Foreign household bill", "category": "Utilities", "amount": "42.10",
            "dueOn": "2035-04-10", "frequency": "monthly",
        }, forge_scope=True)
        self.assertEqual(bill_status, 201)
        expense_status, expense = write(foreign, foreign_auth, "/api/budget/expenses", {
            "date": "2035-04-06", "category": "Utilities", "description": "Foreign household expense",
            "amount": "19.42",
        }, forge_scope=True)
        self.assertEqual(expense_status, 201)
        target_status, target = write(foreign, foreign_auth, "/api/budget/targets", {
            "month": "2035-04", "category": "Utilities", "amount": "100.00",
        }, forge_scope=True)
        self.assertEqual(target_status, 201)
        goal_status, goal = write(foreign, foreign_auth, "/api/budget/goals", {
            "title": "Foreign household savings", "targetAmount": "500.00", "savedAmount": "10.00",
            "targetDate": "2035-12-31",
        }, forge_scope=True)
        self.assertEqual(goal_status, 201)
        _, foreign_budget = self.request(foreign, budget_path)
        _, owner_budget = self.request(owner, budget_path)
        for record in (income, bill, expense, target, goal):
            self.assertIn(record["id"], json.dumps(foreign_budget, sort_keys=True), "foreign budget")
            self.assertNotIn(record["id"], json.dumps(owner_budget, sort_keys=True), "owner budget")

        emergency_status, emergency = write(foreign, foreign_auth, "/api/emergency", {
            "category": "emergency_contact", "title": "Foreign emergency contact",
            "contactName": "Synthetic contact", "phone": "555-0182",
        }, forge_scope=True)
        self.assertEqual(emergency_status, 201)
        assert_foreign_only("/api/emergency", emergency["id"])

        inventory_status, inventory = write(foreign, foreign_auth, "/api/inventory", {
            "title": "Foreign household pantry item", "location": "pantry", "quantity": "2",
            "unit": "cans", "threshold": "0",
        }, forge_scope=True)
        self.assertEqual(inventory_status, 201)
        assert_foreign_only("/api/inventory", inventory["id"])

        announcement_status, announcement = write(foreign, foreign_auth, "/api/announcements", {
            "title": "Foreign household announcement", "details": "Synthetic scope check.",
            "pinned": False, "expiresOn": "2100-12-01", "memberIds": [],
        })
        self.assertEqual(announcement_status, 201)
        ack_status, acknowledgment = write(foreign, foreign_auth,
            f"/api/announcements/{announcement['id']}/ack", {"expectedVersion": announcement["version"]})
        self.assertEqual((ack_status, acknowledgment["acknowledged"]), (200, True))
        assert_foreign_only("/api/announcements", announcement["id"])

        habit_status, habit = write(foreign, foreign_auth, "/api/habits", {
            "title": "Foreign household habit",
        })
        self.assertEqual(habit_status, 201)
        assert_foreign_only("/api/habits", habit["id"])

        allowance_status, allowance = write(foreign, foreign_auth, "/api/allowance", {
            "memberId": child_member["id"], "amount": "5.50", "direction": "credit",
            "note": "Foreign household allowance", "expectedVersion": 1,
        })
        self.assertEqual((allowance_status, allowance["balance"]), (201, 550))
        _, foreign_allowance = self.request(foreign, "/api/allowance")
        _, owner_allowance = self.request(owner, "/api/allowance")
        self.assertEqual(foreign_allowance["wallets"][0]["balance"], 550)
        self.assertIn("Foreign household allowance", json.dumps(foreign_allowance))
        self.assertNotIn("Foreign household allowance", json.dumps(owner_allowance))

        schedule_status, schedule = write(foreign, foreign_auth, "/api/allowance/schedules", {
            "memberId": child_member["id"], "amount": "3.25", "note": "Foreign scheduled allowance",
            "recurrence": "weekly", "startDate": "2035-04-06",
        })
        self.assertEqual(schedule_status, 201)
        assert_foreign_only("/api/allowance", schedule["id"])

    def test_foreign_household_cannot_mutate_recurring_calendar_objects(self):
        import sqlite3

        from app.server import pw_hash

        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A separate synthetic password"
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("INSERT INTO households(id,name,timezone) VALUES('separate','Separate','UTC')")
            connection.execute("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('second','separate','second',?,'Second','owner')""", (pw_hash(password),))
        foreign_auth = self.request(foreign, "/api/login", {"username": "second", "password": password})[1]

        series_status, series = self.request(owner, "/api/calendar", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Private practice",
            "start": "2035-04-06T09:00", "end": "2035-04-06T10:00", "timezone": "America/Chicago",
            "rule": "FREQ=WEEKLY;COUNT=4", "exceptions": [],
        })
        self.assertEqual(series_status, 201)
        series_url = f"/api/calendar/{series['id']}"
        override_status, override = self.request(owner, series_url, {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "scope": "occurrence",
            "occurrenceDate": "2035-04-13", "expectedVersion": series["version"],
            "title": "Owner occurrence edit", "start": "2035-04-13T10:00",
            "end": "2035-04-13T11:00", "timezone": "America/Chicago", "allDay": False,
            "repeat": "", "exceptions": [],
        }, method="PUT")
        self.assertEqual(override_status, 200)
        owner_before = self.request(owner, "/api/calendar?from=2035-04-06&to=2035-05-01")[1]["events"]
        series_version = next(item["version"] for item in owner_before if item["id"] == series["id"])
        edit_ids = [str(uuid.uuid4()) for _ in range(6)]
        occurrence_edit = {
            "scope": "occurrence", "occurrenceDate": "2035-04-13", "expectedVersion": series_version,
            "title": "Foreign occurrence edit", "start": "2035-04-13T11:00", "end": "2035-04-13T12:00",
            "timezone": "America/Chicago", "allDay": False, "repeat": "", "exceptions": [],
        }
        future_edit = {
            "scope": "future", "occurrenceDate": "2035-04-20", "expectedVersion": series_version,
            "title": "Foreign future edit", "start": "2035-04-20T11:00", "end": "2035-04-20T12:00",
            "timezone": "America/Chicago", "allDay": False, "repeat": "",
            "rule": "FREQ=WEEKLY;COUNT=4", "exceptions": [],
        }
        series_edit = {
            "scope": "series", "expectedVersion": series_version, "title": "Foreign whole-series edit",
            "start": "2035-04-06T11:00", "end": "2035-04-06T12:00", "timezone": "America/Chicago",
            "allDay": False, "repeat": "", "rule": "FREQ=WEEKLY;COUNT=4", "exceptions": ["2035-04-13"],
        }
        override_edit = {
            "expectedVersion": override["version"], "title": "Foreign override edit",
            "start": "2035-04-13T12:00", "end": "2035-04-13T13:00", "timezone": "America/Chicago",
            "allDay": False,
        }
        foreign_mutations = (
            (series_url, "PUT", occurrence_edit),
            (series_url, "PUT", future_edit),
            (series_url, "PUT", series_edit),
            (series_url, "DELETE", {"expectedVersion": series_version}),
            (f"/api/calendar/{override['id']}", "PUT", override_edit),
            (f"/api/calendar/{override['id']}", "DELETE", {"expectedVersion": override["version"]}),
        )
        for mutation_id, (path, method, payload) in zip(edit_ids, foreign_mutations):
            status, _ = self.request(foreign, path, {
                **payload, "csrf": foreign_auth["csrf"], "mutationId": mutation_id,
            }, method=method)
            self.assertEqual(status, 404)

        event_range = "/api/calendar?from=2035-04-06&to=2035-05-01"
        self.assertEqual(self.request(foreign, event_range)[1]["events"], [])
        owner_events = self.request(owner, event_range)[1]["events"]
        self.assertEqual([(item["id"], item["title"], item["version"]) for item in owner_events], [
            (series["id"], "Private practice", series_version),
            (override["id"], "Owner occurrence edit", override["version"]),
            (series["id"], "Private practice", series_version),
            (series["id"], "Private practice", series_version),
        ])
        with sqlite3.connect(self.database_path) as connection:
            saved_series = connection.execute("""SELECT e.recurrence_rule,e.exceptions,i.version,i.deleted_at
                FROM calendar_events e JOIN items i ON i.id=e.item_id AND i.household_id=e.household_id
                WHERE e.household_id=? AND e.item_id=?""",
                (owner_auth["user"]["householdId"], series["id"]),
            ).fetchone()
            overrides = connection.execute("""SELECT COUNT(*) FROM calendar_occurrence_overrides
                WHERE household_id=? AND series_item_id=?""",
                (owner_auth["user"]["householdId"], series["id"]),
            ).fetchone()[0]
            override_link = connection.execute("""SELECT household_id,series_item_id,occurrence_date
                FROM calendar_occurrence_overrides WHERE override_item_id=?""", (override["id"],)).fetchone()
            foreign_receipts = connection.execute("""SELECT COUNT(*) FROM mutation_receipts
                WHERE household_id=? AND mutation_id IN (?,?,?,?,?,?)""",
                (foreign_auth["user"]["householdId"], *edit_ids),
            ).fetchone()[0]
            foreign_items = connection.execute("""SELECT COUNT(*) FROM items i
                JOIN calendar_events e ON e.item_id=i.id AND e.household_id=i.household_id
                WHERE i.household_id=? AND i.deleted_at IS NULL""",
                (foreign_auth["user"]["householdId"],),
            ).fetchone()[0]
        self.assertEqual(saved_series, ("FREQ=WEEKLY;COUNT=4", '["2035-04-13"]', series_version, None))
        self.assertEqual(override_link, (owner_auth["user"]["householdId"], series["id"], "2035-04-13"))
        self.assertEqual((overrides, foreign_receipts, foreign_items), (1, 0, 0))

    def test_cross_household_specialized_collections_and_aggregates_are_scoped(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)

        def owner_write(path, fields, method="POST"):
            return self.request(owner, path, {
                **fields, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            }, method=method)

        today = date.today().isoformat()
        month = today[:7]
        event_day = date.today() + timedelta(days=2)
        calendar_status, calendar = owner_write("/api/calendars", {
            "name": "FirstHouseholdCalendarSentinel", "color": "#54768C",
        })
        self.assertEqual(calendar_status, 201)
        event_status, event = owner_write("/api/calendar", {
            "title": "FirstHouseholdEventSentinel", "start": event_day.isoformat(),
            "end": (event_day + timedelta(days=1)).isoformat(), "allDay": True,
            "timezone": "America/Chicago", "assignedTo": "", "calendarId": calendar["id"],
        })
        self.assertEqual(event_status, 201)

        month_status, income = owner_write("/api/budget/income", {
            "month": month, "source": "FirstHouseholdIncomeSentinel", "amount": "1200.01",
        })
        self.assertEqual(month_status, 201)
        expense_status, expense = owner_write("/api/budget/expenses", {
            "date": today, "category": "Private category", "description": "FirstHouseholdExpenseSentinel",
            "amount": "31.27",
        })
        self.assertEqual(expense_status, 201)

        schedule_status, schedule = owner_write("/api/maintenance", {
            "title": "FirstHouseholdMaintenanceSentinel", "category": "hvac", "dueOn": today,
            "frequency": "once",
        })
        self.assertEqual(schedule_status, 201)
        completed_status, completed = owner_write(f"/api/maintenance/{schedule['id']}/complete", {
            "expectedVersion": schedule["version"], "performedOn": today, "costCents": 725,
        })
        self.assertEqual(completed_status, 200)

        vehicle_status, vehicle = owner_write("/api/vehicles", {
            "make": "Toyota", "model": "Prius", "year": 2022, "fuel": "hybrid", "odometer": 28000,
        })
        self.assertEqual(vehicle_status, 201)
        service_status, service = owner_write("/api/vehicles/services", {
            "vehicleId": vehicle["id"], "serviceType": "FirstHouseholdServiceSentinel",
            "performedOn": today, "odometer": 28000, "costCents": 4600,
        })
        self.assertEqual(service_status, 201)

        devotional_status, devotional = owner_write("/api/devotional", {
            "title": "FirstHouseholdDevotionalSentinel", "scriptureReference": "Psalm 23:1",
            "content": "Household-provided reading notes.", "visibility": "family",
        })
        self.assertEqual(devotional_status, 201)
        invitation_status, invitation = self.request(owner, "/api/invitations", {
            "csrf": owner_auth["csrf"], "role": "adult",
        })
        self.assertEqual(invitation_status, 201)
        from app import database, notifications
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo

        due = datetime.now(ZoneInfo("America/Chicago")).replace(
            hour=12, minute=0, second=0, microsecond=0) - timedelta(days=1)
        notification_status, reminder = owner_write("/api/reminders", {
            "title": "FirstHouseholdNotificationSentinel", "category": "routine",
            "dueAt": due.isoformat(), "memberIds": [owner_auth["user"]["id"]],
        })
        self.assertEqual(notification_status, 201)
        notifications.process_due(database.engine(self.database_path), now=due.astimezone(timezone.utc) + timedelta(seconds=1))
        pin_status, _ = self.request(owner, "/api/parent-pin", {
            "csrf": owner_auth["csrf"], "pin": "539182",
        }, method="PUT")
        self.assertEqual(pin_status, 200)
        display_status, display_preferences = owner_write("/api/dashboard/display-preferences", {
            "expectedVersion": 0, "enabledWidgets": ["chores"], "showClock": True,
            "showCalendar": False, "screensaverEnabled": True, "displayStart": "06:00",
            "displayEnd": "22:00", "quietStart": "22:00", "quietEnd": "06:00",
        }, method="PUT")
        self.assertEqual(display_status, 200)

        foreign_calendar_status, foreign_calendars = self.request(foreign, "/api/calendars")
        self.assertEqual(foreign_calendar_status, 200)
        self.assertEqual([entry["name"] for entry in foreign_calendars["calendars"]], ["Family"])
        self.assertNotIn(calendar["id"], json.dumps(foreign_calendars))
        foreign_events = self.request(foreign,
            f"/api/calendar?from={event_day.isoformat()}&to={(event_day + timedelta(days=1)).isoformat()}")[1]
        self.assertEqual(foreign_events["events"], [])
        self.assertNotIn(event["id"], json.dumps(foreign_events))
        self.assertNotIn("FirstHouseholdEventSentinel", json.dumps(self.request(foreign, "/api/items?kind=event")[1]))
        export_request = urllib.request.Request(self.base + "/api/calendar/export")
        with foreign.open(export_request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("no-store", response.headers.get("Cache-Control", ""))
            foreign_ics = response.read().decode("utf-8")
        self.assertNotIn("FirstHouseholdEventSentinel", foreign_ics)
        self.assertNotIn("FirstHouseholdCalendarSentinel", foreign_ics)

        foreign_budget = self.request(foreign, f"/api/budget?month={month}")[1]
        self.assertEqual((foreign_budget["summary"]["incomeCents"], foreign_budget["summary"]["expenseCents"]),
                         (0, 0))
        foreign_report = self.request(foreign,
            f"/api/budget/report?startMonth={month}&endMonth={month}")[1]
        self.assertEqual(foreign_report["totals"]["incomeCents"], 0)
        self.assertEqual(foreign_report["totals"]["expenseCents"], 0)
        self.assertEqual(foreign_report["categories"], [])
        export_request = urllib.request.Request(
            self.base + f"/api/budget/export?startMonth={month}&endMonth={month}")
        with foreign.open(export_request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("no-store", response.headers.get("Cache-Control", ""))
            foreign_csv = response.read().decode("utf-8")
        self.assertNotIn(income["id"], foreign_csv)
        self.assertNotIn(expense["id"], foreign_csv)
        self.assertNotIn("FirstHouseholdIncomeSentinel", foreign_csv)
        self.assertNotIn("FirstHouseholdExpenseSentinel", foreign_csv)

        foreign_maintenance = self.request(foreign,
            f"/api/maintenance/history?date_from={today}&date_to={today}")[1]
        self.assertEqual(foreign_maintenance["entries"], [])
        self.assertNotIn(completed["id"], json.dumps(foreign_maintenance))
        foreign_vehicles = self.request(foreign,
            f"/api/vehicles/history?date_from={today}&date_to={today}")[1]
        self.assertEqual(foreign_vehicles["entries"], [])
        self.assertNotIn(service["id"], json.dumps(foreign_vehicles))

        foreign_devotional = self.request(foreign, "/api/devotional")[1]
        for collection in ("devotionals", "plans", "prayers", "notes"):
            self.assertEqual(foreign_devotional[collection], [])
        self.assertNotIn(devotional["id"], json.dumps(foreign_devotional))
        owner_inbox = self.request(owner, "/api/notifications")[1]
        foreign_inbox = self.request(foreign, "/api/notifications")[1]
        self.assertTrue(any(entry["title"] == "FirstHouseholdNotificationSentinel"
                            for entry in owner_inbox["notifications"]))
        self.assertEqual(foreign_inbox["notifications"], [])
        self.assertEqual(foreign_inbox["reminders"], [])
        self.assertNotIn(reminder["id"], json.dumps(foreign_inbox))
        self.assertEqual(self.request(foreign, "/api/invitations")[1]["invitations"], [])
        self.assertFalse(self.request(foreign, "/api/parent-pin/status")[1]["configured"])
        self.assertTrue(self.request(owner, "/api/parent-pin/status")[1]["configured"])
        foreign_display_preferences = self.request(foreign, "/api/dashboard/display-preferences")[1]
        self.assertEqual(foreign_display_preferences["enabledWidgets"],
                         ["appointments", "chores", "meals", "announcements", "photos"])
        self.assertIsNone(foreign_display_preferences["quietStart"])
        self.assertNotEqual(foreign_display_preferences, display_preferences)

        first_user = self.request(owner, "/api/me")[1]["user"]
        foreign_user = self.request(foreign, "/api/me")[1]["user"]
        self.assertNotEqual(first_user["id"], foreign_user["id"])
        foreign_members = self.request(foreign, "/api/members")[1]["members"]
        self.assertEqual([member["id"] for member in foreign_members], [foreign_user["id"]])
        first_session_ids = {session["id"] for session in self.request(owner, "/api/sessions")[1]["sessions"]}
        foreign_session_ids = {session["id"] for session in self.request(foreign, "/api/sessions")[1]["sessions"]}
        self.assertTrue(first_session_ids)
        self.assertTrue(foreign_session_ids)
        self.assertFalse(first_session_ids & foreign_session_ids)

    def test_cross_household_planner_collection_reads_hide_all_foreign_records(self):
        from app.server import pw_hash

        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable foreign-household password"
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("INSERT INTO households(id,name,timezone) VALUES('foreign-home','Foreign Home','UTC')")
            connection.execute("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('foreign-owner','foreign-home','foreign-owner',?,'Foreign Owner','owner')""", (pw_hash(password),))
        _, foreign_auth = self.request(foreign, "/api/login", {"username": "foreign-owner", "password": password})

        def owner_write(path, fields):
            return self.request(owner, path, {
                **fields, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            })

        date_value = "2035-04-06"
        _, child = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Planner Child", "username": "planner-child",
            "role": "child", "password": "A disposable child password",
        })
        ledger_status, ledger_balance = owner_write("/api/allowance", {
            "memberId": child["id"], "amount": "7.25", "direction": "credit",
            "note": "FirstHomeAllowanceLedgerSentinel", "expectedVersion": 1,
        })
        self.assertEqual(ledger_status, 201)
        self.assertEqual(ledger_balance["balance"], 725)
        status, chore = owner_write("/api/chores", {
            "title": "FirstHomeChoreSentinel", "start": date_value, "repeat": "once",
            "routine": "anytime", "assignees": [child["id"]], "points": 1,
        })
        self.assertEqual(status, 201)
        status, reward = owner_write("/api/rewards", {"title": "FirstHomeRewardSentinel", "points": 5})
        self.assertEqual(status, 201)
        status, recipe = owner_write("/api/recipes", {
            "title": "FirstHomeRecipeSentinel", "servings": 2, "instructions": "Mix and bake.",
            "ingredients": [{"name": "Flour", "quantity": "1", "unit": "cup"}],
        })
        self.assertEqual(status, 201)
        status, meal = owner_write("/api/meals", {
            "date": date_value, "slot": "dinner", "recipeId": recipe["id"], "servings": 2,
        })
        self.assertEqual(status, 201)
        status, habit = owner_write("/api/habits", {"title": "FirstHomeHabitSentinel"})
        self.assertEqual(status, 201)
        status, announcement = owner_write("/api/announcements", {
            "title": "FirstHomeAnnouncementSentinel", "details": "Private to the first home.",
            "pinned": False, "expiresOn": "2100-12-01", "memberIds": [],
        })
        self.assertEqual(status, 201)
        status, schedule = owner_write("/api/allowance/schedules", {
            "memberId": child["id"], "amount": "5.00", "note": "FirstHomeAllowanceSentinel",
            "recurrence": "weekly", "startDate": date_value,
        })
        self.assertEqual(status, 201)

        sentinels = {
            "FirstHomeChoreSentinel", "FirstHomeRewardSentinel", "FirstHomeRecipeSentinel",
            "FirstHomeHabitSentinel", "FirstHomeAnnouncementSentinel", "FirstHomeAllowanceSentinel",
            "FirstHomeAllowanceLedgerSentinel",
        }
        planner_reads = (
            f"/api/chores?date={date_value}",
            f"/api/chores/history?date_from={date_value}&date_to={date_value}",
            "/api/rewards", "/api/recipes", f"/api/meals?date={date_value}",
            "/api/habits", "/api/allowance", "/api/announcements",
            "/api/items?kind=task", "/api/items?kind=meal", "/api/items?kind=recipe",
            "/api/items?kind=reward", "/api/items?kind=announcement", "/api/dashboard", "/api/summary",
        )
        for path in planner_reads:
            with self.subTest(path=path):
                status, payload = self.request(foreign, path)
                self.assertEqual(status, 200)
                serialized = json.dumps(payload, sort_keys=True)
                for sentinel in sentinels:
                    self.assertNotIn(sentinel, serialized)
                self.assertNotIn(child["id"], serialized)
                self.assertNotIn(chore["id"], serialized)
                self.assertNotIn(reward["id"], serialized)
                self.assertNotIn(recipe["id"], serialized)
                self.assertNotIn(meal["id"], serialized)
                self.assertNotIn(habit["id"], serialized)
                self.assertNotIn(announcement["id"], serialized)
                self.assertNotIn(schedule["id"], serialized)

        foreign_allowance = self.request(foreign, "/api/allowance")[1]
        self.assertEqual(foreign_allowance["entries"], [])
        self.assertEqual([wallet["id"] for wallet in foreign_allowance["wallets"]],
                         [foreign_auth["user"]["id"]])
        owner_allowance = self.request(owner, "/api/allowance")[1]
        self.assertEqual([(entry["note"], entry["amount_cents"]) for entry in owner_allowance["entries"]],
                         [("FirstHomeAllowanceLedgerSentinel", 725)])

        owner_records = (
            (f"/api/chores?date={date_value}", chore["id"]),
            ("/api/rewards", reward["id"]), ("/api/recipes", recipe["id"]),
            (f"/api/meals?date={date_value}", meal["id"]), ("/api/habits", habit["id"]),
            ("/api/announcements", announcement["id"]), ("/api/allowance", schedule["id"]),
        )
        owner_snapshots = {}
        for path, _record_id in owner_records:
            status, payload = self.request(owner, path)
            self.assertEqual(status, 200)
            owner_snapshots.setdefault(path, json.dumps(payload, sort_keys=True))

        rejected_mutations = []

        def assert_foreign_mutation_denied(path, version, method):
            mutation_id = str(uuid.uuid4())
            status, _ = self.request(foreign, path, {
                "csrf": foreign_auth["csrf"], "mutationId": mutation_id,
                "expectedVersion": version,
            }, method=method)
            self.assertEqual(status, 404, f"foreign {method} was not hidden: {path}")
            rejected_mutations.append(mutation_id)

        foreign_updates = (
            (f"/api/chores/{chore['id']}", chore["version"]),
            (f"/api/rewards/{reward['id']}", reward["version"]),
            (f"/api/recipes/{recipe['id']}", recipe["version"]),
            (f"/api/meals/{meal['id']}", meal["version"]),
            (f"/api/habits/{habit['id']}", habit["version"]),
            (f"/api/announcements/{announcement['id']}", announcement["version"]),
        )
        for path, version in foreign_updates:
            with self.subTest(path=path, method="PUT"):
                assert_foreign_mutation_denied(path, version, "PUT")

        foreign_deletes = (
            (f"/api/chores/{chore['id']}", chore["version"]),
            (f"/api/rewards/{reward['id']}", reward["version"]),
            (f"/api/recipes/{recipe['id']}", recipe["version"]),
            (f"/api/meals/{meal['id']}", meal["version"]),
            (f"/api/habits/{habit['id']}", habit["version"]),
            (f"/api/announcements/{announcement['id']}", announcement["version"]),
            (f"/api/allowance/schedules/{schedule['id']}", schedule["version"]),
        )
        for path, version in foreign_deletes:
            with self.subTest(path=path, method="DELETE"):
                assert_foreign_mutation_denied(path, version, "DELETE")

        with sqlite3.connect(self.database_path) as connection:
            placeholders = ",".join("?" for _ in rejected_mutations)
            receipts = connection.execute(
                f"SELECT mutation_id FROM mutation_receipts WHERE mutation_id IN ({placeholders})",
                rejected_mutations,
            ).fetchall()
        self.assertEqual(receipts, [], "denied foreign writes must not leave mutation receipts")

        for path, record_id in owner_records:
            with self.subTest(owner_path=path):
                status, payload = self.request(owner, path)
                self.assertEqual(status, 200)
                self.assertIn(record_id, json.dumps(payload, sort_keys=True))
                self.assertEqual(json.dumps(payload, sort_keys=True), owner_snapshots[path],
                                 "foreign writes must leave the owner's full collection unchanged")

    def test_cross_household_shared_item_projections_cover_every_kind(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        self.setup_foreign_owner(foreign)

        def write(path, fields):
            return self.request(owner, path, {
                **fields, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            })

        records = {}
        for kind in ("event", "task", "shopping", "meal", "inventory", "recipe", "reward"):
            title = f"Projection {kind} private sentinel"
            status, record = write("/api/items", {"kind": kind, "title": title})
            self.assertEqual(status, 201, kind)
            records[kind] = (record["id"], title)

        title = "Projection announcement private sentinel"
        status, announcement = write("/api/announcements", {
            "title": title, "details": "Only the owner household can read this.",
            "pinned": False, "expiresOn": "2100-12-01", "memberIds": [],
        })
        self.assertEqual(status, 201)
        records["announcement"] = (announcement["id"], title)

        self.assertEqual(set(records), {
            "event", "task", "shopping", "meal", "inventory", "recipe", "announcement", "reward",
        })
        for kind, (record_id, title) in records.items():
            path = f"/api/items?kind={kind}"
            with self.subTest(kind=kind):
                owner_status, owner_payload = self.request(owner, path)
                foreign_status, foreign_payload = self.request(foreign, path)
                self.assertEqual(owner_status, 200)
                self.assertEqual(foreign_status, 200)
                owner_json = json.dumps(owner_payload, sort_keys=True)
                foreign_json = json.dumps(foreign_payload, sort_keys=True)
                self.assertIn(record_id, owner_json)
                self.assertIn(title, owner_json)
                self.assertNotIn(record_id, foreign_json)
                self.assertNotIn(title, foreign_json)

    def test_foreign_household_cannot_toggle_or_complete_chore_checklist_occurrence(self):
        owner, child, foreign = self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        password = "A disposable checklist child password"
        status, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Checklist Child", "username": "checklist-child",
            "role": "child", "password": password,
        })
        self.assertEqual(status, 201)
        child_auth = self.request(child, "/api/login", {
            "username": "checklist-child", "password": password,
        })[1]
        from datetime import datetime
        from zoneinfo import ZoneInfo

        today = datetime.now(ZoneInfo(owner_auth["user"]["timezone"])).date().isoformat()
        status, chore = self.request(owner, "/api/chores", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Private checklist sentinel", "start": today, "repeat": "daily",
            "routine": "anytime", "assignees": [member["id"]], "points": 1,
            "checklist": ["Private step sentinel"],
        })
        self.assertEqual(status, 201)
        status, board = self.request(child, f"/api/chores?date={today}")
        self.assertEqual(status, 200)
        occurrence = next(item for item in board["scheduled"] if item["choreId"] == chore["id"])
        step = occurrence["checklist"][0]

        foreign_toggle = {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()), "date": today,
            "assignedTo": member["id"], "stepId": step["id"], "checked": True,
            "expectedVersion": step["version"], "expectedScheduleVersion": chore["version"],
        }
        self.assertEqual(self.request(foreign, f"/api/chores/{chore['id']}/steps/toggle",
                                      foreign_toggle)[0], 404)
        self.assertEqual(self.request(foreign, f"/api/chores/{chore['id']}/complete", {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()), "date": today,
            "assignedTo": member["id"], "expectedVersion": chore["version"],
        })[0], 404)
        foreign_board = self.request(foreign, f"/api/chores?date={today}")[1]
        self.assertNotIn("Private checklist sentinel", json.dumps(foreign_board))
        self.assertNotIn("Private step sentinel", json.dumps(foreign_board))

        owner_toggle = {**foreign_toggle, "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4())}
        status, updated_step = self.request(child, f"/api/chores/{chore['id']}/steps/toggle", owner_toggle)
        self.assertEqual((status, updated_step["checked"]), (200, True))
        with sqlite3.connect(self.database_path) as connection:
            stored = connection.execute("""SELECT household_id,checked FROM chore_checklist_progress
                WHERE occurrence_id=? AND step_id=?""", (occurrence["id"], step["id"])).fetchone()
        self.assertEqual(stored, (owner_auth["user"]["householdId"], 1))

    def test_nested_records_inherit_authenticated_household_scope(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        owner_household = owner_auth["user"]["householdId"]
        foreign_household = foreign_auth["user"]["householdId"]
        self.assertNotEqual(owner_household, foreign_household)
        future_date = "2035-04-06"

        status, recipe = self.request(owner, "/api/recipes", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Nested scope recipe", "servings": 2, "instructions": "Mix and bake.",
            "ingredients": [{"name": "Flour", "quantity": "1", "unit": "cup",
                             "householdId": foreign_household, "household_id": foreign_household}],
            "tags": ["nested-scope"],
        })
        self.assertEqual(status, 201)

        status, chore = self.request(owner, "/api/chores", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Nested scope chore", "start": future_date, "repeat": "once",
            "routine": "anytime", "assignees": [owner_auth["user"]["id"]], "points": 1,
            "checklist": ["First nested step", "Second nested step"],
        })
        self.assertEqual(status, 201)

        status, meal = self.request(owner, "/api/meals", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "date": future_date, "slot": "dinner", "recipeId": recipe["id"], "servings": 2,
        })
        self.assertEqual(status, 201)
        status, grocery_sync = self.request(owner, "/api/meals/groceries", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "date": future_date, "listId": "default",
        })
        self.assertEqual((status, grocery_sync), (200, {"created": 1, "updated": 0, "removed": 0}))
        week_start = (date.fromisoformat(future_date) - timedelta(days=date.fromisoformat(future_date).weekday())).isoformat()

        status, plan = self.request(owner, "/api/devotional/plans", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Nested scope plan", "startOn": future_date, "visibility": "family",
            "days": [{"scriptureReference": "Psalm 1", "content": "First day."},
                     {"scriptureReference": "Psalm 2", "content": "Second day."}],
        })
        self.assertEqual(status, 201)

        maintenance_fields = {
            "title": "Nested scope maintenance", "assetTitle": "Nested scope asset",
            "category": "hvac", "dueOn": future_date, "frequency": "once",
        }
        status, maintenance = self.request(owner, "/api/maintenance", {
            **maintenance_fields, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "householdId": foreign_household, "household_id": foreign_household,
        })
        if status == 422:
            status, maintenance = self.request(owner, "/api/maintenance", {
                **maintenance_fields, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            })
        self.assertEqual(status, 201)

        nested_records = (
            ("recipe_ingredients", "recipe_id", recipe["id"], 1),
            ("recipe_tags", "recipe_id", recipe["id"], 1),
            ("chore_assignments", "chore_id", chore["id"], 1),
            ("chore_checklist_steps", "chore_id", chore["id"], 2),
            ("reading_plan_days", "plan_id", plan["id"], 2),
            ("maintenance_assets", "id", maintenance["assetId"], 1),
        )
        with sqlite3.connect(self.database_path) as connection:
            for table, owner_column, parent_id, expected_count in nested_records:
                with self.subTest(table=table):
                    rows = connection.execute(
                        f"SELECT household_id FROM {table} WHERE {owner_column}=?", (parent_id,)
                    ).fetchall()
                    self.assertEqual(len(rows), expected_count)
                    self.assertEqual({row[0] for row in rows}, {owner_household})
            grocery_sources = connection.execute("""SELECT source.household_id,item.household_id
                FROM grocery_sources source JOIN items item
                  ON item.id=source.item_id AND item.household_id=source.household_id
                WHERE source.list_key='default' AND source.week_start=?""", (week_start,)).fetchall()
            self.assertEqual(grocery_sources, [(owner_household, owner_household)])

    def test_untrusted_household_fields_never_choose_insert_scope(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        foreign_household = foreign_auth["user"]["householdId"]

        def write(path, values, method="POST", scope_field="householdId"):
            request_id = str(uuid.uuid4())
            spoofed = self.request(owner, path, {
                **values, scope_field: foreign_household,
                "csrf": owner_auth["csrf"], "mutationId": request_id,
            }, method=method)
            if spoofed[0] == 422:
                with sqlite3.connect(self.database_path) as connection:
                    receipt = connection.execute(
                        "SELECT 1 FROM mutation_receipts WHERE household_id=? AND mutation_id=?",
                        (owner_auth["user"]["householdId"], request_id),
                    ).fetchone()
                self.assertIsNone(receipt, "a rejected tenant override must not leave a mutation receipt")
                return self.request(owner, path, {
                    **values, "csrf": owner_auth["csrf"], "mutationId": request_id,
                }, method=method)
            return spoofed

        checks = []
        future_date = "2035-04-06"
        status, member = write("/api/members", {
            "displayName": "Scope child", "username": "scope-child", "role": "child",
            "password": "A disposable child password",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/members", member["id"]))

        status, snake_member = write("/api/members", {
            "displayName": "Scope snake child", "username": "scope-snake-child", "role": "child",
            "password": "A disposable child password",
        }, scope_field="household_id")
        self.assertEqual(status, 201)
        checks.append(("/api/members", snake_member["id"]))

        status, task = write("/api/items", {"kind": "task", "title": "Scope task"})
        self.assertEqual(status, 201)
        checks.append(("/api/items?kind=task", task["id"]))

        snake_mutation_id = str(uuid.uuid4())
        snake_status, snake_task = self.request(owner, "/api/items", {
            "kind": "task", "title": "Scope snake-case task", "household_id": foreign_household,
            "csrf": owner_auth["csrf"], "mutationId": snake_mutation_id,
        })
        if snake_status == 422:
            with sqlite3.connect(self.database_path) as connection:
                snake_rows = connection.execute(
                    "SELECT id FROM items WHERE title='Scope snake-case task'",
                ).fetchall()
            self.assertEqual(snake_rows, [], "rejected tenant override must not create a record")
            snake_status, snake_task = self.request(owner, "/api/items", {
                "kind": "task", "title": "Scope snake-case task", "csrf": owner_auth["csrf"],
                "mutationId": str(uuid.uuid4()),
            })
        self.assertEqual(snake_status, 201)
        checks.append(("/api/items?kind=task", snake_task["id"]))

        status, chore = write("/api/chores", {
            "title": "Scope chore", "start": future_date, "repeat": "once", "routine": "anytime",
            "assignees": [member["id"]], "points": 1,
        })
        self.assertEqual(status, 201)
        checks.append((f"/api/chores?date={future_date}", chore["id"]))

        status, reward = write("/api/rewards", {"title": "Scope reward", "points": 5})
        self.assertEqual(status, 201)
        checks.append(("/api/rewards", reward["id"]))

        status, recipe = write("/api/recipes", {
            "title": "Scope recipe", "servings": 2, "instructions": "Mix and bake.",
            "ingredients": [{"name": "Flour", "quantity": "1", "unit": "cup"}],
        })
        self.assertEqual(status, 201)
        checks.append(("/api/recipes", recipe["id"]))

        status, meal = write("/api/meals", {
            "date": future_date, "slot": "dinner", "recipeId": recipe["id"], "servings": 2,
        })
        self.assertEqual(status, 201)
        checks.append((f"/api/meals?date={future_date}", meal["id"]))

        status, habit = write("/api/habits", {"title": "Scope habit"})
        self.assertEqual(status, 201)
        checks.append(("/api/habits", habit["id"]))

        status, announcement = write("/api/announcements", {
            "title": "Scope announcement", "details": "Synthetic", "pinned": False,
            "expiresOn": "2100-12-01", "memberIds": [],
        })
        self.assertEqual(status, 201)
        checks.append(("/api/announcements", announcement["id"]))

        status, inventory = write("/api/inventory", {
            "title": "Scope inventory", "location": "pantry", "quantity": "2",
            "unit": "cans", "threshold": "0",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/inventory", inventory["id"]))

        status, schedule = write("/api/maintenance", {
            "title": "Scope maintenance", "category": "hvac", "dueOn": future_date, "frequency": "once",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/maintenance", schedule["id"]))

        status, snake_maintenance = write("/api/maintenance", {
            "title": "Scope snake maintenance", "category": "hvac", "dueOn": future_date,
            "frequency": "once",
        }, scope_field="household_id")
        self.assertEqual(status, 201)
        checks.append(("/api/maintenance", snake_maintenance["id"]))

        status, vehicle = write("/api/vehicles", {
            "make": "Toyota", "model": "Prius", "year": 2022, "fuel": "hybrid", "odometer": 28000,
        })
        self.assertEqual(status, 201)
        checks.append(("/api/vehicles", vehicle["id"]))

        status, service = write("/api/vehicles/services", {
            "vehicleId": vehicle["id"], "serviceType": "Scope service", "performedOn": future_date,
            "odometer": 28000, "costCents": 4600,
        })
        self.assertEqual(status, 201)
        checks.append((f"/api/vehicles/history?date_from={future_date}&date_to={future_date}", service["id"]))

        status, income = write("/api/budget/income", {
            "month": "2035-04", "source": "Scope income", "amount": "1200.01",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/budget?month=2035-04", income["id"]))

        status, expense = write("/api/budget/expenses", {
            "date": future_date, "category": "Utilities", "description": "Scope expense", "amount": "31.27",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/budget?month=2035-04", expense["id"]))

        status, snake_expense = write("/api/budget/expenses", {
            "date": future_date, "category": "Utilities", "description": "Scope snake expense",
            "amount": "19.42",
        }, scope_field="household_id")
        self.assertEqual(status, 201)
        checks.append(("/api/budget?month=2035-04", snake_expense["id"]))

        status, devotional = write("/api/devotional", {
            "title": "Scope devotional", "scriptureReference": "Psalm 23:1",
            "content": "Household-provided text.", "visibility": "family",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/devotional", devotional["id"]))

        status, emergency = write("/api/emergency", {
            "category": "emergency_contact", "title": "Scope contact", "contactName": "Synthetic contact",
            "phone": "555-0182",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/emergency", emergency["id"]))

        invitation_body = {
            "csrf": owner_auth["csrf"], "role": "adult", "householdId": foreign_household,
        }
        status, invitation = self.request(owner, "/api/invitations", invitation_body)
        if status == 422:
            status, invitation = self.request(owner, "/api/invitations", {
                "csrf": owner_auth["csrf"], "role": "adult",
            })
        self.assertEqual(status, 201)
        checks.append(("/api/invitations", invitation["id"]))

        with sqlite3.connect(self.database_path) as connection:
            invitation_count = connection.execute(
                "SELECT COUNT(*) FROM household_invitations WHERE household_id=?",
                (owner_auth["user"]["householdId"],),
            ).fetchone()[0]
        snake_invitation_status, snake_invitation = self.request(owner, "/api/invitations", {
            "csrf": owner_auth["csrf"], "role": "adult", "household_id": foreign_household,
        })
        if snake_invitation_status == 422:
            with sqlite3.connect(self.database_path) as connection:
                self.assertEqual(connection.execute(
                    "SELECT COUNT(*) FROM household_invitations WHERE household_id=?",
                    (owner_auth["user"]["householdId"],),
                ).fetchone()[0], invitation_count, "a rejected tenant override must not create an invitation")
            snake_invitation_status, snake_invitation = self.request(owner, "/api/invitations", {
                "csrf": owner_auth["csrf"], "role": "adult",
            })
        self.assertEqual(snake_invitation_status, 201)
        checks.append(("/api/invitations", snake_invitation["id"]))

        status, reminder = write("/api/reminders", {
            "title": "Scope reminder", "category": "routine", "dueAt": "2035-04-06T09:00:00-05:00",
            "memberIds": [owner_auth["user"]["id"]],
        })
        self.assertEqual(status, 201)
        checks.append(("/api/notifications", reminder["id"]))

        status, grocery_list = write("/api/shopping/lists", {"name": "Scope list"})
        self.assertEqual(status, 201)
        checks.append(("/api/shopping", grocery_list["id"]))

        status, snake_list = write("/api/shopping/lists", {
            "name": "Scope snake list",
        }, scope_field="household_id")
        self.assertEqual(status, 201)
        checks.append(("/api/shopping", snake_list["id"]))

        status, grocery_item = write(f"/api/shopping/lists/{grocery_list['id']}/items", {
            "title": "Scope grocery", "quantity": "1 box", "category": "Pantry",
        })
        self.assertEqual(status, 201)
        checks.append((f"/api/shopping?list={grocery_list['id']}", grocery_item["id"]))

        status, calendar = write("/api/calendars", {"name": "Scope calendar", "color": "#54768C"})
        self.assertEqual(status, 201)
        checks.append(("/api/calendars", calendar["id"]))

        event_end = (date.fromisoformat(future_date) + timedelta(days=1)).isoformat()
        status, event = write("/api/calendar", {
            "title": "Scope event", "start": future_date, "end": event_end,
            "allDay": True, "calendarId": calendar["id"],
        })
        self.assertEqual(status, 201)
        checks.append((f"/api/calendar?from={future_date}&to={event_end}", event["id"]))

        status, snake_event = write("/api/calendar", {
            "title": "Scope snake event", "start": future_date, "end": event_end,
            "allDay": True, "calendarId": calendar["id"],
        }, scope_field="household_id")
        self.assertEqual(status, 201)
        checks.append((f"/api/calendar?from={future_date}&to={event_end}", snake_event["id"]))

        status, series = write("/api/calendar", {
            "title": "Scope series", "start": f"{future_date}T09:00", "end": f"{future_date}T10:00",
            "timezone": "America/Chicago", "rule": "FREQ=WEEKLY;COUNT=2", "exceptions": [],
        })
        self.assertEqual(status, 201)
        occurrence = "2035-04-13"
        status, override = write(f"/api/calendar/{series['id']}", {
            "expectedVersion": series["version"], "scope": "occurrence", "occurrenceDate": occurrence,
            "title": "Scope moved occurrence", "start": f"{occurrence}T10:00",
            "end": f"{occurrence}T11:00", "timezone": "America/Chicago", "allDay": False,
            "repeat": "", "exceptions": [],
        }, method="PUT")
        self.assertEqual(status, 200)
        checks.append((f"/api/calendar?from={occurrence}&to=2035-04-14", override["id"]))
        with sqlite3.connect(self.database_path) as connection:
            override_scope = connection.execute(
                "SELECT household_id FROM calendar_occurrence_overrides WHERE override_item_id=?",
                (override["id"],),
            ).fetchone()
        self.assertEqual(override_scope, (owner_auth["user"]["householdId"],))

        status, bill = write("/api/budget/bills", {
            "title": "Scope bill", "category": "Utilities", "amount": "42.10",
            "dueOn": future_date, "frequency": "monthly",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/budget?month=2035-04", bill["id"]))

        status, target = write("/api/budget/targets", {
            "month": "2035-04", "category": "Utilities", "amount": "100.00",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/budget?month=2035-04", target["id"]))

        status, goal = write("/api/budget/goals", {
            "title": "Scope savings", "targetAmount": "500.00", "savedAmount": "10.00",
            "targetDate": "2035-12-31", "notes": "Synthetic goal.",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/budget?month=2035-04", goal["id"]))

        status, plan = write("/api/devotional/plans", {
            "title": "Scope reading plan", "startOn": future_date, "visibility": "family",
            "days": [{"scriptureReference": "Psalm 1", "content": "Household text."}],
        })
        self.assertEqual(status, 201)
        checks.append(("/api/devotional", plan["id"]))

        status, prayer = write("/api/devotional/prayers", {
            "title": "Scope prayer", "details": "Household-provided request.", "visibility": "family",
        })
        self.assertEqual(status, 201)
        checks.append(("/api/devotional", prayer["id"]))

        status, allowance_schedule = write("/api/allowance/schedules", {
            "memberId": member["id"], "amount": "5.00", "note": "Scope allowance",
            "recurrence": "weekly", "startDate": future_date,
        })
        self.assertEqual(status, 201)
        checks.append(("/api/allowance", allowance_schedule["id"]))

        today_defaults = self.request(owner, "/api/dashboard/preferences")[1]
        status, _ = write("/api/dashboard/preferences", {
            "visibleSections": today_defaults["visibleSections"][:1],
            "sectionOrder": today_defaults["sectionOrder"],
            "expectedVersion": today_defaults["version"],
        }, method="PUT")
        self.assertEqual(status, 200)
        owner_today = self.request(owner, "/api/dashboard/preferences")[1]
        foreign_today = self.request(foreign, "/api/dashboard/preferences")[1]
        self.assertEqual(owner_today["visibleSections"], today_defaults["visibleSections"][:1])
        self.assertEqual(foreign_today, today_defaults)

        status, _ = write("/api/dashboard/display-preferences", {
            "expectedVersion": 0, "enabledWidgets": ["chores"], "showClock": True,
            "showCalendar": False, "screensaverEnabled": True, "displayStart": "06:00",
            "displayEnd": "22:00", "quietStart": "22:00", "quietEnd": "06:00",
        }, method="PUT")
        self.assertEqual(status, 200)
        owner_display = self.request(owner, "/api/dashboard/display-preferences")[1]
        foreign_display = self.request(foreign, "/api/dashboard/display-preferences")[1]
        self.assertEqual(owner_display["enabledWidgets"], ["chores"])
        self.assertEqual(foreign_display["enabledWidgets"], ["appointments", "chores", "meals", "announcements", "photos"])
        self.assertIsNone(foreign_display["quietStart"])

        status, _ = write("/api/photos/preferences", {
            "intervalSeconds": 25, "playbackOrder": "random", "expectedVersion": 0,
        }, method="PUT")
        self.assertEqual(status, 200)
        owner_photo_preferences = self.request(owner, "/api/photos")[1]["preferences"]
        foreign_photo_preferences = self.request(foreign, "/api/photos")[1]["preferences"]
        self.assertEqual(owner_photo_preferences,
                         {"intervalSeconds": 25, "playbackOrder": "random", "version": 1})
        self.assertEqual(foreign_photo_preferences,
                         {"intervalSeconds": 10, "playbackOrder": "sequential", "version": 0})

        recorded_scopes = {}
        record_ids = tuple({record_id for _, record_id in checks})
        placeholders = ",".join("?" for _ in record_ids)
        with sqlite3.connect(self.database_path) as connection:
            tables = [name for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            for table in tables:
                columns = {column[1] for column in connection.execute(f'PRAGMA table_info("{table}")')}
                if not {"id", "household_id"}.issubset(columns):
                    continue
                rows = connection.execute(
                    f'SELECT id,household_id FROM "{table}" WHERE id IN ({placeholders})',
                    record_ids,
                )
                for record_id, household_id in rows:
                    recorded_scopes.setdefault(record_id, []).append(household_id)

        for path, record_id in checks:
            with self.subTest(path=path, record_id=record_id):
                owner_status, owner_payload = self.request(owner, path)
                foreign_path = "/api/shopping" if path.startswith("/api/shopping?list=") else path
                foreign_status, foreign_payload = self.request(foreign, foreign_path)
                self.assertEqual(owner_status, 200)
                self.assertEqual(foreign_status, 200)
                self.assertIn(record_id, json.dumps(owner_payload, sort_keys=True))
                self.assertNotIn(record_id, json.dumps(foreign_payload, sort_keys=True))
                self.assertTrue(recorded_scopes.get(record_id), "created record must be persisted in a tenant table")
                self.assertEqual(set(recorded_scopes[record_id]), {owner_auth["user"]["householdId"]})

    def test_six_deterministic_queries_are_isolated_to_the_job_household(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from unittest.mock import patch

        from app import assistant, database

        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        owner_id = owner_auth["user"]["id"]
        owner_household = owner_auth["user"]["householdId"]
        foreign_id = foreign_auth["user"]["id"]
        foreign_household = foreign_auth["user"]["householdId"]

        today = datetime.now(ZoneInfo(owner_auth["user"]["timezone"])).date()
        day = today.isoformat()
        tomorrow = (today + timedelta(days=1)).isoformat()
        writes = (
            ("/api/inventory", {"title": "Owner pantry sentinel", "location": "pantry",
             "quantity": "2", "unit": "cans", "threshold": "0"}),
            ("/api/maintenance", {"title": "Owner HVAC sentinel", "category": "hvac",
             "dueOn": day, "frequency": "once"}),
            ("/api/vehicles", {"make": "Subaru", "model": "Outback", "year": 2024,
             "fuel": "gasoline", "nickname": "Owner vehicle sentinel", "odometer": 12000}),
            ("/api/calendar", {"title": "Owner schedule sentinel", "start": day, "end": tomorrow,
             "allDay": True, "timezone": owner_auth["user"]["timezone"]}),
        )
        created = {}
        for path, payload in writes:
            status, record = self.request(owner, path, {
                **payload, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            })
            self.assertEqual(status, 201, path)
            created[path] = record
        status, service = self.request(owner, "/api/vehicles/services", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "vehicleId": created["/api/vehicles"]["id"], "serviceType": "Owner service sentinel",
            "performedOn": day, "odometer": 12000, "costCents": 0,
        })
        self.assertEqual(status, 201)

        engine = database.engine(self.database_path)
        contexts = {
            owner_id: {"id": owner_id, "household_id": owner_household, "role": "owner",
                       "timezone": owner_auth["user"]["timezone"]},
            foreign_id: {"id": foreign_id, "household_id": foreign_household, "role": "owner",
                         "timezone": foreign_auth["user"]["timezone"]},
        }
        questions = (
            ("What is in the pantry?", "inventory", "Owner pantry sentinel"),
            ("Show home maintenance", "maintenance", "Owner HVAC sentinel"),
            ("Show vehicle service history", "vehicles", "Owner service sentinel"),
            ("What's on our schedule?", "schedule", "Owner schedule sentinel"),
        )
        for prompt, expected_topic, sentinel in questions:
            answers = {}
            with patch.dict(os.environ, {"AI_ENABLED": "true"}):
                for user_id, context in contexts.items():
                    status, queued, _ = assistant.write(engine, context, "six.enqueue", None, {
                        "mutationId": str(uuid.uuid4()), "kind": "question", "text": prompt,
                    })
                    self.assertEqual(status, 202)
                    self.assertTrue(assistant.run_once(engine), "the deterministic question should be processed")
                    jobs = assistant.list_jobs(engine, context)["jobs"]
                    result = next(job for job in jobs if job["id"] == queued["id"])
                    self.assertEqual((result["state"], result["result"]["topic"]), ("result", expected_topic))
                    answers[user_id] = json.dumps(result["result"], sort_keys=True)
            self.assertIn(sentinel, answers[owner_id])
            self.assertNotIn(sentinel, answers[foreign_id])

    def test_announcements_expire_and_acknowledge_per_member(self):
        owner, child = self.client(), self.client()
        auth = self.setup_owner(owner)
        _, member = self.request(owner, "/api/members", {
            "csrf": auth["csrf"], "displayName": "Child", "username": "child", "role": "child",
            "password": "A disposable passphrase",
        })
        self.assertEqual(member["role"], "child")
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": "A disposable passphrase"})

        def write(client, csrf, path, fields):
            return self.request(client, path, {**fields, "csrf": csrf, "mutationId": str(uuid.uuid4())})

        fields = {"title": "Family meeting", "details": "Saturday at breakfast", "pinned": True, "expiresOn": "2100-12-01"}
        self.assertEqual(write(child, child_auth["csrf"], "/api/announcements", fields)[0], 403)
        status, note = write(owner, auth["csrf"], "/api/announcements", fields)
        self.assertEqual(status, 201)
        self.assertEqual(write(owner, auth["csrf"], "/api/announcements",{**fields, "expiresOn": "2000-01-02"})[0], 201)
        _, result = self.request(child, "/api/announcements")
        self.assertEqual([item["id"] for item in result["items"]], [note["id"]])
        status, ack = write(child, child_auth["csrf"], f"/api/announcements/{note['id']}/ack", {"expectedVersion": 1})
        self.assertEqual((status, ack["acknowledged"]), (200, True))
        self.assertFalse(self.request(owner, "/api/announcements")[1]["items"][0]["acknowledged"])
        self.assertEqual(self.request(owner, "/api/announcements")[1]["items"][0]["ackCount"], 1)

    def test_targeted_announcements_are_scoped_and_display_sees_only_household_wide(self):
        owner, first_client, second_client, display_client, foreign_client = (self.client() for _ in range(5))
        owner_auth = self.setup_owner(owner)
        self.setup_foreign_owner(foreign_client)

        def add_member(name, username, role):
            return self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": name, "username": username, "role": role,
                "password": "A disposable passphrase",
            })[1]

        first = add_member("First child", "first-child", "child")
        second = add_member("Second child", "second-child", "child")
        add_member("Wall display", "wall-display", "display")
        first_auth = self.request(first_client, "/api/login", {
            "username": "first-child", "password": "A disposable passphrase",
        })[1]
        second_auth = self.request(second_client, "/api/login", {
            "username": "second-child", "password": "A disposable passphrase",
        })[1]
        display_auth = self.request(display_client, "/api/login", {
            "username": "wall-display", "password": "A disposable passphrase",
        })[1]

        def write(fields):
            return self.request(owner, "/api/announcements", {
                **fields, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            })

        targeted_status, targeted = write({"title": "First child reminder", "details": "Bring your book.",
                                           "pinned": True, "expiresOn": "2100-12-01",
                                           "memberIds": [first["id"]]})
        self.assertEqual(targeted_status, 201)
        self.assertEqual(targeted["targetedMemberIds"], [first["id"]])
        global_status, global_note = write({"title": "Family picnic", "details": "Saturday at noon.",
                                            "pinned": True, "expiresOn": "2100-12-01", "memberIds": []})
        self.assertEqual(global_status, 201)

        def visible_ids(client):
            return {item["id"] for item in self.request(client, "/api/announcements")[1]["items"]}

        def visible_generic_ids(client):
            return {item["id"] for item in self.request(client, "/api/items?kind=announcement")[1]["items"]}

        self.assertEqual(visible_ids(first_client), {targeted["id"], global_note["id"]})
        self.assertEqual(visible_ids(second_client), {global_note["id"]})
        self.assertEqual(visible_ids(display_client), {global_note["id"]})
        self.assertEqual(visible_ids(owner), {targeted["id"], global_note["id"]})
        self.assertEqual(visible_ids(foreign_client), set())
        with sqlite3.connect(self.database_path) as connection:
            target_scope = connection.execute(
                "SELECT household_id FROM announcement_targets WHERE announcement_id=?",
                (targeted["id"],),
            ).fetchall()
        self.assertEqual(target_scope, [(owner_auth["user"]["householdId"],)])
        self.assertEqual(visible_generic_ids(second_client), {global_note["id"]})
        self.assertEqual(visible_generic_ids(display_client), {global_note["id"]})
        self.assertEqual(self.request(display_client, f"/api/announcements/{global_note['id']}/ack", {
            "csrf": display_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        })[0], 403)
        status, legacy_active_edit = self.request(owner, f"/api/announcements/{targeted['id']}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "title": "Updated by an older client", "details": "Keep this restricted.", "pinned": True,
            "expiresOn": "2100-12-01",
        }, method="PUT")
        self.assertEqual(status, 200)
        self.assertEqual(legacy_active_edit["targetedMemberIds"], [first["id"]])
        self.assertEqual(visible_ids(second_client), {global_note["id"]})
        self.assertEqual(self.request(second_client, f"/api/announcements/{targeted['id']}/ack", {
            "csrf": second_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 2,
        })[0], 404)
        self.assertEqual(self.request(first_client, f"/api/announcements/{targeted['id']}/ack", {
            "csrf": first_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 2,
        })[0], 200)
        with sqlite3.connect(self.database_path) as connection:
            read_scope = connection.execute(
                "SELECT household_id FROM announcement_reads WHERE announcement_id=? AND member_id=?",
                (targeted["id"], first["id"]),
            ).fetchall()
        self.assertEqual(read_scope, [(owner_auth["user"]["householdId"],)])
        self.assertNotIn(targeted["id"], json.dumps(self.request(foreign_client, "/api/announcements")[1]))
        self.assertEqual(write({"title": "Invalid audience", "details": "Do not save.", "pinned": False,
                                "expiresOn": "", "memberIds": ["unknown-member"]})[0], 422)
        self.assertEqual(self.request(owner, "/api/members/status", {
            "csrf": owner_auth["csrf"], "targetId": first["id"], "disabled": True,
        })[0], 200)
        status, legacy_edited = self.request(owner, f"/api/announcements/{targeted['id']}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 2,
            "title": "Updated by an older client", "details": "Keep this restricted.", "pinned": True,
            "expiresOn": "2100-12-01",
        }, method="PUT")
        self.assertEqual(status, 200)
        self.assertEqual(legacy_edited["targetedMemberIds"], [first["id"]])
        status, edited = self.request(owner, f"/api/announcements/{targeted['id']}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 3,
            "title": "Updated private notice", "details": "Keep this restricted.", "pinned": True,
            "expiresOn": "2100-12-01", "memberIds": [],
        }, method="PUT")
        self.assertEqual(status, 200)
        self.assertEqual(edited["targetedMemberIds"], [first["id"]])
        self.assertEqual(visible_ids(second_client), {global_note["id"]})
        status, edited = self.request(owner, f"/api/announcements/{targeted['id']}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 4,
            "title": "Updated private notice", "details": "Intentionally share this.", "pinned": True,
            "expiresOn": "2100-12-01", "memberIds": [], "clearInactiveTargets": True,
        }, method="PUT")
        self.assertEqual(status, 200)
        self.assertEqual(edited["targetedMemberIds"], [])
        self.assertEqual(visible_ids(second_client), {targeted["id"], global_note["id"]})

    @unittest.skipUnless(os.environ.get("HOUSEHOLD_SIX_AI_LIVE") == "1", "requires a configured local Ollama model")
    def test_six_real_attachment_extraction(self):
        import base64

        owner = self.client()
        auth = self.setup_owner(owner)
        directory = Path(__file__).parent / "fixtures" / "six"
        has_local_ocr = bool(shutil.which("tesseract"))
        cases = [
            ("note.png", "image/png", "document", "Extract the printed text in this note.", "result"),
            ("printed-school-schedule-640.jpg", "image/jpeg", "calendar",
             "Create one all-day event for each dated activity in this school schedule. Do not omit any row.",
             "proposal" if has_local_ocr else "clarification"),
            ("recipe-card-photo-small.png", "image/png", "recipe",
             "Extract the printed recipe title, servings, ingredients, amounts, and instructions.", "proposal"),
            ("note.pdf", "application/pdf", "document", "Extract the printed text in this note.", "result"),
        ]
        for file, mime, kind, prompt, expected_state in cases:
            with self.subTest(file=file, kind=kind):
                status, created = self.request(owner, "/api/six", {
                    "kind": kind, "text": prompt, "fileType": mime,
                    "attachment": base64.b64encode((directory / file).read_bytes()).decode(),
                    "csrf": auth["csrf"], "mutationId": str(uuid.uuid4()),
                })
                self.assertEqual(status, 202)
                for _ in range(240):
                    _, result = self.request(owner, "/api/six")
                    job = next(item for item in result["jobs"] if item["id"] == created["id"])
                    if job["state"] not in {"queued", "running"}:
                        break
                    time.sleep(.5)
                self.assertEqual(job["state"], expected_state, job["result"])
                if kind == "document":
                    self.assertIn("library", job["result"]["extracted_text"].lower())
                    expected_mode = "local_model" if mime.startswith("image/") else "deterministic"
                    self.assertEqual(job["result"]["processingMode"], expected_mode)
                elif kind == "calendar":
                    if has_local_ocr:
                        events = job["result"]["data"]["events"]
                        self.assertEqual(len(events), 3, events)
                        extracted = {(event["title"].casefold(), event["start"][:10]) for event in events}
                        self.assertEqual(extracted, {
                            ("science fair open house", "2027-03-09"),
                            ("grade 5 field trip", "2027-03-11"),
                            ("spring music night", "2027-03-15"),
                        })
                        self.assertEqual(job["result"]["processingMode"], "deterministic")
                    else:
                        self.assertEqual(job["result"]["processingMode"], "deterministic")
                        self.assertFalse((job["result"].get("data") or {}).get("events", []))
                elif kind == "recipe":
                    data = job["result"]["data"]
                    self.assertEqual(data["title"].casefold(), "skillet chickpeas")
                    self.assertEqual(data["servings"], 3)
                    ingredient_names = {item["name"].casefold() for item in data["ingredients"]}
                    self.assertTrue({"chickpeas", "olive oil", "garlic", "spinach", "salt"} <= ingredient_names,
                                    ingredient_names)
                    self.assertIn("skillet", data["instructions"].casefold())
                    self.assertEqual(job["result"]["processingMode"], "local_model")

    def test_habit_streaks_and_immutable_allowance(self):
        owner, child = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        _, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child", "role": "child", "password": password,
        })
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})

        def write(client, auth, path, fields, operation=None):
            return self.request(client, path, {**fields, "csrf": auth["csrf"], "mutationId": operation or str(uuid.uuid4())})

        status, habit = write(child, child_auth, "/api/habits", {"title": "Read a book"})
        self.assertEqual(status, 201)
        _, initial = self.request(child, "/api/habits")
        change = {"expectedVersion": habit["version"], "date": initial["date"]}
        request_id = str(uuid.uuid4())
        path = f"/api/habits/{habit['id']}/check"
        self.assertEqual(write(child, child_auth, path, change, request_id)[1]["streak"], 1)
        self.assertEqual(write(child, child_auth, path, change, request_id)[1]["streak"], 1)
        _, board = self.request(child, "/api/habits")
        self.assertEqual(len(board["habits"][0]["days"]), 1)

        fields = {"memberId": member["id"], "amount": "5.50", "direction": "credit",
                  "note": "Weekly allowance", "expectedVersion": 1}
        self.assertEqual(write(child, child_auth, "/api/allowance", fields)[0], 403)
        self.assertEqual(write(owner, owner_auth, "/api/allowance", fields)[1]["balance"], 550)
        self.assertEqual(write(owner, owner_auth, "/api/allowance", fields)[0], 409)
        fields.update({"direction": "paid", "amount": "6", "expectedVersion": 2})
        self.assertEqual(write(owner, owner_auth, "/api/allowance", fields)[0], 409)
        fields["amount"] = "2.25"
        self.assertEqual(write(owner, owner_auth, "/api/allowance", fields)[1]["balance"], 325)
        _, ledger = self.request(child, "/api/allowance")
        self.assertEqual(len(ledger["wallets"]), 1)
        self.assertEqual(ledger["wallets"][0]["balance"], 325)
        self.assertEqual(len(ledger["entries"]), 2)

    def test_scheduled_allowance_http_authorization_and_household_scope(self):
        owner, child, display = self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        _, child_member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child", "role": "child",
            "password": password,
        })
        _, display_member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Display", "username": "display",
            "role": "display", "password": password,
        })
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        _, display_auth = self.request(display, "/api/login", {"username": "display", "password": password})
        fields = {"memberId": child_member["id"], "amount": "3.25", "note": "Allowance",
                  "recurrence": "monthly", "startDate": date.today().isoformat()}
        status, schedule = self.request(owner, "/api/allowance/schedules",
                                        {**fields, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4())})
        self.assertEqual(status, 201, schedule)
        self.assertEqual(schedule["amountCents"], 325)

        _, adult_view = self.request(owner, "/api/allowance")
        _, child_view = self.request(child, "/api/allowance")
        self.assertEqual([item["id"] for item in adult_view["schedules"]], [schedule["id"]])
        self.assertEqual([item["id"] for item in child_view["schedules"]], [schedule["id"]])
        self.assertEqual(self.request(child, "/api/allowance/schedules", {
            **fields, "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
        })[0], 403)
        self.assertEqual(self.request(display, "/api/allowance")[0], 403)
        self.assertEqual(self.request(display, "/api/allowance/schedules", {
            **fields, "csrf": display_auth["csrf"], "mutationId": str(uuid.uuid4()),
        })[0], 403)

        foreign_schedule = str(uuid.uuid4())
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("INSERT INTO households(id,name,timezone) VALUES('foreign-home','Other','UTC')")
            connection.execute("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('foreign-owner','foreign-home','foreign-owner','unused','Foreign','owner')""")
            connection.execute("""INSERT INTO allowance_schedules
                (id,household_id,member_id,created_by,amount_cents,note,recurrence,anchor_date,anchor_day,next_due)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (foreign_schedule, "foreign-home", "foreign-owner", "foreign-owner", 100,
                 "Foreign allowance", "weekly", date.today().isoformat(), date.today().day, date.today().isoformat()))
        status, _ = self.request(owner, f"/api/allowance/schedules/{foreign_schedule}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        }, method="DELETE")
        self.assertEqual(status, 404)
        status, cancelled = self.request(owner, f"/api/allowance/schedules/{schedule['id']}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": schedule["version"],
        }, method="DELETE")
        self.assertEqual((status, cancelled["state"]), (200, "cancelled"))

    def test_today_preferences_are_persistent_versioned_and_self_scoped(self):
        owner, child, display, foreign = self.client(), self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        password = "A disposable passphrase"
        for name, role in (("child", "child"), ("display", "display")):
            self.assertEqual(self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": name.title(), "username": name,
                "role": role, "password": password,
            })[0], 201)
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        _, display_auth = self.request(display, "/api/login", {"username": "display", "password": password})

        _, defaults = self.request(owner, "/api/dashboard/preferences")
        all_sections = [
            "appointments", "upcoming", "meals", "chores", "overdue", "unscheduled",
            "maintenance", "vehicles", "shopping", "rewards",
        ]
        self.assertEqual(defaults["visibleSections"], all_sections)
        self.assertEqual(defaults["sectionOrder"], all_sections)
        selection = ["appointments", "chores", "shopping"]
        section_order = ["chores", "appointments", "upcoming", "meals", "overdue", "unscheduled",
                         "maintenance", "vehicles", "shopping", "rewards"]
        status, saved = self.request(owner, "/api/dashboard/preferences", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": defaults["version"],
            "visibleSections": selection, "sectionOrder": section_order,
        }, method="PUT")
        self.assertEqual((status, saved["visibleSections"], saved["sectionOrder"], saved["version"]),
                         (200, selection, section_order, 1))
        self.assertEqual(self.request(owner, "/api/dashboard")[1]["preferences"]["sectionOrder"], section_order)
        foreign_status, foreign_defaults = self.request(foreign, "/api/dashboard/preferences")
        self.assertEqual(foreign_status, 200)
        self.assertEqual(foreign_defaults["visibleSections"], all_sections)
        self.assertEqual(foreign_defaults["sectionOrder"], all_sections)
        foreign_selection = ["meals", "rewards"]
        foreign_save_status, foreign_saved = self.request(foreign, "/api/dashboard/preferences", {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 0,
            "visibleSections": foreign_selection,
        }, method="PUT")
        self.assertEqual((foreign_save_status, foreign_saved["visibleSections"]), (200, foreign_selection))
        self.assertEqual(self.request(owner, "/api/dashboard/preferences")[1]["visibleSections"], selection)
        self.assertEqual(self.request(child, "/api/dashboard/preferences")[1]["visibleSections"], all_sections)
        self.assertEqual(self.request(child, "/api/dashboard/preferences")[1]["sectionOrder"], all_sections)
        self.assertEqual(self.request(child, "/api/dashboard/preferences", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": 0, "visibleSections": ["meals"],
        }, method="PUT")[0], 200)
        self.assertEqual(self.request(display, "/api/dashboard/preferences")[0], 403)
        self.assertNotIn("preferences", self.request(display, "/api/dashboard")[1])
        self.assertEqual(self.request(display, "/api/dashboard/preferences", {
            "csrf": display_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": 0, "visibleSections": [],
        }, method="PUT")[0], 403)
        self.assertEqual(self.request(owner, "/api/dashboard/preferences", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": 0, "visibleSections": ["chores"],
        }, method="PUT")[0], 409)

    def test_wall_display_preferences_are_shared_and_role_protected(self):
        owner, child, display, adult = self.client(), self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign = self.client()
        foreign_auth = self.setup_foreign_owner(foreign)
        password = "A disposable passphrase"
        child_member = None
        for name, role in (("child", "child"), ("display", "display"), ("adult", "adult")):
            status, member = self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": name.title(), "username": name,
                "role": role, "password": password,
            })
            self.assertEqual(status, 201)
            if name == "child":
                child_member = member
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        _, display_auth = self.request(display, "/api/login", {"username": "display", "password": password})
        _, adult_auth = self.request(adult, "/api/login", {"username": "adult", "password": password})
        _, point_task = self.request(owner, "/api/items", {
            "csrf": owner_auth["csrf"], "kind": "task", "title": "Display privacy check",
            "assignedTo": child_member["id"], "points": 8,
        })
        self.assertEqual(self.request(owner, f"/api/items/{point_task['id']}/complete", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": point_task["version"],
        })[0], 200)
        defaults_status, defaults = self.request(display, "/api/dashboard/display-preferences")
        self.assertEqual(defaults_status, 200)
        self.assertEqual(defaults["enabledWidgets"], ["appointments", "chores", "meals", "announcements", "photos"])
        self.assertEqual(self.request(child, "/api/dashboard/display-preferences")[1], defaults)
        payload = {"csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 0,
                   "enabledWidgets": ["chores"], "showClock": False, "showCalendar": True,
                   "screensaverEnabled": True, "displayStart": "07:00", "displayEnd": "22:00",
                   "quietStart": "22:00", "quietEnd": "06:00"}
        status, saved = self.request(owner, "/api/dashboard/display-preferences", payload, method="PUT")
        self.assertEqual((status, saved["version"], saved["enabledWidgets"]), (200, 1, ["chores"]))
        self.assertEqual(self.request(adult, "/api/dashboard/display-preferences")[1], saved)
        status, adult_saved = self.request(adult, "/api/dashboard/display-preferences", {
            **payload, "csrf": adult_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": saved["version"], "showClock": True,
        }, method="PUT")
        self.assertEqual((status, adult_saved["version"], adult_saved["showClock"]), (200, 2, True))
        self.assertEqual(self.request(display, "/api/dashboard/display-preferences")[1], adult_saved)
        foreign_status, foreign_saved = self.request(foreign, "/api/dashboard/display-preferences", {
            **payload, "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": 0, "enabledWidgets": ["meals"],
        }, method="PUT")
        self.assertEqual((foreign_status, foreign_saved["version"], foreign_saved["enabledWidgets"]),
                         (200, 1, ["meals"]))
        self.assertEqual(self.request(foreign, "/api/dashboard/display-preferences")[1], foreign_saved)
        self.assertEqual(self.request(owner, "/api/dashboard/display-preferences")[1], adult_saved)
        self.assertEqual(self.request(child, "/api/dashboard/display-preferences", {
            **payload, "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 2,
        }, method="PUT")[0], 403)
        self.assertEqual(self.request(display, "/api/dashboard/display-preferences", {
            **payload, "csrf": display_auth["csrf"], "mutationId": str(uuid.uuid4()),
        }, method="PUT")[0], 403)
        display_dashboard = self.request(display, "/api/dashboard")[1]
        self.assertEqual(display_dashboard["wallPreferences"], adult_saved)
        self.assertNotIn("balances", display_dashboard)
        self.assertNotIn("shopping", display_dashboard)
        self.assertEqual(self.request(display, "/api/summary")[1], {"counts": {}, "members": []})

    def test_property_care_http_permissions_schedules_and_vehicle_history(self):
        owner, child = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        _, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child", "role": "child", "password": password,
        })
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        status, templates = self.request(owner, "/api/maintenance/templates")
        self.assertEqual(status, 200)
        self.assertEqual(len(templates["templates"]), 7)
        self.assertEqual(self.request(owner, "/api/maintenance")[1]["schedules"], [])
        self.assertEqual(self.request(child, "/api/maintenance")[0], 403)

        fields = {"title": "HVAC filter", "category": "hvac", "dueOn": "2026-12-01",
                  "frequency": "quarterly", "intervalCount": 1, "assignedTo": member["id"],
                  "estimatedCostCents": 1800}
        denied = self.request(child, "/api/maintenance", {**fields, "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4())})
        self.assertEqual(denied[0], 403)
        status, schedule = self.request(owner, "/api/maintenance", {
            **fields, "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
        })
        self.assertEqual(status, 201)
        owner_today = self.request(owner, "/api/dashboard")[1]
        self.assertEqual(owner_today["maintenance"][0]["title"], "HVAC filter")
        self.assertEqual(self.request(child, "/api/dashboard")[1]["maintenance"], [])
        complete_path = f"/api/maintenance/{schedule['id']}/complete"
        stale = self.request(owner, complete_path, {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 9,
            "performedOn": "2026-12-01", "costCents": 2400,
        })
        self.assertEqual(stale[0], 409)
        status, saved = self.request(owner, complete_path, {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "performedOn": "2026-12-01", "costCents": 2400,
        })
        self.assertEqual((status, saved["dueOn"]), (200, "2027-03-01"))
        self.assertEqual(self.request(owner, "/api/maintenance")[1]["history"][0]["costCents"], 2400)
        status, maintenance_history = self.request(owner,
            "/api/maintenance/history?date_from=2026-12-01&date_to=2026-12-01&category=hvac&asset=HVAC")
        self.assertEqual(status, 200)
        self.assertEqual([(entry["assetTitle"], entry["costCents"]) for entry in maintenance_history["entries"]],
                         [("HVAC filter", 2400)])
        self.assertEqual(self.request(child, "/api/maintenance/history")[0], 403)

        status, vehicle = self.request(owner, "/api/vehicles", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "make": "Toyota", "model": "Prius",
            "year": 2022, "fuel": "hybrid", "odometer": 28000, "nickname": "Blue car", "registrationDue": "2026-12-01",
        })
        self.assertEqual(status, 201)
        status, service = self.request(owner, "/api/vehicles/services", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "vehicleId": vehicle["id"],
            "serviceType": "Tire rotation", "performedOn": "2026-11-27", "odometer": 28000,
            "intervalMiles": 5000, "costCents": 7500,
        })
        self.assertEqual((status, service["dueOdometer"]), (201, 33000))
        self.assertEqual(self.request(owner, "/api/dashboard")[1]["vehicleReminders"][0]["serviceType"], "Registration renewal")
        status, service_history = self.request(owner,
            f"/api/vehicles/history?date_from=2026-11-27&date_to=2026-11-27&vehicle={vehicle['id']}&service_type=tire")
        self.assertEqual(status, 200)
        self.assertEqual([(entry["serviceType"], entry["vehicleName"], entry["costCents"])
                          for entry in service_history["entries"]], [("Tire rotation", "Blue car", 7500)])
        self.assertEqual(self.request(owner, "/api/vehicles/history?vehicle=not-a-household-vehicle")[0], 422)
        self.assertEqual(self.request(child, "/api/vehicles")[0], 403)
        self.assertEqual(self.request(child, "/api/vehicles/history")[0], 403)

    def test_calendar_shows_read_only_scoped_maintenance_due_dates(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        child_status, child = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Assigned child", "username": "calendar-child",
            "role": "child", "password": "A disposable child password",
        })
        self.assertEqual(child_status, 201)
        due = (date.today() + timedelta(days=3)).isoformat()
        due_end = (date.fromisoformat(due) + timedelta(days=1)).isoformat()
        schedule_status, schedule = self.request(owner, "/api/maintenance", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "Replace furnace filter",
            "assetTitle": "Upstairs furnace", "category": "hvac", "location": "Attic access",
            "instructions": "Private service instructions", "assetNotes": "Private asset note",
            "estimatedCostCents": 8400, "dueOn": due, "frequency": "quarterly", "intervalCount": 1,
            "assignedTo": child["id"],
        })
        self.assertEqual(schedule_status, 201)

        calendar_path = f"/api/calendar?from={due}&to={due_end}"
        calendar_status, calendar = self.request(owner, calendar_path)
        self.assertEqual(calendar_status, 200)
        maintenance_events = [event for event in calendar["events"] if event.get("sourceType") == "maintenance"]
        self.assertEqual(len(maintenance_events), 1, "the calendar should show the current active maintenance due date")
        event = maintenance_events[0]
        self.assertEqual((event["sourceId"], event["title"], event["category"], event["readOnly"]),
                         (schedule["id"], "Replace furnace filter", "maintenance", True))
        self.assertEqual((event["allDay"], event["occurrenceStart"], event["occurrenceEnd"]),
                         (True, due, due_end))
        family_calendar = next(calendar_row for calendar_row in calendar["calendars"] if calendar_row["isDefault"])
        self.assertEqual((event["calendarId"], event["calendarName"]),
                         (family_calendar["id"], family_calendar["name"]))
        self.assertEqual(event["memberName"], "Assigned child")
        self.assertFalse(any(key in event for key in ("estimatedCostCents", "assetNotes", "instructions", "location")))
        self.assertNotIn("Private", json.dumps(event))

        assigned = self.request(owner, f"{calendar_path}&member={urllib.parse.quote(child['id'])}")[1]
        self.assertEqual([event["sourceId"] for event in assigned["events"] if event.get("sourceType") == "maintenance"],
                         [schedule["id"]])
        child_client = self.client()
        child_login, _ = self.request(child_client, "/api/login", {
            "username": "calendar-child", "password": "A disposable child password",
        })
        self.assertEqual(child_login, 200)
        child_calendar = self.request(child_client, calendar_path)[1]
        self.assertEqual([event["sourceId"] for event in child_calendar["events"]
                          if event.get("sourceType") == "maintenance"], [schedule["id"]])
        unassigned_to_owner = self.request(owner, f"{calendar_path}&member={urllib.parse.quote(owner_auth['user']['id'])}")[1]
        self.assertFalse(any(event.get("sourceType") == "maintenance" for event in unassigned_to_owner["events"]))

        school_status, school = self.request(owner, "/api/calendars", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "name": "School", "color": "#54768C",
        })
        self.assertEqual(school_status, 201)
        filtered = self.request(owner, f"{calendar_path}&calendar={urllib.parse.quote(school['id'])}")[1]
        self.assertFalse(any(event.get("sourceType") == "maintenance" for event in filtered["events"]))
        foreign_calendar = self.request(foreign, calendar_path)[1]
        self.assertNotIn("Replace furnace filter", json.dumps(foreign_calendar))

        dashboard = self.request(owner, "/api/dashboard")[1]
        self.assertTrue(any(item["title"] == "Replace furnace filter" for item in dashboard["maintenance"]))
        self.assertFalse(any(event.get("sourceType") == "maintenance"
                             for event in dashboard["appointments"] + dashboard["upcoming"]))
        export_request = urllib.request.Request(self.base + "/api/calendar/export")
        with owner.open(export_request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            exported = response.read().decode("utf-8")
        self.assertNotIn("Replace furnace filter", exported)
        with sqlite3.connect(self.database_path) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM items WHERE kind='event' AND title=?",
                                                ("Replace furnace filter",)).fetchone()[0], 0)

    def test_household_session_listing_requires_account_management_scope(self):
        owner, child = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        _, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child", "role": "child", "password": password,
        })
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        status, own_sessions = self.request(child, "/api/sessions")
        self.assertEqual(status, 200)
        self.assertEqual(len(own_sessions["sessions"]), 1)
        self.assertTrue(own_sessions["sessions"][0]["current"])
        status, sessions = self.request(owner, "/api/sessions/list", {
            "csrf": owner_auth["csrf"], "targetId": member["id"],
        }, method="POST")
        self.assertEqual(status, 200)
        self.assertEqual(len(sessions["sessions"]), 1)
        self.assertFalse(sessions["sessions"][0]["current"])
        denied = self.request(child, "/api/sessions/list", {
            "csrf": child_auth["csrf"], "targetId": owner_auth["user"]["id"],
        }, method="POST")
        self.assertEqual(denied[0], 403)
        changed = self.request(child, "/api/password", {
            "csrf": child_auth["csrf"], "currentPassword": password,
            "newPassword": "A child changed passphrase",
        })
        self.assertEqual(changed[0], 200)
        revoked = self.request(child, "/api/sessions/revoke", {
            "csrf": child_auth["csrf"], "deviceId": own_sessions["sessions"][0]["id"],
        })
        self.assertEqual(revoked, (200, {"revoked": True, "current": True}))
        self.assertIsNone(self.request(child, "/api/me")[1]["user"])

    def test_account_management_write_routes_enforce_role_and_household_scope_over_http(self):
        roles = ("owner", "admin", "adult", "child", "display")
        clients = {role: self.client() for role in (*roles, "sibling")}
        owner_auth = self.setup_owner(clients["owner"])
        member_ids = {"owner": owner_auth["user"]["id"]}
        auth = {"owner": owner_auth}
        for role in ("admin", "adult", "child", "display", "sibling"):
            member_role = "child" if role == "sibling" else role
            status, member = self.request(clients["owner"], "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": role.title(), "username": role,
                "role": member_role, "password": "A disposable passphrase",
            })
            self.assertEqual(status, 201)
            member_ids[role] = member["id"]
            status, auth[role] = self.request(clients[role], "/api/login", {
                "username": role, "password": "A disposable passphrase",
            })
            self.assertEqual(status, 200)

        for role in ("owner", "admin", "adult", "child"):
            status, updated = self.request(clients[role], "/api/members/profile", {
                "csrf": auth[role]["csrf"], "targetId": member_ids[role],
                "displayName": f"{role.title()} edited", "color": "#54768C", "avatar": "fox",
            }, method="PUT")
            self.assertEqual((status, updated["id"], updated["role"]), (200, member_ids[role], role))
        self.assertEqual(self.request(clients["display"], "/api/members/profile", {
            "csrf": auth["display"]["csrf"], "targetId": member_ids["display"],
            "displayName": "Display edited",
        }, method="PUT")[0], 403)

        profile_path = "/api/members/profile"
        for role in ("owner", "admin"):
            self.assertEqual(self.request(clients[role], profile_path, {
                "csrf": auth[role]["csrf"], "targetId": member_ids["child"],
                "displayName": f"Child edited by {role}",
            }, method="PUT")[0], 200)
        self.assertEqual(self.request(clients["adult"], profile_path, {
            "csrf": auth["adult"]["csrf"], "targetId": member_ids["child"],
            "displayName": "Unauthorized edit",
        }, method="PUT")[0], 403)
        self.assertEqual(self.request(clients["child"], profile_path, {
            "csrf": auth["child"]["csrf"], "targetId": member_ids["sibling"],
            "displayName": "Unauthorized sibling edit",
        }, method="PUT")[0], 403)
        self.assertEqual(self.request(clients["admin"], profile_path, {
            "csrf": auth["admin"]["csrf"], "targetId": member_ids["owner"],
            "displayName": "Unauthorized owner edit",
        }, method="PUT")[0], 403)
        self.assertEqual(self.request(clients["owner"], profile_path, {
            "csrf": owner_auth["csrf"], "targetId": member_ids["child"], "role": "admin",
        }, method="PUT")[0], 422)
        household_members = self.request(clients["owner"], "/api/members")[1]["members"]
        self.assertEqual(next(member["role"] for member in household_members
                              if member["id"] == member_ids["child"]), "child")

        foreign = self.client()
        foreign_auth = self.setup_foreign_owner(foreign)
        foreign_member_status, foreign_member = self.request(foreign, "/api/members", {
            "csrf": foreign_auth["csrf"], "displayName": "Foreign child", "username": "foreign-child",
            "role": "child", "password": "A foreign household passphrase",
        })
        self.assertEqual(foreign_member_status, 201)
        self.assertIn(foreign_member["id"], {
            member["id"] for member in self.request(foreign, "/api/members")[1]["members"]
        })
        self.assertNotIn(foreign_member["id"], {
            member["id"] for member in self.request(clients["owner"], "/api/members")[1]["members"]
        })
        self.assertEqual(self.request(foreign, profile_path, {
            "csrf": foreign_auth["csrf"], "targetId": member_ids["child"],
            "displayName": "Foreign edit",
        }, method="PUT")[0], 404)
        self.assertEqual(self.request(foreign, "/api/members/status", {
            "csrf": foreign_auth["csrf"], "targetId": member_ids["child"], "disabled": True,
        })[0], 404)
        self.assertEqual(self.request(foreign, "/api/members/password/reset", {
            "csrf": foreign_auth["csrf"], "targetId": member_ids["child"],
            "newPassword": "Foreign replacement passphrase",
        })[0], 404)
        child_sessions = self.request(clients["child"], "/api/sessions")[1]["sessions"]
        self.assertTrue(child_sessions)
        self.assertEqual(self.request(foreign, "/api/sessions/revoke", {
            "csrf": foreign_auth["csrf"], "deviceId": child_sessions[0]["id"],
        })[0], 404)
        self.assertEqual(self.request(clients["child"], "/api/me")[1]["user"]["id"], member_ids["child"])
        fresh_child = self.client()
        original_password_login = self.request(fresh_child, "/api/login", {
            "username": "child", "password": "A disposable passphrase",
        })
        self.assertEqual(original_password_login[0], 200)
        child_profile = next(
            member for member in self.request(clients["owner"], "/api/members")[1]["members"]
            if member["id"] == member_ids["child"]
        )
        self.assertIsNone(child_profile["disabled_at"])

        sessions_path = "/api/sessions/list"
        for role in ("owner", "admin"):
            status, sessions = self.request(clients[role], sessions_path, {
                "csrf": auth[role]["csrf"], "targetId": member_ids["child"],
            }, method="POST")
            self.assertEqual(status, 200)
            self.assertTrue(sessions["sessions"])
        foreign_sessions_status, foreign_sessions = self.request(foreign, sessions_path, {
            "csrf": foreign_auth["csrf"], "targetId": foreign_auth["user"]["id"],
        }, method="POST")
        self.assertEqual(foreign_sessions_status, 200)
        self.assertTrue(foreign_sessions["sessions"])
        for role in ("adult", "child"):
            self.assertEqual(self.request(clients[role], sessions_path, {
                "csrf": auth[role]["csrf"], "targetId": member_ids["owner"],
            }, method="POST")[0], 403)
        self.assertEqual(self.request(clients["child"], "/api/sessions")[0], 200)
        self.assertEqual(self.request(clients["display"], "/api/sessions")[0], 403)

        for role in ("adult", "child"):
            self.assertEqual(self.request(clients[role], "/api/members/status", {
                "csrf": auth[role]["csrf"], "targetId": member_ids["child"], "disabled": True,
            })[0], 403)
        self.assertEqual(self.request(clients["admin"], "/api/members/status", {
            "csrf": auth["admin"]["csrf"], "targetId": member_ids["owner"], "disabled": True,
        })[0], 403)

        password_reset_path = "/api/members/password/reset"
        for role in ("adult", "child"):
            self.assertEqual(self.request(clients[role], password_reset_path, {
                "csrf": auth[role]["csrf"], "targetId": member_ids["child"],
                "newPassword": "Replacement child passphrase",
            })[0], 403)
        self.assertEqual(self.request(clients["admin"], password_reset_path, {
            "csrf": auth["admin"]["csrf"], "targetId": member_ids["owner"],
            "newPassword": "Replacement owner passphrase",
        })[0], 403)
        self.assertEqual(self.request(clients["admin"], password_reset_path, {
            "csrf": auth["admin"]["csrf"], "targetId": member_ids["child"],
            "newPassword": "Replacement child passphrase",
        })[0], 200)
        self.assertIsNone(self.request(clients["child"], "/api/me")[1]["user"])
        status, child_login = self.request(clients["child"], "/api/login", {
            "username": "child", "password": "Replacement child passphrase",
        })
        self.assertEqual((status, child_login["user"]["id"]), (200, member_ids["child"]))

        invitations_path = "/api/invitations"
        status, invitation = self.request(clients["admin"], invitations_path, {
            "csrf": auth["admin"]["csrf"], "role": "child",
        })
        self.assertEqual(status, 201)
        foreign_invitation_status, foreign_invitation = self.request(foreign, invitations_path, {
            "csrf": foreign_auth["csrf"], "role": "child",
        })
        self.assertEqual(foreign_invitation_status, 201)
        self.assertIn(foreign_invitation["id"], {
            entry["id"] for entry in self.request(foreign, invitations_path)[1]["invitations"]
        })
        self.assertNotIn(foreign_invitation["id"], {
            entry["id"] for entry in self.request(clients["owner"], invitations_path)[1]["invitations"]
        })
        self.assertEqual(self.request(foreign, f"{invitations_path}/{invitation['id']}", {
            "csrf": foreign_auth["csrf"],
        }, method="DELETE")[0], 404)
        owner_invitations = self.request(clients["owner"], invitations_path)[1]["invitations"]
        self.assertIn(invitation["id"], {entry["id"] for entry in owner_invitations})
        for role in ("adult", "child", "display"):
            self.assertEqual(self.request(clients[role], invitations_path, {
                "csrf": auth[role]["csrf"], "role": "child",
            })[0], 403)
        self.assertEqual(self.request(clients["admin"], f"{invitations_path}/{invitation['id']}", {
            "csrf": auth["admin"]["csrf"],
        }, method="DELETE")[0], 200)

        managed_path = "/api/members/managed-child"
        for role in ("owner", "admin"):
            self.assertEqual(self.request(clients[role], managed_path, {
                "csrf": auth[role]["csrf"], "displayName": f"Managed by {role}",
            })[0], 201)
        for role in ("adult", "child", "display"):
            self.assertEqual(self.request(clients[role], managed_path, {
                "csrf": auth[role]["csrf"], "displayName": "Unauthorized managed profile",
            })[0], 403)

        for role in ("owner", "admin", "adult"):
            status, configured = self.request(clients[role], "/api/parent-pin", {
                "csrf": auth[role]["csrf"], "pin": "539182",
            }, method="PUT")
            self.assertEqual((status, configured["configured"]), (200, True))
            self.assertEqual(self.request(clients[role], "/api/parent-pin/status")[0], 200)
        for role in ("child", "display"):
            self.assertEqual(self.request(clients[role], "/api/parent-pin", {
                "csrf": auth[role]["csrf"], "pin": "539182",
            }, method="PUT")[0], 403)
            self.assertEqual(self.request(clients[role], "/api/parent-pin/status")[0], 403)

    def test_only_owner_and_admin_member_lists_include_disabled_profiles(self):
        roles = ("admin", "adult", "child", "display")
        clients = {role: self.client() for role in ("owner", *roles)}
        owner = clients["owner"]
        owner_auth = self.setup_owner(owner)
        auth = {"owner": owner_auth}
        member_ids = {}
        for role in roles:
            status, member = self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": role.title(), "username": role,
                "role": role, "password": "A disposable passphrase",
            })
            self.assertEqual(status, 201, role)
            member_ids[role] = member["id"]
            status, auth[role] = self.request(clients[role], "/api/login", {
                "username": role, "password": "A disposable passphrase",
            })
            self.assertEqual(status, 200, role)

        status, _ = self.request(owner, "/api/members/status", {
            "csrf": owner_auth["csrf"], "targetId": member_ids["child"], "disabled": True,
        })
        self.assertEqual(status, 200)

        for role in ("owner", "admin"):
            with self.subTest(role=role):
                members = self.request(clients[role], "/api/members")[1]["members"]
                child = next(member for member in members if member["id"] == member_ids["child"])
                self.assertIsNotNone(child["disabled_at"])
        for role in ("adult", "display"):
            with self.subTest(role=role):
                members = self.request(clients[role], "/api/members")[1]["members"]
                self.assertNotIn(member_ids["child"], {member["id"] for member in members})

    def test_disabled_and_revoked_member_sessions_fail_http_authentication(self):
        owner, child = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        _, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child",
            "role": "child", "password": password,
        })
        self.assertEqual(self.request(child, "/api/login", {"username": "child", "password": password})[0], 200)
        self.assertEqual(self.request(child, "/api/calendar?from=2035-04-06&to=2035-04-07")[0], 200)

        status, _ = self.request(owner, "/api/members/status", {
            "csrf": owner_auth["csrf"], "targetId": member["id"], "disabled": True,
        })
        self.assertEqual(status, 200)
        self.assertIsNone(self.request(child, "/api/me")[1]["user"])
        self.assertEqual(self.request(child, "/api/calendar?from=2035-04-06&to=2035-04-07")[0], 401)

        status, _ = self.request(owner, "/api/members/status", {
            "csrf": owner_auth["csrf"], "targetId": member["id"], "disabled": False,
        })
        self.assertEqual(status, 200)
        self.assertIsNone(self.request(child, "/api/me")[1]["user"],
                          "reactivation must not revive the disabled session")

        status, child_login = self.request(child, "/api/login", {"username": "child", "password": password})
        self.assertEqual(status, 200)
        self.assertEqual(self.request(child, "/api/calendar?from=2035-04-06&to=2035-04-07")[0], 200)
        status, sessions = self.request(owner, "/api/sessions/list", {
            "csrf": owner_auth["csrf"], "targetId": member["id"],
        }, method="POST")
        self.assertEqual(status, 200)
        child_device = next(session["id"] for session in sessions["sessions"] if not session["current"])
        status, revoked = self.request(owner, "/api/sessions/revoke", {
            "csrf": owner_auth["csrf"], "deviceId": child_device,
        })
        self.assertEqual((status, revoked), (200, {"revoked": True, "current": False}))
        self.assertIsNone(self.request(child, "/api/me")[1]["user"])
        self.assertEqual(self.request(child, "/api/calendar?from=2035-04-06&to=2035-04-07")[0], 401)

    def test_domain_write_route_permissions_are_enforced_over_http(self):
        from app import permissions, server

        writers = {
            server.shopping_write, server.calendar_write, server.chores_write, server.rewards_write,
            server.meals_write, server.six_write, server.budget_write, server.devotional_write,
            server.emergency_write, server.document_write, server.photo_write, server.property_care_write,
            server.inventory_write, server.announcements_write, server.habits_write, server.allowance_write,
        }
        routes = [route for route in server.app.routes if route.endpoint in writers]
        self.assertGreater(len(routes), 60)

        clients = {role: self.client() for role in ("owner", "admin", "adult", "child", "display")}
        owner_auth = self.setup_owner(clients["owner"])
        auth = {"owner": owner_auth}
        for role in ("admin", "adult", "child", "display"):
            self.assertEqual(self.request(clients["owner"], "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": role.title(), "username": role,
                "role": role, "password": "A disposable passphrase",
            })[0], 201)
            status, auth[role] = self.request(clients[role], "/api/login", {
                "username": role, "password": "A disposable passphrase",
            })
            self.assertEqual(status, 200)

        safe_validation_statuses = {200, 201, 204, 400, 404, 409, 422}
        for route in routes:
            methods = set(getattr(route, "methods", ()) or ()) & {"POST", "PUT", "PATCH", "DELETE"}
            for method in methods:
                path = re.sub(r"\{[^{}]+\}", "homefront-missing-record", route.path)
                for role, client in clients.items():
                    permission = server.write_permission(route.name, role)
                    permitted = (role != "display" and permission is not None
                                 and permissions.allowed(role, permission))
                    with self.subTest(method=method, path=route.path, role=role):
                        status, _ = self.request(client, path, {
                            "csrf": auth[role]["csrf"], "mutationId": str(uuid.uuid4()),
                        }, method=method)
                        if permitted:
                            self.assertIn(status, safe_validation_statuses)
                        else:
                            self.assertEqual(status, 403)

    def test_sensitive_read_routes_match_role_permissions_over_http(self):
        clients = {role: self.client() for role in ("owner", "admin", "adult", "child", "display")}
        owner, child, display = clients["owner"], clients["child"], clients["display"]
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        for role in ("admin", "adult", "child", "display"):
            self.assertEqual(self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": role.title(), "username": role,
                "role": role, "password": password,
            })[0], 201)
        for role in ("admin", "adult", "child", "display"):
            self.assertEqual(self.request(clients[role], "/api/login", {
                "username": role, "password": password,
            })[0], 200)

        adult_only = (
            "/api/inventory", "/api/inventory/history", "/api/maintenance", "/api/maintenance/history",
            "/api/maintenance/templates", "/api/vehicles", "/api/vehicles/history",
            "/api/budget?month=2035-04", "/api/budget/report?startMonth=2035-04&endMonth=2035-04",
            "/api/emergency", "/api/parent-pin/status", "/api/documents/targets", "/api/six",
        )
        for path in adult_only:
            with self.subTest(path=path):
                for role in ("owner", "admin", "adult"):
                    self.assertEqual(self.request(clients[role], path)[0], 200, role)
                for role in ("child", "display"):
                    self.assertEqual(self.request(clients[role], path)[0], 403, role)

        for role in ("owner", "admin"):
            self.assertEqual(self.request(clients[role], "/api/invitations")[0], 200)
        for role in ("adult", "child", "display"):
            self.assertEqual(self.request(clients[role], "/api/invitations")[0], 403, role)

        for role, client in clients.items():
            expected = 403 if role in {"child", "display"} else 200
            self.assertEqual(self.request_status(client, "/api/budget/export?month=2035-04"), expected, role)

        child_and_display_readable = (
            "/api/calendar?from=2035-04-06&to=2035-04-07", "/api/calendars", "/api/dashboard",
            "/api/dashboard/display-preferences", "/api/chores", "/api/recipes",
            "/api/meals", "/api/announcements", "/api/members", "/api/items?kind=task",
            "/api/items?kind=meal", "/api/items?kind=announcement", "/api/photos/display",
        )
        for path in child_and_display_readable:
            with self.subTest(path=path):
                for role, client in clients.items():
                    self.assertEqual(self.request(client, path)[0], 200, role)

        for role, client in clients.items():
            self.assertEqual(self.request_status(client, "/api/calendar/export"), 200, role)
            self.assertEqual(self.request(client, "/api/chores/history")[0], 200, role)

        for path in ("/api/rewards", "/api/items?kind=shopping"):
            with self.subTest(path=path):
                for role in ("owner", "admin", "adult", "child"):
                    self.assertEqual(self.request(clients[role], path)[0], 200, role)
                self.assertEqual(self.request(display, path)[0], 403)

        for role, client in clients.items():
            expected = 403 if role == "display" else 200
            self.assertEqual(self.request(client, "/api/shopping")[0], expected, role)

        child_readable = (
            "/api/allowance", "/api/habits", "/api/devotional", "/api/documents",
            "/api/photos", "/api/notifications", "/api/sessions", "/api/dashboard/preferences",
        )
        for path in child_readable:
            with self.subTest(path=path):
                for role in ("owner", "admin", "adult", "child"):
                    self.assertEqual(self.request(clients[role], path)[0], 200, role)
                self.assertEqual(self.request(display, path)[0], 403)

        self.assertEqual(self.request(display, "/api/summary")[1], {"counts": {}, "members": []})

    def test_budget_http_is_adult_only_and_csv_is_authorized(self):
        owner, child = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        _, member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child", "role": "child", "password": password,
        })
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        url = "/api/budget?month=2026-11"
        self.assertEqual(self.request(child, url)[0], 403)
        self.assertEqual(self.request(child, "/api/budget/report?startMonth=2026-11&endMonth=2026-11")[0], 403)
        status, income = self.request(owner, "/api/budget/income", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "month": "2026-11", "source": "Paycheck", "amount": "1250.05",
        })
        self.assertEqual((status, income["amountCents"]), (201, 125005))
        income_edit = {"csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": income["version"], "month": "2026-11", "source": "Corrected paycheck", "amount": "1300.00"}
        edit_status, edited_income = self.request(owner, f"/api/budget/income/{income['id']}", income_edit, method="PUT")
        self.assertEqual((edit_status, edited_income["source"], edited_income["version"]),
                         (200, "Corrected paycheck", 2))
        replay_status, replayed_income = self.request(owner, f"/api/budget/income/{income['id']}", income_edit, method="PUT")
        self.assertEqual((replay_status, replayed_income), (200, edited_income))
        status, expense = self.request(owner, "/api/budget/expenses", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "date": "2026-11-10", "category": "Food", "description": "Groceries", "amount": "15.99",
        })
        self.assertEqual((status, expense["amountCents"]), (201, 1599))
        self.assertEqual(self.request(child, f"/api/budget/income/{income['id']}", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 2,
            "month": "2026-11", "source": "Unauthorized", "amount": "1.00",
        }, method="PUT")[0], 403)
        expense_edit = {"csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "expectedVersion": expense["version"], "date": "2026-11-10", "category": "Food",
            "description": "Corrected groceries", "amount": "16.00"}
        expense_status, edited_expense = self.request(owner, f"/api/budget/expenses/{expense['id']}",
                                                     expense_edit, method="PUT")
        self.assertEqual((expense_status, edited_expense["amountCents"], edited_expense["version"]), (200, 1600, 2))
        self.assertEqual(self.request(owner, f"/api/budget/expenses/{expense['id']}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "date": "2026-11-10", "category": "Food", "description": "Stale", "amount": "1.00",
        }, method="PUT")[0], 409)
        restore_expense_status, expense = self.request(owner, f"/api/budget/expenses/{expense['id']}", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 2,
            "date": "2026-11-10", "category": "Food", "description": "Groceries", "amount": "15.99",
        }, method="PUT")
        self.assertEqual((restore_expense_status, expense["version"]), (200, 3))
        status, budget = self.request(owner, url)
        self.assertEqual((status, budget["summary"]["surplusCents"]), (200, 128401))
        self.assertEqual(self.request(child, "/api/budget/export?month=2026-11")[0], 403)
        report_status, report = self.request(owner, "/api/budget/report?startMonth=2026-11&endMonth=2026-11")
        self.assertEqual(report_status, 200)
        self.assertEqual(report["totals"], {
            "incomeCents": 130000, "paidBillCents": 0, "expenseCents": 1599, "surplusCents": 128401,
        })
        self.assertEqual(self.request(child, "/api/budget/export?startMonth=2026-11&endMonth=2026-11")[0], 403)
        bill_status, bill = self.request(owner, "/api/budget/bills", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Private utility bill", "category": "Utilities", "amount": "42.50",
            "dueOn": (date.today() + timedelta(days=2)).isoformat(), "frequency": "monthly",
        })
        self.assertEqual(bill_status, 201)
        owner_notifications = self.request(owner, "/api/notifications")[1]
        child_notifications = self.request(child, "/api/notifications")[1]
        self.assertTrue(any(item["category"] == "budget.obligation" for item in owner_notifications["reminders"]))
        self.assertFalse(any(item["category"] == "budget.obligation" for item in child_notifications["reminders"]))
        rejected = self.request(owner, "/api/reminders", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
            "title": "Manual private reminder", "category": "budget.obligation",
            "dueAt": (date.today() + timedelta(days=2)).isoformat() + "T09:00:00+00:00",
        })
        self.assertEqual(rejected[0], 422)
        with owner.open(self.base + "/api/budget/export?month=2026-11", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("no-store", response.headers.get("Cache-Control", ""))
            self.assertIn("text/csv", response.headers["Content-Type"])
            csv = response.read().decode()
        self.assertIn("Corrected paycheck", csv)
        self.assertIn("15.99", csv)
        with owner.open(self.base + "/api/budget/export?startMonth=2026-11&endMonth=2026-11", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("no-store", response.headers.get("Cache-Control", ""))
            self.assertIn("text/csv", response.headers["Content-Type"])
            range_csv = response.read().decode()
        self.assertIn("Household Six budget range,2026-11,2026-11", range_csv)
        self.assertIn("2026-11,1300.00,0.00,15.99,1284.01", range_csv)
        for collection, record, current_version in (("income", income, edited_income["version"]),
                                                     ("expenses", expense, expense["version"])):
            status, archived = self.request(owner, f"/api/budget/{collection}/{record['id']}", {
                "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()),
                "expectedVersion": current_version,
            }, method="DELETE")
            self.assertEqual((status, archived["active"], archived["version"]), (200, False, current_version + 1))
        _, after_archive = self.request(owner, url)
        self.assertEqual((after_archive["summary"]["incomeCents"], after_archive["summary"]["expenseCents"]), (0, 0))

        archive_status, archive_results = self.request(owner, "/api/budget/archive-search", {
            "csrf": owner_auth["csrf"], "query": "corrected", "kind": "all",
            "startMonth": "2026-11", "endMonth": "2026-11",
        }, method="POST")
        self.assertEqual(archive_status, 200)
        self.assertEqual({entry["label"] for entry in archive_results["entries"]},
                         {"Corrected paycheck"})
        self.assertEqual(self.request(child, "/api/budget/archive-search", {
            "csrf": child_auth["csrf"], "query": "corrected",
        }, method="POST")[0], 403)
        foreign = self.client()
        foreign_auth = self.setup_foreign_owner(foreign)
        foreign_search_status, foreign_search = self.request(foreign, "/api/budget/archive-search", {
            "csrf": foreign_auth["csrf"], "query": "corrected",
        }, method="POST")
        self.assertEqual((foreign_search_status, foreign_search["entries"]), (200, []))
        self.assertEqual(self.request(owner, "/api/budget/archive-search")[0], 405)

    def test_devotional_http_scopes_private_readings_notes_and_prayer_actions(self):
        owner, child, display = self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        _, child_member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Child", "username": "child", "role": "child", "password": password,
        })
        _, display_member = self.request(owner, "/api/members", {
            "csrf": owner_auth["csrf"], "displayName": "Display", "username": "display", "role": "display", "password": password,
        })
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        _, display_auth = self.request(display, "/api/login", {"username": "display", "password": password})

        def write(client, auth, path, fields, method="POST"):
            return self.request(client, path, {**fields, "csrf": auth["csrf"], "mutationId": str(uuid.uuid4())}, method=method)

        self.assertEqual(self.request(display, "/api/devotional")[0], 403)
        family = write(owner, owner_auth, "/api/devotional", {
            "title": "Family reading", "scriptureReference": "Psalm 23", "content": "User supplied reflection.", "visibility": "family",
        })[1]
        private = write(owner, owner_auth, "/api/devotional", {
            "title": "Private reading", "scriptureReference": "James 1:5", "content": "Private words.", "visibility": "private",
        })[1]
        self.assertEqual(write(child, child_auth, "/api/devotional", {
            "title": "Not allowed", "scriptureReference": "John 1:1", "content": "Text", "visibility": "family",
        })[0], 403)
        self.assertEqual([item["id"] for item in self.request(child, "/api/devotional")[1]["devotionals"]], [family["id"]])

        plan_status, plan = write(owner, owner_auth, "/api/devotional/plans", {
            "title": "Two days", "startOn": (date.today() + timedelta(days=1)).isoformat(),
            "visibility": "family", "reminderTime": "08:15",
            "days": [{"scriptureReference": "Psalm 1", "content": "Read."}, {"scriptureReference": "Psalm 2", "content": "Reflect."}],
        })
        self.assertEqual((plan_status, plan["reminderTime"]), (201, "08:15"))
        owner_reminders = self.request(owner, "/api/notifications")[1]["reminders"]
        child_reminders = self.request(child, "/api/notifications")[1]["reminders"]
        self.assertTrue(any(item["category"] == "devotional" and item["title"] == "Family reading time"
                            for item in owner_reminders))
        self.assertFalse(any(item["category"] == "devotional" for item in child_reminders))
        status, plan = write(owner, owner_auth, f"/api/devotional/plans/{plan['id']}/reminder", {
            "expectedVersion": plan["version"], "reminderTime": "08:20",
        }, method="PUT")
        self.assertEqual((status, plan["reminderTime"]), (200, "08:20"))
        child_plan = next(item for item in self.request(child, "/api/devotional")[1]["plans"]
                          if item["id"] == plan["id"])
        self.assertEqual(child_plan["reminderTime"], "08:20")
        self.assertEqual(write(child, child_auth, f"/api/devotional/plans/{plan['id']}/reminder", {
            "expectedVersion": plan["version"], "reminderTime": "09:00",
        }, method="PUT")[0], 403)
        update_payload = {"expectedVersion": plan["version"], "title": "Updated two days",
            "startOn": plan["startOn"], "visibility": "family",
            "days": [{"scriptureReference": day["scriptureReference"], "content": day["content"]}
                     for day in plan["days"]]}
        self.assertEqual(write(child, child_auth, f"/api/devotional/plans/{plan['id']}",
            update_payload, method="PUT")[0], 403)
        status, plan = write(owner, owner_auth, f"/api/devotional/plans/{plan['id']}",
            update_payload, method="PUT")
        self.assertEqual((status, plan["title"], plan["reminderTime"]), (200, "Updated two days", "08:20"))
        private_plan = write(owner, owner_auth, "/api/devotional/plans", {
            "title": "Private plan name", "startOn": (date.today() + timedelta(days=1)).isoformat(),
            "visibility": "private", "reminderTime": "08:30",
            "days": [{"scriptureReference": "James 1", "content": "Private."}],
        })[1]
        child_reminders = self.request(child, "/api/notifications")[1]["reminders"]
        self.assertFalse(any(private_plan["title"] in item["title"] + item["body"] for item in child_reminders))
        status, progress = write(child, child_auth, "/api/devotional/progress", {
            "planId": plan["id"], "dayNumber": 1, "completed": True,
        })
        self.assertEqual((status, progress["completed"]), (200, True))
        status, note = write(child, child_auth, "/api/devotional/notes", {
            "planDayId": plan["days"][0]["id"], "note": "My private note.",
        })
        self.assertEqual((status, note["note"]), (200, "My private note."))
        self.assertEqual(self.request(owner, "/api/devotional")[1]["notes"], [])

        status, request = write(child, child_auth, "/api/devotional/prayers", {
            "title": "Safe travels", "details": "Please pray for us.", "visibility": "family",
        })
        self.assertEqual(status, 201)
        self.assertEqual(self.request(owner, "/api/devotional")[1]["prayers"][0]["id"], request["id"])
        answer = write(owner, owner_auth, f"/api/devotional/prayers/{request['id']}/answer", {
            "expectedVersion": request["version"], "answeredOn": "2026-11-30", "answerNote": "Home safely.",
        })
        self.assertEqual((answer[0], answer[1]["answeredOn"]), (200, "2026-11-30"))

    def test_cross_household_devotional_mutations_are_hidden(self):
        owner, foreign = self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)

        def write(client, auth, path, fields, method="POST"):
            mutation_id = str(uuid.uuid4())
            status, payload = self.request(client, path, {
                **fields, "csrf": auth["csrf"], "mutationId": mutation_id,
            }, method=method)
            return status, payload, mutation_id

        start_on = (date.today() + timedelta(days=30)).isoformat()
        entry_status, entry, _ = write(owner, owner_auth, "/api/devotional", {
            "title": "Household-only devotional", "scriptureReference": "Psalm 23",
            "content": "User-provided family notes.", "visibility": "family",
        })
        self.assertEqual(entry_status, 201)
        plan_status, plan, _ = write(owner, owner_auth, "/api/devotional/plans", {
            "title": "Household-only plan", "startOn": start_on, "visibility": "family",
            "days": [{"scriptureReference": "Psalm 1", "content": "User-provided reading."}],
        })
        self.assertEqual(plan_status, 201)
        prayer_status, prayer, _ = write(owner, owner_auth, "/api/devotional/prayers", {
            "title": "Household-only prayer", "details": "User-provided request.", "visibility": "family",
        })
        self.assertEqual(prayer_status, 201)

        attempted = []
        for path, fields, method in (
            (f"/api/devotional/{entry['id']}", {
                "expectedVersion": entry["version"], "title": "Foreign edit",
                "scriptureReference": "Psalm 23", "content": "Unauthorized change.", "visibility": "family",
            }, "PUT"),
            (f"/api/devotional/{entry['id']}", {"expectedVersion": entry["version"]}, "DELETE"),
            (f"/api/devotional/plans/{plan['id']}", {
                "expectedVersion": plan["version"], "title": "Foreign plan edit", "startOn": start_on,
                "visibility": "family", "days": [{"scriptureReference": "Psalm 1", "content": "Changed."}],
            }, "PUT"),
            (f"/api/devotional/plans/{plan['id']}/reminder", {
                "expectedVersion": plan["version"], "reminderTime": "08:00",
            }, "PUT"),
            (f"/api/devotional/plans/{plan['id']}", {"expectedVersion": plan["version"]}, "DELETE"),
            ("/api/devotional/progress", {
                "planId": plan["id"], "dayNumber": 1, "completed": True,
            }, "POST"),
            ("/api/devotional/notes", {
                "planDayId": plan["days"][0]["id"], "note": "Foreign private note.",
            }, "POST"),
            (f"/api/devotional/prayers/{prayer['id']}", {
                "expectedVersion": prayer["version"], "title": "Foreign prayer edit",
                "details": "Unauthorized change.", "visibility": "family",
            }, "PUT"),
            (f"/api/devotional/prayers/{prayer['id']}/answer", {
                "expectedVersion": prayer["version"], "answeredOn": date.today().isoformat(),
                "answerNote": "Unauthorized answer.",
            }, "POST"),
            (f"/api/devotional/prayers/{prayer['id']}", {
                "expectedVersion": prayer["version"],
            }, "DELETE"),
        ):
            with self.subTest(path=path, method=method):
                status, payload, mutation_id = write(foreign, foreign_auth, path, fields, method)
                self.assertEqual(status, 404, payload)
                attempted.append(mutation_id)

        owner_state = self.request(owner, "/api/devotional")[1]
        saved_entry = next(item for item in owner_state["devotionals"] if item["id"] == entry["id"])
        saved_plan = next(item for item in owner_state["plans"] if item["id"] == plan["id"])
        saved_prayer = next(item for item in owner_state["prayers"] if item["id"] == prayer["id"])
        self.assertEqual((saved_entry["title"], saved_entry["version"]), (entry["title"], entry["version"]))
        self.assertEqual((saved_plan["title"], saved_plan["version"]), (plan["title"], plan["version"]))
        self.assertEqual((saved_prayer["title"], saved_prayer["version"], saved_prayer["answeredOn"]),
                         (prayer["title"], prayer["version"], None))
        with sqlite3.connect(self.database_path) as connection:
            receipts = connection.execute(
                "SELECT COUNT(*) FROM mutation_receipts WHERE household_id=? AND mutation_id IN (%s)"
                % ",".join("?" for _ in attempted),
                (foreign_auth["user"]["householdId"], *attempted),
            ).fetchone()[0]
        self.assertEqual(receipts, 0)

    def test_emergency_http_is_adult_only_and_household_scoped(self):
        owner, adult, child, display = self.client(), self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        password = "A disposable passphrase"
        for name, role in (("adult", "adult"), ("child", "child"), ("display", "display")):
            self.assertEqual(self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": name.title(), "username": name, "role": role,
                "password": password,
            })[0], 201)
        _, adult_auth = self.request(adult, "/api/login", {"username": "adult", "password": password})
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        _, display_auth = self.request(display, "/api/login", {"username": "display", "password": password})
        del display_auth

        for client in (child, display):
            self.assertEqual(self.request(client, "/api/emergency")[0], 403)
        status, contact = self.request(owner, "/api/emergency", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "category": "emergency_contact",
            "title": "Local emergency line", "contactName": "Household contact", "phone": "555-0182",
            "relationship": "Parent", "address": "Home",
        })
        self.assertEqual((status, contact["phone"]), (201, "555-0182"))
        self.assertEqual(self.request(adult, "/api/emergency")[1]["records"][0]["id"], contact["id"])
        self.assertEqual(self.request(child, "/api/emergency", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "category": "medical",
            "title": "Not permitted", "details": "Private details.",
        })[0], 403)

        status, medical = self.request(owner, "/api/emergency", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "category": "medical",
            "title": "Allergy information", "details": "Household-provided allergy information.",
        })
        self.assertEqual(status, 201)
        status, changed = self.request(adult, f"/api/emergency/{medical['id']}", {
            "csrf": adult_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            "category": "medical", "title": "Allergy information", "details": "Updated household-provided notes.",
        }, method="PUT")
        self.assertEqual((status, changed["version"]), (200, 2))

    def test_document_record_and_file_access_are_household_and_role_scoped(self):
        from pdf_fixtures import valid_pdf

        owner, child, display, foreign = self.client(), self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        password = "A disposable passphrase"
        for name, role in (("child", "child"), ("display", "display")):
            self.assertEqual(self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": name.title(), "username": name, "role": role,
                "password": password,
            })[0], 201)
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        self.request(display, "/api/login", {"username": "display", "password": password})
        image = small_valid_png()
        pdf = valid_pdf()
        event_status, event = self.request(owner, "/api/calendar", {
            "csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "title": "School visit",
            "start": "2026-12-10T15:00", "end": "2026-12-10T16:00",
        })
        self.assertEqual(event_status, 201)

        def foreign_write(path, fields):
            return self.request(foreign, path, {
                **fields, "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()),
            })

        status, foreign_event = foreign_write("/api/calendar", {
            "title": "Foreign household event", "start": "2035-04-06T15:00",
            "end": "2035-04-06T16:00",
        })
        self.assertEqual(status, 201)
        status, foreign_maintenance = foreign_write("/api/maintenance", {
            "title": "Foreign household maintenance", "category": "hvac",
            "dueOn": "2035-04-06", "frequency": "once",
        })
        self.assertEqual(status, 201)
        status, foreign_vehicle = foreign_write("/api/vehicles", {
            "make": "Foreign", "model": "Vehicle", "year": 2022,
            "fuel": "gasoline", "odometer": 10000,
        })
        self.assertEqual(status, 201)
        owner_targets_status, owner_targets = self.request(owner, "/api/documents/targets")
        foreign_targets_status, foreign_targets = self.request(foreign, "/api/documents/targets")
        self.assertEqual((owner_targets_status, foreign_targets_status), (200, 200))
        self.assertIn({"id": event["id"], "title": "School visit", "type": "event"}, owner_targets["targets"])
        foreign_target_ids = {target["id"] for target in foreign_targets["targets"]}
        self.assertEqual(foreign_target_ids, {foreign_event["id"], foreign_maintenance["id"], foreign_vehicle["id"]})
        self.assertNotIn(event["id"], foreign_target_ids)

        def upload(client, auth, *, title, scope, name, category="school", content=image,
                   content_type="image/png", target=None, extra_metadata=None):
            metadata = {"title": title, "description": "Household file", "category": category,
                        "accessScope": scope, "originalName": name, "contentType": content_type}
            if target:
                metadata.update({"targetType": target[0], "targetId": target[1]})
            if extra_metadata:
                metadata.update(extra_metadata)
            body = json.dumps(metadata).encode() + b"\n" + content
            req = urllib.request.Request(self.base + "/api/documents", body,
                {"Content-Type": "application/octet-stream", "X-CSRF-Token": auth["csrf"], "X-Mutation-Id": str(uuid.uuid4())},
                method="POST")
            try:
                response = client.open(req, timeout=5)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
                self.assertIn("no-store", response.headers["Cache-Control"])
                raw = response.read()
                return response.status, json.loads(raw) if raw else None

        status, family = upload(owner, owner_auth, title="School letter", scope="household", name="../../school.png",
                                target=("event", event["id"]))
        self.assertEqual(status, 201, f"document upload failed: {family}")
        self.assertEqual((status, family["originalName"], family["attachments"]),
                         (201, "school.png", [{"type": "event", "targetId": event["id"], "targetTitle": "School visit"}]))
        foreign_metadata = {"title": "Foreign household letter", "description": "Private foreign file",
                            "category": "school", "accessScope": "household",
                            "originalName": "foreign.png", "contentType": "image/png"}
        foreign_request = urllib.request.Request(
            self.base + "/api/documents", json.dumps(foreign_metadata).encode() + b"\n" + image,
            {"Content-Type": "application/octet-stream", "X-CSRF-Token": foreign_auth["csrf"],
             "X-Mutation-Id": str(uuid.uuid4())}, method="POST")
        try:
            foreign_response = foreign.open(foreign_request, timeout=5)
        except urllib.error.HTTPError as error:
            foreign_response = error
        with foreign_response:
            foreign_document_status = foreign_response.status
            foreign_document = json.loads(foreign_response.read())
        self.assertEqual(foreign_document_status, 201)
        self.assertIn(foreign_document["id"], {
            doc["id"] for doc in self.request(foreign, "/api/documents")[1]["documents"]
        })
        self.assertNotIn(foreign_document["id"], {
            doc["id"] for doc in self.request(owner, "/api/documents")[1]["documents"]
        })
        self.assertEqual(self.request(owner, f"/api/documents/{foreign_document['id']}/download")[0], 404)
        for target_type, record in (
            ("event", foreign_event),
            ("maintenance", foreign_maintenance),
            ("vehicle", foreign_vehicle),
        ):
            with self.subTest(foreign_attachment_target=target_type):
                document_root = self.database_path.parent / "documents"
                files_before = {path.name for path in document_root.iterdir()}
                with sqlite3.connect(self.database_path) as connection:
                    documents_before = connection.execute("SELECT count(*) FROM documents").fetchone()[0]
                    links_before = connection.execute("SELECT count(*) FROM document_links").fetchone()[0]
                status, _ = upload(owner, owner_auth, title="Foreign target attachment", scope="household",
                                   name="foreign-target.png", target=(target_type, record["id"]))
                self.assertEqual(status, 404)
                owner_documents = self.request(owner, "/api/documents")[1]["documents"]
                self.assertFalse(any(doc["title"] == "Foreign target attachment" for doc in owner_documents))
                with sqlite3.connect(self.database_path) as connection:
                    documents_after = connection.execute("SELECT count(*) FROM documents").fetchone()[0]
                    links_after = connection.execute("SELECT count(*) FROM document_links").fetchone()[0]
                self.assertEqual(documents_after, documents_before)
                self.assertEqual(links_after, links_before)
                self.assertEqual({path.name for path in document_root.iterdir()}, files_before)
        self.assertEqual(self.request(foreign, f"/api/documents/{family['id']}/download")[0], 404)
        self.assertEqual(self.request(foreign, f"/api/documents/{family['id']}/preview")[0], 404)
        for method, fields in (
            ("PUT", {"title": "Foreign edit", "description": "", "category": "school", "accessScope": "household"}),
            ("DELETE", {}),
        ):
            status, _ = self.request(foreign, f"/api/documents/{family['id']}", {
                **fields, "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            }, method=method)
            self.assertEqual(status, 404, f"foreign document {method} was not hidden")
            owner_record = next(doc for doc in self.request(owner, "/api/documents")[1]["documents"]
                                if doc["id"] == family["id"])
            self.assertEqual((owner_record["title"], owner_record["version"]), ("School letter", 1))
        pdf_status, school_pdf = upload(owner, owner_auth, title="School PDF", scope="household",
                                        name="school-record.pdf", content=pdf, content_type="application/pdf")
        self.assertEqual(pdf_status, 201)
        restricted_status, restricted_pdf = upload(owner, owner_auth, title="Medical PDF", scope="adults",
            category="medical", name="medical-record.pdf", content=pdf, content_type="application/pdf")
        self.assertEqual(restricted_status, 201)
        self.assertEqual(self.request(foreign, f"/api/documents/{school_pdf['id']}/preview")[0], 404)
        self.assertEqual(self.request(display, f"/api/documents/{school_pdf['id']}/preview")[0], 403)
        status, medical = upload(owner, owner_auth, title="Medical information", scope="adults", category="medical",
                                 name="medical.png")
        self.assertEqual(status, 201)
        owner_docs = self.request(owner, "/api/documents")[1]["documents"]
        self.assertEqual({doc["id"] for doc in owner_docs}, {medical["id"], family["id"], school_pdf["id"], restricted_pdf["id"]})
        child_docs = self.request(child, "/api/documents")[1]["documents"]
        self.assertEqual({doc["id"] for doc in child_docs}, {family["id"], school_pdf["id"]})
        self.assertEqual([doc["id"] for doc in self.request(foreign, "/api/documents")[1]["documents"]],
                         [foreign_document["id"]])
        foreign_search = self.request(foreign, "/api/documents/search", {
            "q": "School letter", "category": "school",
        }, headers={"X-CSRF-Token": foreign_auth["csrf"]}, method="POST")
        self.assertEqual(foreign_search[0], 200)
        self.assertEqual(foreign_search[1]["documents"], [])
        search_status, filtered = self.request(owner, "/api/documents/search", {
            "q": "School letter", "category": "school",
        }, headers={"X-CSRF-Token": owner_auth["csrf"]}, method="POST")
        self.assertEqual((search_status, [doc["id"] for doc in filtered["documents"]]), (200, [family["id"]]))
        self.assertEqual(self.request(owner, "/api/documents/search", {
            "q": "School letter",
        }, headers={"X-CSRF-Token": "invalid"}, method="POST")[0], 403)
        self.assertEqual(self.request(display, "/api/documents")[0], 403)
        self.assertEqual(self.request(child, f"/api/documents/{medical['id']}/download")[0], 404)
        self.assertEqual(self.request(child, f"/api/documents/{restricted_pdf['id']}/preview")[0], 404)
        with child.open(self.base + f"/api/documents/{family['id']}/preview", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Content-Type"], "image/png")
            self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(self.request(child, "/api/documents/targets")[0], 403)
        self.assertEqual(self.request(child, "/api/documents", {
            "csrf": child_auth["csrf"], "title": "No upload",
        })[0], 403)

        with owner.open(self.base + f"/api/documents/{family['id']}/download", timeout=5) as response:
            self.assertIn("attachment", response.headers["Content-Disposition"])
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertEqual(response.read(), image)
        with owner.open(self.base + f"/api/documents/{family['id']}/preview", timeout=5) as response:
            self.assertIn("inline", response.headers["Content-Disposition"])
            self.assertIn("sandbox", response.headers["Content-Security-Policy"])
        with child.open(self.base + f"/api/documents/{school_pdf['id']}/preview", timeout=5) as response:
            self.assertEqual(response.headers["Content-Type"], "application/pdf")
            self.assertIn("inline", response.headers["Content-Disposition"])
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")
            self.assertIn("sandbox", response.headers["Content-Security-Policy"])
            self.assertIn("frame-ancestors 'self'", response.headers["Content-Security-Policy"])
            self.assertEqual(response.read(), pdf)
        corrupt_image = bytearray(image)
        corrupt_image[image.index(b"IDAT") + 4] ^= 0xff
        bad = upload(owner, owner_auth, title="Bad content", scope="household", name="bad.png",
                     content=bytes(corrupt_image), content_type="image/png")
        self.assertEqual(bad[0], 422)
        for field_name in ("householdId", "household_id"):
            status, result = upload(owner, owner_auth, title="Scope probe", scope="adults",
                name="scope-probe.png", extra_metadata={field_name: foreign_auth["user"]["householdId"]})
            with self.subTest(upload="document", field=field_name):
                if status == 201:
                    owner_ids = {doc["id"] for doc in self.request(owner, "/api/documents")[1]["documents"]}
                    foreign_ids = {doc["id"] for doc in self.request(foreign, "/api/documents")[1]["documents"]}
                    self.assertIn(result["id"], owner_ids)
                    self.assertNotIn(result["id"], foreign_ids)
                else:
                    self.assertEqual(status, 400)

    def test_photo_record_and_file_access_are_household_and_role_scoped(self):
        owner, child, display, foreign = self.client(), self.client(), self.client(), self.client()
        owner_auth = self.setup_owner(owner)
        foreign_auth = self.setup_foreign_owner(foreign)
        password = "A disposable passphrase"
        for name, role in (("child", "child"), ("display", "display")):
            self.assertEqual(self.request(owner, "/api/members", {
                "csrf": owner_auth["csrf"], "displayName": name.title(), "username": name,
                "role": role, "password": password,
            })[0], 201)
        _, child_auth = self.request(child, "/api/login", {"username": "child", "password": password})
        self.request(display, "/api/login", {"username": "display", "password": password})
        image = small_valid_png()
        thumbnail = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x03\x01\x11\x00\x02\xff\xd9"

        def upload(*, scope="household", display_allowed=False, name="family.png", content=image,
                   content_type="image/png", extra_metadata=None):
            metadata = {"album": "Family", "caption": "Park day", "accessScope": scope,
                "displayAllowed": display_allowed, "originalName": name, "contentType": content_type,
                "fileSize": len(content), "thumbnailSize": len(thumbnail)}
            if extra_metadata:
                metadata.update(extra_metadata)
            body = json.dumps(metadata).encode() + b"\n" + content + thumbnail
            req = urllib.request.Request(self.base + "/api/photos", body,
                {"Content-Type": "application/octet-stream", "X-CSRF-Token": owner_auth["csrf"],
                 "X-Mutation-Id": str(uuid.uuid4())}, method="POST")
            try:
                response = owner.open(req, timeout=5)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
                self.assertIn("no-store", response.headers["Cache-Control"])
                raw = response.read()
                return response.status, json.loads(raw) if raw else None

        status, family = upload(display_allowed=True, name="../../family.png")
        self.assertEqual((status, family["originalName"], family["album"]), (201, "family.png", "Family"))
        status, private = upload(scope="adults", name="private.png")
        self.assertEqual(status, 201)
        foreign_metadata = {"album": "Foreign", "caption": "Private foreign photo",
            "accessScope": "household", "displayAllowed": False, "originalName": "foreign.png",
            "contentType": "image/png", "fileSize": len(image), "thumbnailSize": len(thumbnail)}
        foreign_body = json.dumps(foreign_metadata).encode() + b"\n" + image + thumbnail
        foreign_request = urllib.request.Request(self.base + "/api/photos", foreign_body,
            {"Content-Type": "application/octet-stream", "X-CSRF-Token": foreign_auth["csrf"],
             "X-Mutation-Id": str(uuid.uuid4())}, method="POST")
        try:
            foreign_response = foreign.open(foreign_request, timeout=5)
        except urllib.error.HTTPError as error:
            foreign_response = error
        with foreign_response:
            foreign_photo_status = foreign_response.status
            foreign_photo = json.loads(foreign_response.read())
        self.assertEqual(foreign_photo_status, 201)
        self.assertIn(foreign_photo["id"], {
            photo["id"] for photo in self.request(foreign, "/api/photos")[1]["photos"]
        })
        self.assertNotIn(foreign_photo["id"], {
            photo["id"] for photo in self.request(owner, "/api/photos")[1]["photos"]
        })
        self.assertEqual(self.request(owner, f"/api/photos/{foreign_photo['id']}/image")[0], 404)
        self.assertEqual({photo["id"] for photo in self.request(owner, "/api/photos")[1]["photos"]},
                         {family["id"], private["id"]})
        self.assertEqual([photo["id"] for photo in self.request(child, "/api/photos")[1]["photos"]], [family["id"]])
        self.assertEqual([photo["id"] for photo in self.request(foreign, "/api/photos")[1]["photos"]],
                         [foreign_photo["id"]])
        self.assertEqual(self.request(foreign, "/api/photos/display")[1]["photos"], [])
        self.assertEqual(self.request(foreign, f"/api/photos/{family['id']}/image")[0], 404)
        self.assertEqual(self.request(foreign, f"/api/photos/{family['id']}/thumbnail")[0], 404)
        for method, fields in (
            ("PUT", {"album": "Foreign edit", "caption": "", "accessScope": "household",
                     "displayAllowed": True, "favorite": False}),
            ("DELETE", {}),
        ):
            status, _ = self.request(foreign, f"/api/photos/{family['id']}", {
                **fields, "csrf": foreign_auth["csrf"],
                "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            }, method=method)
            self.assertEqual(status, 404, f"foreign photo {method} was not hidden")
            owner_record = next(photo for photo in self.request(owner, "/api/photos")[1]["photos"]
                                if photo["id"] == family["id"])
            self.assertEqual((owner_record["album"], owner_record["caption"], owner_record["version"]),
                             ("Family", "Park day", 1))
        self.assertEqual(self.request(display, "/api/photos")[0], 403)
        self.assertEqual([photo["id"] for photo in self.request(display, "/api/photos/display")[1]["photos"]], [family["id"]])
        self.assertEqual(self.request(child, f"/api/photos/{private['id']}/image")[0], 404)
        self.assertEqual(self.request(display, f"/api/photos/{private['id']}/thumbnail")[0], 404)
        with child.open(self.base + f"/api/photos/{family['id']}/image", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), image)
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertIn("sandbox", response.headers["Content-Security-Policy"])
        self.assertEqual(self.request(child, f"/api/photos/{family['id']}", {
            "csrf": child_auth["csrf"], "expectedVersion": 1, "album": "Hacked", "caption": "",
            "accessScope": "household", "displayAllowed": True, "favorite": False,
        }, method="PUT")[0], 403)
        settings = {"csrf": owner_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 0,
            "intervalSeconds": 25, "playbackOrder": "random"}
        foreign_settings = self.request(foreign, "/api/photos/preferences", {
            "csrf": foreign_auth["csrf"], "mutationId": str(uuid.uuid4()), "expectedVersion": 0,
            "intervalSeconds": 33, "playbackOrder": "sequential",
        }, method="PUT")
        self.assertEqual(foreign_settings,
                         (200, {"intervalSeconds": 33, "playbackOrder": "sequential", "version": 1}))
        self.assertEqual(self.request(owner, "/api/photos")[1]["preferences"],
                         {"intervalSeconds": 10, "playbackOrder": "sequential", "version": 0})
        self.assertEqual(self.request(owner, "/api/photos/preferences", settings, method="PUT"),
                         (200, {"intervalSeconds": 25, "playbackOrder": "random", "version": 1}))
        self.assertEqual(self.request(child, "/api/photos/preferences", {
            **settings, "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()),
        }, method="PUT")[0], 403)
        owner_search = self.request(owner, "/api/photos/search", {"q": "Park", "album": "Family"},
            headers={"X-CSRF-Token": owner_auth["csrf"]}, method="POST")
        self.assertEqual((owner_search[0], {photo["id"] for photo in owner_search[1]["photos"]}),
                         (200, {family["id"], private["id"]}))
        foreign_search = self.request(foreign, "/api/photos/search", {"q": "Park", "album": "Family"},
            headers={"X-CSRF-Token": foreign_auth["csrf"]}, method="POST")
        self.assertEqual((foreign_search[0], foreign_search[1]["photos"]), (200, []))
        self.assertEqual(self.request(owner, "/api/photos/search", {"q": "Park", "extra": "bad"},
            headers={"X-CSRF-Token": owner_auth["csrf"]}, method="POST")[0], 422)
        for field_name in ("householdId", "household_id"):
            status, result = upload(scope="adults", name="scope-probe.png",
                extra_metadata={field_name: foreign_auth["user"]["householdId"]})
            with self.subTest(upload="photo", field=field_name):
                if status == 201:
                    owner_ids = {photo["id"] for photo in self.request(owner, "/api/photos")[1]["photos"]}
                    foreign_ids = {photo["id"] for photo in self.request(foreign, "/api/photos")[1]["photos"]}
                    self.assertIn(result["id"], owner_ids)
                    self.assertNotIn(result["id"], foreign_ids)
                else:
                    self.assertEqual(status, 400)

    def test_invitation_claim_and_parent_pin_managed_profile_switch(self):
        owner = self.client()
        login = self.setup_owner(owner)
        status, invitation = self.request(owner, "/api/invitations", {
            "csrf": login["csrf"], "role": "child",
        })
        self.assertEqual(status, 201)
        self.assertTrue(invitation["code"])
        self.assertEqual(self.request(owner, "/api/invitations", {
            "csrf": login["csrf"], "role": "admin",
        })[0], 403)
        status, revoked_invite = self.request(owner, "/api/invitations", {
            "csrf": login["csrf"], "role": "display",
        })
        self.assertEqual(status, 201)
        listed = self.request(owner, "/api/invitations")[1]["invitations"]
        self.assertEqual({invite["status"] for invite in listed}, {"active"})
        self.assertTrue(all("code" not in invite for invite in listed))
        status, revoked = self.request(owner, f"/api/invitations/{revoked_invite['id']}", {
            "csrf": login["csrf"],
        }, method="DELETE")
        self.assertEqual((status, revoked["revoked"]), (200, True))
        self.assertEqual(self.request(self.client(), "/api/invitations/redeem", {
            "code": revoked_invite["code"], "username": "revoked-user",
            "displayName": "Revoked User", "password": "Revoked-user-passphrase",
        })[0], 404)
        invited = self.client()
        status, claimed = self.request(invited, "/api/invitations/redeem", {
            "code": invitation["code"], "username": "invited-child",
            "displayName": "Invited Child", "password": "Invited-child-passphrase",
        })
        self.assertEqual((status, claimed["user"]["role"]), (200, "child"))
        self.assertFalse(claimed["user"]["managedProfile"])
        self.assertEqual(self.request(self.client(), "/api/invitations/redeem", {
            "code": invitation["code"], "username": "replay-child",
            "displayName": "Replay Child", "password": "Replay-child-passphrase",
        })[0], 404)

        status, pin_result = self.request(owner, "/api/parent-pin", {
            "csrf": login["csrf"], "pin": "539182",
        }, method="PUT")
        self.assertEqual((status, pin_result["configured"]), (200, True))
        status, managed = self.request(owner, "/api/members/managed-child", {
            "csrf": login["csrf"], "displayName": "Managed Sam", "color": "#54768C", "avatar": "fox",
        })
        self.assertEqual((status, managed["role"], managed["managedProfile"]), (201, "child", True))

        from app.security import hash_password
        with sqlite3.connect(self.database_path) as con:
            username = con.execute("SELECT username FROM users WHERE id=?", (managed["id"],)).fetchone()[0]
            con.execute("UPDATE users SET password_hash=? WHERE id=?",
                        (hash_password("known-managed-passphrase"), managed["id"]))
        status, _ = self.request(self.client(), "/api/login", {
            "username": username, "password": "known-managed-passphrase",
        })
        self.assertEqual(status, 401)

        status, _ = self.request(owner, "/api/profiles/switch", {
            "csrf": login["csrf"], "targetId": managed["id"], "pin": "000000",
        })
        self.assertEqual(status, 403)
        foreign = self.client()
        foreign_login = self.setup_foreign_owner(foreign)
        self.assertEqual(self.request(foreign, "/api/parent-pin", {
            "csrf": foreign_login["csrf"], "pin": "864209",
        }, method="PUT")[0], 200)
        status, foreign_managed = self.request(foreign, "/api/members/managed-child", {
            "csrf": foreign_login["csrf"], "displayName": "Foreign Managed Sam",
        })
        self.assertEqual(status, 201)
        status, foreign_switched = self.request(foreign, "/api/profiles/switch", {
            "csrf": foreign_login["csrf"], "targetId": foreign_managed["id"], "pin": "864209",
        })
        self.assertEqual((status, foreign_switched["user"]["id"], foreign_switched["user"]["role"]),
                         (200, foreign_managed["id"], "child"))
        status, foreign_returned = self.request(foreign, "/api/profiles/switch", {
            "csrf": foreign_switched["csrf"], "returnToParent": True, "pin": "864209",
        })
        self.assertEqual((status, foreign_returned["user"]["id"], foreign_returned["user"]["role"]),
                         (200, foreign_login["user"]["id"], "owner"))
        self.assertEqual(self.request(owner, "/api/profiles/switch", {
            "csrf": login["csrf"], "targetId": foreign_managed["id"], "pin": "539182",
        })[0], 404)
        self.assertEqual(self.request(owner, "/api/me")[1]["user"]["id"], login["user"]["id"])
        status, switched = self.request(owner, "/api/profiles/switch", {
            "csrf": login["csrf"], "targetId": managed["id"], "pin": "539182",
        })
        self.assertEqual((status, switched["user"]["id"], switched["user"]["role"]),
                         (200, managed["id"], "child"))
        self.assertTrue(switched["user"]["canReturnToParent"])
        self.assertEqual(self.request(owner, "/api/budget")[0], 403)
        status, returned = self.request(owner, "/api/profiles/switch", {
            "csrf": switched["csrf"], "returnToParent": True, "pin": "539182",
        })
        self.assertEqual((status, returned["user"]["role"], returned["user"]["canReturnToParent"]),
                         (200, "owner", False))
