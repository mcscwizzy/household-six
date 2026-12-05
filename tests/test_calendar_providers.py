import hashlib
import unittest
from urllib.parse import parse_qs, urlsplit
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.parse import parse_qs

from app import calendar_providers
from app import database
from app.calendar_subscriptions import FeedFetchError, calendar_service_read_ics


class ProviderHTTPResponse:
    def __init__(self, status=200, body=b'{"items":[]}', headers=None):
        self.status = status
        self.body = body
        self.headers = {key.lower(): value for key, value in
                        (headers or {"Content-Type": "application/json"}).items()}

    def getheader(self, name):
        return self.headers.get(name.lower())

    def read(self, limit=-1):
        return self.body[:limit]


class ProviderHTTPConnection:
    def __init__(self, response):
        self.response = response
        self.closed = False
        self.request_args = None

    def request(self, method, target, body=None, headers=None):
        self.request_args = (method, target, body, headers)

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class CalendarProviderAdapterTest(unittest.TestCase):
    def test_pkce_s256_matches_rfc7636_reference_vector(self):
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        self.assertEqual(
            calendar_providers._pkce_challenge(verifier),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
        )

    def test_oauth_state_lookup_uses_keyed_domain_separated_digest(self):
        state = "household-six-oauth-state-test-vector-0123456789abcdef"
        with patch.dict("os.environ", {
            "CALENDAR_PROVIDER_CREDENTIALS_KEY": "62" * 32,
        }, clear=True):
            self.assertEqual(
                calendar_providers._oauth_state_lookup_hash(state),
                "88ac919eb66e3950d1ac4d71db57fc64d6502e6297bad01314175d7f90053d27",
            )
            self.assertNotEqual(
                calendar_providers._oauth_state_lookup_hash(state),
                hashlib.sha256(state.encode("ascii")).hexdigest(),
            )

    def test_provider_configuration_is_opt_in_and_redirect_origins_are_trusted(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(calendar_providers.provider_configuration("google"))
        with patch.dict("os.environ", {
            "CALENDAR_GOOGLE_ENABLED": "true", "GOOGLE_CALENDAR_CLIENT_ID": "public-client",
            "GOOGLE_CALENDAR_CLIENT_SECRET": "private-client-secret",
        }, clear=True):
            self.assertIsNone(calendar_providers.provider_configuration("google"))
        with patch.dict("os.environ", {
            "CALENDAR_GOOGLE_ENABLED": "true", "GOOGLE_CALENDAR_CLIENT_ID": "public-client",
            "GOOGLE_CALENDAR_CLIENT_SECRET": "private-client-secret",
            "CALENDAR_PROVIDER_CREDENTIALS_KEY": "66" * 32,
        }, clear=True):
            self.assertEqual(calendar_providers.provider_configuration("google"), {
                "client_id": "public-client", "client_secret": "private-client-secret",
            })
            self.assertEqual(calendar_providers.provider_redirect_uri(
                "google", "http://127.0.0.1:18763"), "http://127.0.0.1:18763/api/calendar/providers/google/callback")
            with self.assertRaises(Exception):
                calendar_providers.provider_redirect_uri("google", "http://household.example")
            with self.assertRaises(Exception):
                calendar_providers.provider_redirect_uri("google", "https://household.example/untrusted")

    def test_authorization_urls_use_read_only_scopes_and_pkce_state(self):
        google = urlsplit(calendar_providers.provider_authorization_url(
            "google", "google-client", "https://house.example/api/calendar/oauth/google/callback",
            "s" * 43, "c" * 43))
        google_query = parse_qs(google.query)
        self.assertEqual(google.scheme, "https")
        self.assertEqual(google.netloc, "accounts.google.com")
        self.assertEqual(google_query["state"], ["s" * 43])
        self.assertEqual(google_query["code_challenge"], ["c" * 43])
        self.assertEqual(google_query["code_challenge_method"], ["S256"])
        self.assertEqual(google_query["access_type"], ["offline"])
        self.assertIn("https://www.googleapis.com/auth/calendar.readonly", google_query["scope"][0])
        self.assertEqual(google_query["redirect_uri"], [
            "https://house.example/api/calendar/oauth/google/callback",
        ])

        microsoft = urlsplit(calendar_providers.provider_authorization_url(
            "microsoft", "microsoft-client", "https://house.example/api/calendar/oauth/microsoft/callback",
            "t" * 43, "d" * 43))
        ms_query = parse_qs(microsoft.query)
        self.assertEqual(microsoft.netloc, "login.microsoftonline.com")
        self.assertEqual(ms_query["state"], ["t" * 43])
        self.assertEqual(ms_query["code_challenge"], ["d" * 43])
        self.assertEqual(ms_query["code_challenge_method"], ["S256"])
        self.assertEqual(set(ms_query["scope"][0].split()), {"offline_access", "Calendars.ReadBasic"})

    def test_google_event_snapshot_converts_timed_and_all_day_events(self):
        body = calendar_providers.google_events_to_ics([
            {
                "id": "school-event-1", "summary": "School, concert; Saturday",
                "description": "Bring a\nfolding chair", "location": "Main gym",
                "start": {"dateTime": "2027-01-02T09:00:00-06:00"},
                "end": {"dateTime": "2027-01-02T10:30:00-06:00"},
            },
            {
                "id": "birthday-1", "summary": "Grandma\u2019s birthday",
                "start": {"date": "2027-01-03"}, "end": {"date": "2027-01-04"},
            },
        ], target_timezone="America/Chicago")
        records = calendar_service_read_ics(body.decode("utf-8"), "America/Chicago")
        self.assertEqual(len(records), 2)
        self.assertTrue(records[0][0].startswith("google-"))
        self.assertEqual(records[0][1]["title"], "School, concert; Saturday")
        self.assertEqual(records[0][1]["details"], "Bring a folding chair")
        self.assertEqual(records[0][1]["start"], "2027-01-02T09:00:00")
        self.assertEqual(records[0][1]["end"], "2027-01-02T10:30:00")
        self.assertTrue(records[1][1]["allDay"])
        self.assertEqual(records[1][1]["start"], "2027-01-03")
        self.assertEqual(records[1][1]["end"], "2027-01-04")

    def test_microsoft_event_snapshot_converts_graph_calendar_view_records(self):
        body = calendar_providers.microsoft_events_to_ics([
            {
                "id": "AAMk-opaque", "subject": "Parent conference",
                "bodyPreview": "Room 12", "location": {"displayName": "School"},
                "start": {"dateTime": "2027-02-01T16:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2027-02-01T16:45:00.0000000", "timeZone": "UTC"},
                "isAllDay": False,
            },
            {
                "id": "AAMk-cancelled", "subject": "Cancelled", "isCancelled": True,
                "start": {"dateTime": "2027-02-03T00:00:00", "timeZone": "UTC"},
                "end": {"dateTime": "2027-02-04T00:00:00", "timeZone": "UTC"},
                "isAllDay": True,
            },
        ], target_timezone="America/Chicago")
        records = calendar_service_read_ics(body.decode("utf-8"), "America/Chicago")
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0][0].startswith("microsoft-"))
        self.assertEqual(records[0][1]["title"], "Parent conference")
        self.assertEqual(records[0][1]["details"], "Room 12")
        self.assertEqual(records[0][1]["start"], "2027-02-01T10:00:00")
        self.assertEqual(records[0][1]["end"], "2027-02-01T10:45:00")

    def test_provider_snapshot_rejects_missing_or_oversized_data(self):
        with self.assertRaises(FeedFetchError):
            calendar_providers.google_events_to_ics([{"summary": "no id"}])
        with self.assertRaises(FeedFetchError):
            calendar_providers.microsoft_events_to_ics([{"id": "id"}])
        too_many = [{"id": f"event-{index}", "summary": "event",
                     "start": {"date": "2027-01-01"}, "end": {"date": "2027-01-02"}}
                    for index in range(5001)]
        with self.assertRaises(FeedFetchError) as rejected:
            calendar_providers.google_events_to_ics(too_many)
        self.assertEqual(rejected.exception.code, "too_large")

    def test_provider_api_uses_pinned_https_transport_and_rejects_redirects(self):
        connection = ProviderHTTPConnection(ProviderHTTPResponse())
        calls = []

        def factory(host, address, timeout, context):
            calls.append((host, address, timeout, context))
            return connection

        result = calendar_providers.provider_json_request(
            "google", "https://www.googleapis.com/calendar/v3/users/me/calendarList",
            resolver=lambda host: ["8.8.8.8"], connection_factory=factory)
        self.assertEqual(result, {"items": []})
        self.assertEqual(calls[0][0:2], ("www.googleapis.com", "8.8.8.8"))
        self.assertEqual(connection.request_args[0:2], ("GET", "/calendar/v3/users/me/calendarList"))
        self.assertTrue(connection.closed)

        redirect = ProviderHTTPConnection(ProviderHTTPResponse(
            302, b"", {"location": "https://attacker.example/steal", "content-type": "application/json"}))
        with self.assertRaises(FeedFetchError) as rejected:
            calendar_providers.provider_json_request(
                "google", "https://www.googleapis.com/calendar/v3/users/me/calendarList",
                resolver=lambda host: ["8.8.8.8"], connection_factory=lambda *_args: redirect)
        self.assertEqual(rejected.exception.code, "redirect")
        self.assertTrue(redirect.closed)

        with self.assertRaises(FeedFetchError):
            calendar_providers.provider_json_request(
                "google", "https://attacker.example/calendar/v3/users/me/calendarList",
                resolver=lambda _host: self.fail("untrusted host must be rejected before DNS"))

    def test_oauth_code_exchange_uses_the_fixed_token_endpoint_and_pkce_verifier(self):
        observed = {}

        def request(provider, url, **kwargs):
            observed.update(provider=provider, url=url, **kwargs)
            return {"access_token": "access-value", "refresh_token": "refresh-value",
                    "expires_in": 3600, "token_type": "Bearer"}

        redirect_uri = "https://house.example/api/calendar/providers/google/callback"
        with patch.dict("os.environ", {
            "CALENDAR_GOOGLE_ENABLED": "true", "GOOGLE_CALENDAR_CLIENT_ID": "client-id",
            "GOOGLE_CALENDAR_CLIENT_SECRET": "client-secret",
            "CALENDAR_PROVIDER_CREDENTIALS_KEY": "63" * 32,
            "APP_URL": "https://house.example",
        }), patch.object(calendar_providers, "provider_json_request", side_effect=request):
            tokens = calendar_providers.exchange_authorization_code(
                "google", "one-time-code", "v" * 43, redirect_uri,
                now=datetime(2026, 12, 3, tzinfo=timezone.utc))
        self.assertEqual(tokens["access_token"], "access-value")
        self.assertEqual(tokens["refresh_token"], "refresh-value")
        self.assertEqual(observed["provider"], "google")
        self.assertEqual(observed["url"], "https://oauth2.googleapis.com/token")
        fields = parse_qs(observed["body"].decode("ascii"))
        self.assertEqual(fields["code"], ["one-time-code"])
        self.assertEqual(fields["code_verifier"], ["v" * 43])
        self.assertEqual(fields["client_secret"], ["client-secret"])
        self.assertEqual(fields["grant_type"], ["authorization_code"])
        self.assertEqual(observed["headers"]["Content-Type"], "application/x-www-form-urlencoded")

    def test_google_calendar_selection_and_event_pages_are_bounded_and_read_only(self):
        seen = []
        calendar_pages = [
            {"items": [{"id": "primary", "summary": "Family"}], "nextPageToken": "next-page"},
            {"items": [{"id": "school@example.test", "summary": "School"}]},
        ]
        event_pages = [
            {"items": [{"id": "g-1", "summary": "Concert",
                         "start": {"dateTime": "2027-01-02T09:00:00-06:00"},
                         "end": {"dateTime": "2027-01-02T10:00:00-06:00"}}],
             "nextPageToken": "event-page"},
            {"items": [{"id": "g-2", "summary": "Canceled", "status": "cancelled",
                         "start": {"dateTime": "2027-01-03T09:00:00-06:00"},
                         "end": {"dateTime": "2027-01-03T10:00:00-06:00"}}]},
        ]

        def request(provider, url, *, headers=None, **_kwargs):
            self.assertEqual(provider, "google")
            self.assertEqual(headers["Authorization"], "Bearer provider-access-token")
            seen.append(url)
            if "/calendarList" in url:
                return calendar_pages.pop(0)
            return event_pages.pop(0)

        calendars = calendar_providers.provider_calendar_list(
            "google", "provider-access-token", requester=request)
        self.assertEqual(calendars, [{"id": "primary", "name": "Family"},
                                     {"id": "school@example.test", "name": "School"}])
        snapshot = calendar_providers.provider_calendar_events(
            "google", "provider-access-token", "primary", "America/Chicago",
            now=datetime(2027, 1, 1, tzinfo=timezone.utc), requester=request)
        records = calendar_service_read_ics(snapshot.decode("utf-8"), "America/Chicago")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][1]["start"], "2027-01-02T09:00:00")
        self.assertEqual(len(seen), 4)
        self.assertTrue(any("pageToken=next-page" in url for url in seen))
        self.assertTrue(any("pageToken=event-page" in url for url in seen))
        self.assertTrue(any("timeMin=" in url and "timeMax=" in url and "singleEvents=true" in url
                            for url in seen))

    def test_microsoft_calendar_pagination_rejects_a_foreign_next_link(self):
        calls = []

        def request(provider, url, **_kwargs):
            calls.append(url)
            return {"value": [{"id": "calendar-id", "name": "Family"}],
                    "@odata.nextLink": "https://attacker.example/v1.0/me/calendars?page=2"}

        with self.assertRaises(FeedFetchError):
            calendar_providers.provider_calendar_list(
                "microsoft", "provider-access-token", requester=request)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].split("/", 3)[2], "graph.microsoft.com")

    def test_microsoft_calendar_view_requests_utc_for_timezone_conversion(self):
        observed = []

        def request(provider, url, *, headers=None, **_kwargs):
            observed.append((provider, url, headers or {}))
            return {"value": [{
                "id": "meeting-1", "subject": "Family meeting", "isAllDay": False,
                "start": {"dateTime": "2027-02-01T16:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2027-02-01T17:00:00.0000000", "timeZone": "UTC"},
            }]}

        snapshot = calendar_providers.provider_calendar_events(
            "microsoft", "provider-access-token", "calendar-id", "America/Chicago",
            now=datetime(2027, 2, 1, tzinfo=timezone.utc), requester=request)
        self.assertEqual(observed[0][0], "microsoft")
        self.assertEqual(observed[0][2].get("Prefer"), 'outlook.timezone="UTC"')
        records = calendar_service_read_ics(snapshot.decode("utf-8"), "America/Chicago")
        self.assertEqual(records[0][1]["start"], "2027-02-01T10:00:00")


class CalendarProviderMigrationTest(unittest.TestCase):
    def test_provider_migration_adds_scoped_token_and_oauth_state_storage(self):
        from alembic import command, config

        with tempfile.TemporaryDirectory(prefix="household-six-calendar-providers-") as temp:
            path = Path(temp) / "household.sqlite3"
            database.migrate(path)
            engine = database.engine(path)
            migration_settings = config.Config()
            migration_settings.set_main_option(
                "script_location", str(database.ROOT / "app" / "db_migrations"))
            with engine.begin() as connection:
                tables = {row[0] for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'").all()}
                versions = {row[0] for row in connection.exec_driver_sql(
                    "SELECT version FROM schema_migrations").all()}
                subscription_columns = {row[1] for row in connection.exec_driver_sql(
                    "PRAGMA table_info(calendar_subscriptions)").all()}
            self.assertIn("calendar_provider_accounts", tables)
            self.assertIn("calendar_oauth_states", tables)
            self.assertIn(47, versions)
            self.assertTrue({"provider_account_id", "external_calendar_id"} <= subscription_columns)

            with engine.begin() as connection:
                connection.exec_driver_sql("""INSERT INTO households(id,name,timezone)
                    VALUES('provider-home','Provider home','UTC'),('provider-other','Other','UTC')""")
                connection.exec_driver_sql("""INSERT INTO users
                    (id,household_id,username,password_hash,display_name,role)
                    VALUES('provider-owner','provider-home','provider-owner','hash','Owner','owner'),
                          ('provider-other-owner','provider-other','provider-other-owner','hash','Owner','owner')""")
                connection.exec_driver_sql("""INSERT INTO calendar_provider_accounts
                    (id,household_id,provider,display_name,token_ciphertext,expires_at,created_by)
                    VALUES('google-account','provider-home','google','Google account',zeroblob(29),
                           '2027-01-01T00:00:00Z','provider-owner')""")
                connection.exec_driver_sql("""INSERT INTO calendar_provider_accounts
                    (id,household_id,provider,display_name,token_ciphertext,expires_at,created_by)
                    VALUES('google-account-other','provider-other','google','Google account',zeroblob(29),
                           '2027-01-01T00:00:00Z','provider-other-owner')""")
                with self.assertRaises(Exception):
                    connection.exec_driver_sql("""INSERT INTO calendar_subscriptions
                        (id,household_id,calendar_id,name,source_url,source_type,provider_account_id,
                         external_calendar_id,status,next_sync_at,created_by)
                        VALUES('wrong-provider','provider-home',
                            (SELECT id FROM calendars WHERE household_id='provider-home' AND is_default=1),
                            'Wrong provider','https://graph.microsoft.com/v1.0','microsoft',
                            'google-account','calendar-id','pending','2027-01-01T00:00:00Z','provider-owner')""")
                with self.assertRaises(Exception):
                    connection.exec_driver_sql("""INSERT INTO calendar_subscriptions
                        (id,household_id,calendar_id,name,source_url,source_type,provider_account_id,
                         external_calendar_id,status,next_sync_at,created_by)
                        VALUES('foreign-provider','provider-home',
                            (SELECT id FROM calendars WHERE household_id='provider-home' AND is_default=1),
                            'Foreign account','https://www.googleapis.com/calendar/v3','google',
                            'google-account-other','calendar-id','pending','2027-01-01T00:00:00Z','provider-owner')""")
                with self.assertRaises(Exception):
                    connection.exec_driver_sql("""INSERT INTO calendar_provider_accounts
                        (id,household_id,provider,display_name,token_ciphertext,expires_at,created_by)
                        VALUES('duplicate-google','provider-home','google','Google account',zeroblob(29),
                               '2027-01-01T00:00:00Z','provider-owner')""")

            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                migration_settings.attributes["connection"] = connection
                with self.assertRaisesRegex(RuntimeError, "connected accounts"):
                    command.downgrade(migration_settings, "046_caldav_read_only_sources")
                connection.rollback()
            with engine.connect() as connection:
                self.assertEqual(connection.exec_driver_sql(
                    "SELECT max(version) FROM schema_migrations").scalar_one(), 50)
                self.assertEqual(connection.exec_driver_sql(
                    "SELECT count(*) FROM calendar_provider_accounts").scalar_one(), 2)

            database.engine.cache_clear()

    def test_expired_provider_tokens_refresh_and_keep_the_original_refresh_token(self):
        with tempfile.TemporaryDirectory(prefix="household-six-provider-refresh-") as temp:
            path = Path(temp) / "household.sqlite3"
            database.migrate(path)
            engine = database.engine(path)
            with engine.begin() as connection:
                connection.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','UTC')")
                connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,
                    display_name,role) VALUES('owner','home','owner','hash','Owner','owner')""")
            user = {"id": "owner", "household_id": "home", "role": "owner"}
            original = {"access_token": "old-access", "refresh_token": "keep-refresh",
                        "expires_at": "2026-12-03T00:00:00+00:00", "token_type": "Bearer"}
            now = datetime(2026, 12, 3, 1, tzinfo=timezone.utc)
            with patch.dict("os.environ", {
                "CALENDAR_PROVIDER_CREDENTIALS_KEY": "64" * 32,
                "CALENDAR_GOOGLE_ENABLED": "true",
                "GOOGLE_CALENDAR_CLIENT_ID": "client",
                "GOOGLE_CALENDAR_CLIENT_SECRET": "secret",
            }):
                account = calendar_providers.save_provider_account(engine, user, "google", original)
                with patch.object(calendar_providers, "provider_json_request", return_value={
                    "access_token": "new-access", "expires_in": 3600, "token_type": "Bearer",
                }) as request:
                    access = calendar_providers.provider_access_token(
                        engine, "home", account["id"], "google", now=now)
                self.assertEqual(access, "new-access")
                self.assertEqual(request.call_count, 1)
                stored = calendar_providers.provider_tokens_for_account(
                    engine, "home", account["id"], "google")
                self.assertEqual(stored["refresh_token"], "keep-refresh")
                self.assertEqual(stored["access_token"], "new-access")
            database.engine.cache_clear()

    def test_provider_tokens_and_oauth_state_are_encrypted_and_session_bound(self):
        with tempfile.TemporaryDirectory(prefix="household-six-provider-state-") as temp:
            path = Path(temp) / "household.sqlite3"
            database.migrate(path)
            engine = database.engine(path)
            with engine.begin() as connection:
                connection.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','UTC')")
                connection.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('other','Other','UTC')")
                connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,
                    display_name,role) VALUES('owner','home','owner','hash','Owner','owner')""")
                connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,
                    display_name,role) VALUES('other-owner','other','other-owner','hash','Other Owner','owner')""")
            owner = {"id": "owner", "household_id": "home", "role": "owner"}
            moment = datetime(2026, 12, 3, tzinfo=timezone.utc)
            tokens = {"access_token": "private-access-token", "refresh_token": "private-refresh-token",
                      "expires_at": "2026-12-03T01:00:00Z", "token_type": "Bearer"}
            with patch.dict("os.environ", {"CALENDAR_PROVIDER_CREDENTIALS_KEY": "62" * 32}):
                encrypt = getattr(calendar_providers, "encrypt_provider_tokens")
                decrypt = getattr(calendar_providers, "decrypt_provider_tokens")
                ciphertext = encrypt("account", "home", "google", tokens)
                self.assertNotIn(b"private-access-token", ciphertext)
                self.assertEqual(decrypt(ciphertext, "account", "home", "google"), tokens)
                with self.assertRaises(Exception):
                    decrypt(ciphertext, "account", "other", "google")
                with self.assertRaises(Exception):
                    encrypt("account", "home", "google", {
                        **tokens, "expires_at": "2026-12-03T01:00:00"})

                create_state = getattr(calendar_providers, "create_oauth_state")
                consume_state = getattr(calendar_providers, "consume_oauth_state")
                state, verifier, challenge = create_state(
                    engine, owner, "a" * 64, "google", now=moment)
                self.assertEqual(len(state), 43)
                self.assertEqual(len(challenge), 43)
                self.assertEqual(calendar_providers._pkce_challenge(verifier), challenge)
                with engine.connect() as connection:
                    stored = connection.exec_driver_sql(
                        "SELECT state_hash,verifier_ciphertext FROM calendar_oauth_states").mappings().one()
                self.assertEqual(len(stored["state_hash"]), 64)
                self.assertNotIn(state.encode(), stored["state_hash"].encode())
                self.assertNotIn(verifier.encode(), stored["verifier_ciphertext"])
                self.assertIsNone(consume_state(
                    engine, state, "google", owner, "b" * 64, now=moment + timedelta(seconds=1)))
                self.assertIsNone(consume_state(
                    engine, "é" * 32, "google", owner, "a" * 64, now=moment + timedelta(seconds=1)))
                with patch.dict("os.environ", {"CALENDAR_PROVIDER_CREDENTIALS_KEY": "63" * 32}):
                    self.assertIsNone(consume_state(
                        engine, state, "google", owner, "a" * 64, now=moment + timedelta(seconds=1)))
                self.assertEqual(consume_state(
                    engine, state, "google", owner, "a" * 64, now=moment + timedelta(seconds=1)), verifier)
                self.assertIsNone(consume_state(
                    engine, state, "google", owner, "a" * 64, now=moment + timedelta(seconds=2)))
                save_account = getattr(calendar_providers, "save_provider_account")
                load_accounts = getattr(calendar_providers, "load_provider_accounts")
                load_tokens = getattr(calendar_providers, "provider_tokens_for_account")
                account = save_account(engine, {**owner, "role": "owner"}, "google", tokens)
                self.assertEqual(account["provider"], "google")
                self.assertNotIn("token", account)
                self.assertEqual(load_accounts(engine, owner)["providers"][0]["id"], account["id"])
                self.assertEqual(load_tokens(engine, "home", account["id"], "google"), tokens)
                refreshed = {**tokens, "access_token": "replacement-access-token",
                             "refresh_token": None, "expires_at": "2026-12-03T02:00:00Z"}
                account_update = save_account(engine, owner, "google", refreshed)
                self.assertEqual(account_update["id"], account["id"])
                self.assertEqual(load_tokens(engine, "home", account["id"], "google")["refresh_token"],
                                 tokens["refresh_token"])
                child = {"id": "child", "household_id": "home", "role": "child"}
                with self.assertRaises(Exception):
                    save_account(engine, child, "microsoft", tokens)
                other = {"id": "other-owner", "household_id": "other", "role": "owner"}
                self.assertEqual(load_accounts(engine, other)["providers"], [])
                with self.assertRaises(calendar_providers.DomainError):
                    load_tokens(engine, "other", account["id"], "google")
                with self.assertRaises(calendar_providers.DomainError):
                    calendar_providers.disconnect_provider_account(engine, other, account["id"])
                self.assertEqual(load_tokens(engine, "home", account["id"], "google"), {
                    "access_token": "replacement-access-token",
                    "refresh_token": "private-refresh-token",
                    "expires_at": "2026-12-03T02:00:00Z",
                    "token_type": "Bearer",
                })
                create_state(engine, owner, "c" * 64, "google", now=moment)
                calendar_providers.disconnect_provider_account(engine, {**owner, "role": "owner"}, account["id"])
                with engine.connect() as connection:
                    account_count = connection.exec_driver_sql(
                        "SELECT count(*) FROM calendar_provider_accounts WHERE household_id='home'").scalar_one()
                    state_count = connection.exec_driver_sql(
                        "SELECT count(*) FROM calendar_oauth_states WHERE household_id='home'").scalar_one()
                self.assertEqual(account_count, 0)
                self.assertEqual(state_count, 0)
            database.engine.cache_clear()


if __name__ == "__main__":
    unittest.main()
