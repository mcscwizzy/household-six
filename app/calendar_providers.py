"""Read-only event and OAuth helpers for optional calendar API providers."""
from datetime import date, datetime, timedelta, timezone
import base64
import hashlib
import hmac
import http.client
import json
import os
import queue
import re
import secrets
import ssl
import threading
from urllib.parse import quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from app import calendar_subscriptions
from app.calendar_subscriptions import FeedFetchError, MAX_FEED_BYTES, MAX_FEED_EVENTS
from app.mutations import DomainError


GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
MICROSOFT_AUTH_ENDPOINT = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
MICROSOFT_TOKEN_ENDPOINT = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
MICROSOFT_SCOPES = "offline_access Calendars.ReadBasic"
MAX_PROVIDER_FIELD = 4096
OAUTH_STATE_TTL_SECONDS = 600
MAX_OAUTH_STATES = 1000
_PROVIDER_REFRESH_LOCK = threading.Lock()


def _allowed_provider_url(provider, url):
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme != "https" or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443) or parsed.fragment or len(parsed.query) > 4096):
            raise ValueError
        if provider == "google":
            allowed = ((host == "oauth2.googleapis.com" and parsed.path == "/token")
                       or (host == "www.googleapis.com" and parsed.path.startswith("/calendar/v3/")))
        elif provider == "microsoft":
            allowed = ((host == "login.microsoftonline.com"
                        and parsed.path == "/common/oauth2/v2.0/token")
                       or (host == "graph.microsoft.com" and parsed.path.startswith("/v1.0/")))
        else:
            allowed = False
        if not allowed:
            raise ValueError
    except Exception:
        raise FeedFetchError("invalid_url") from None


def provider_configuration(provider):
    if provider not in {"google", "microsoft"}:
        return None
    prefix = "GOOGLE" if provider == "google" else "MICROSOFT"
    flag = os.environ.get(f"CALENDAR_{prefix}_ENABLED", "false").strip().lower()
    client_id = os.environ.get(f"{prefix}_CALENDAR_CLIENT_ID", "")
    client_secret = os.environ.get(f"{prefix}_CALENDAR_CLIENT_SECRET", "")
    if (flag != "true" or not 1 <= len(client_id) <= 512 or not 1 <= len(client_secret) <= 2048
            or any(ord(character) < 0x20 or ord(character) == 0x7f for character in client_id + client_secret)):
        return None
    try:
        _provider_key()
    except DomainError:
        return None
    return {"client_id": client_id, "client_secret": client_secret}


def provider_redirect_uri(provider, app_url=None):
    if provider not in {"google", "microsoft"}:
        raise DomainError(404, "That calendar provider was not found.")
    base = app_url if app_url is not None else os.environ.get("APP_URL", "")
    if not isinstance(base, str) or not 1 <= len(base) <= 2048:
        raise DomainError(503, "Calendar provider connections are not configured.")
    try:
        parsed = urlsplit(base)
        host = parsed.hostname
        if (parsed.username is not None or parsed.password is not None or not host or parsed.query
                or parsed.fragment or parsed.path not in {"", "/"}):
            raise ValueError
        loopback = host.lower() in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
            raise ValueError
        authority = parsed.netloc.rstrip("/")
        if not authority:
            raise ValueError
    except Exception:
        raise DomainError(503, "Calendar provider connections are not configured.") from None
    return f"{parsed.scheme}://{authority}/api/calendar/providers/{provider}/callback"


def _require_provider_configuration(provider):
    configuration = provider_configuration(provider)
    if not configuration:
        raise DomainError(404, "That calendar provider was not found.")
    return configuration


def _token_response(provider, response, *, now=None, refresh_allowed=False):
    if not isinstance(response, dict):
        raise FeedFetchError("invalid_response")
    access = response.get("access_token")
    refresh = response.get("refresh_token")
    token_type = response.get("token_type")
    expires_in = response.get("expires_in")
    if (not isinstance(access, str) or not 1 <= len(access) <= 16384
            or (refresh is not None and (not isinstance(refresh, str) or not 1 <= len(refresh) <= 16384))
            or (refresh is None and not refresh_allowed)
            or not isinstance(token_type, str) or token_type.lower() != "bearer"
            or type(expires_in) is not int or not 1 <= expires_in <= 31_536_000):
        raise FeedFetchError("invalid_response")
    if any(ord(character) < 0x20 or ord(character) == 0x7f for character in access + (refresh or "")):
        raise FeedFetchError("invalid_response")
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        raise FeedFetchError("invalid_response")
    expires_at = (instant.astimezone(timezone.utc) + timedelta(seconds=expires_in)).isoformat(timespec="seconds")
    return {"access_token": access, "refresh_token": refresh, "expires_at": expires_at,
            "token_type": "Bearer"}


def exchange_authorization_code(provider, code, verifier, redirect_uri, *, now=None,
                                requester=None):
    configuration = _require_provider_configuration(provider)
    if (not isinstance(code, str) or not 1 <= len(code) <= 4096
            or any(ord(character) < 0x20 or ord(character) == 0x7f for character in code)):
        raise FeedFetchError("invalid_response")
    _pkce_challenge(verifier)
    expected_redirect = provider_redirect_uri(provider)
    if redirect_uri != expected_redirect:
        raise FeedFetchError("invalid_response")
    endpoint = GOOGLE_TOKEN_ENDPOINT if provider == "google" else MICROSOFT_TOKEN_ENDPOINT
    fields = {"client_id": configuration["client_id"], "client_secret": configuration["client_secret"],
              "code": code, "code_verifier": verifier, "grant_type": "authorization_code",
              "redirect_uri": redirect_uri}
    if provider == "microsoft":
        fields["scope"] = MICROSOFT_SCOPES
    response = (requester or provider_json_request)(provider, endpoint, method="POST",
                         headers={"Content-Type": "application/x-www-form-urlencoded"},
                         body=urlencode(fields).encode("ascii"))
    return _token_response(provider, response, now=now)


def refresh_authorization_tokens(provider, refresh_token, *, now=None,
                                 requester=None):
    configuration = _require_provider_configuration(provider)
    if not isinstance(refresh_token, str) or not 1 <= len(refresh_token) <= 16384:
        raise FeedFetchError("invalid_response")
    endpoint = GOOGLE_TOKEN_ENDPOINT if provider == "google" else MICROSOFT_TOKEN_ENDPOINT
    fields = {"client_id": configuration["client_id"], "client_secret": configuration["client_secret"],
              "refresh_token": refresh_token, "grant_type": "refresh_token"}
    if provider == "microsoft":
        fields["scope"] = MICROSOFT_SCOPES
    response = (requester or provider_json_request)(provider, endpoint, method="POST",
                         headers={"Content-Type": "application/x-www-form-urlencoded"},
                         body=urlencode(fields).encode("ascii"))
    result = _token_response(provider, response, now=now, refresh_allowed=True)
    if result["refresh_token"] is None:
        result["refresh_token"] = refresh_token
    return result


def _provider_request_once(provider, url, method, headers, body, *, resolver,
                           connection_factory, timeout, cancelled,
                           connection_state, connection_lock):
    _allowed_provider_url(provider, url)
    host, address, target = calendar_subscriptions.validate_feed_url(url, resolver=resolver)
    if cancelled.is_set():
        raise FeedFetchError("network_error")
    request_headers = {"Accept": "application/json", "Accept-Encoding": "identity",
                       "User-Agent": "HouseholdSix-Calendar/1.0", **(headers or {})}
    if body is not None and (not isinstance(body, bytes) or len(body) > 32768):
        raise FeedFetchError("too_large" if isinstance(body, bytes) else "invalid_response")
    factory = connection_factory or calendar_subscriptions._PinnedHTTPSConnection
    connection = None
    try:
        connection = factory(host, address, timeout, ssl.create_default_context())
        with connection_lock:
            connection_state["connection"] = connection
        if cancelled.is_set():
            raise FeedFetchError("network_error")
        connection.request(method, target, body=body, headers=request_headers)
        response = connection.getresponse()
        status = int(response.status)
        if 300 <= status < 400:
            raise FeedFetchError("redirect")
        if status != 200:
            raise FeedFetchError("invalid_status")
        encoding = response.getheader("Content-Encoding")
        if encoding and encoding.strip().lower() not in {"", "identity"}:
            raise FeedFetchError("invalid_response")
        content_type = response.getheader("Content-Type") or ""
        if content_type.split(";", 1)[0].strip().lower() != "application/json":
            raise FeedFetchError("invalid_response")
        length = response.getheader("Content-Length")
        if length is not None:
            if not length.isascii() or not length.isdecimal():
                raise FeedFetchError("invalid_response")
            if int(length) > MAX_FEED_BYTES:
                raise FeedFetchError("too_large")
        result = response.read(MAX_FEED_BYTES + 1)
        if not isinstance(result, bytes):
            raise FeedFetchError("invalid_response")
        if len(result) > MAX_FEED_BYTES:
            raise FeedFetchError("too_large")
        return result
    except FeedFetchError:
        raise
    except (OSError, TimeoutError, ssl.SSLError, http.client.HTTPException, ValueError):
        raise FeedFetchError("network_error") from None
    except Exception:
        raise FeedFetchError("network_error") from None
    finally:
        if connection is not None:
            calendar_subscriptions._abort_connection(connection)


def provider_json_request(provider, url, *, method="GET", headers=None, body=None,
                          resolver=calendar_subscriptions._system_resolver,
                          connection_factory=None):
    """Fetch bounded provider JSON over pinned, fixed-host HTTPS without redirects."""
    if method not in {"GET", "POST"}:
        raise FeedFetchError("invalid_response")
    timeout = calendar_subscriptions.FETCH_TIMEOUT_SECONDS
    active = calendar_subscriptions._ACTIVE_FETCH
    if not active.acquire(blocking=False):
        raise FeedFetchError("network_error")
    completion = queue.Queue(maxsize=1)
    cancelled = threading.Event()
    connection_state = {"connection": None}
    connection_lock = threading.Lock()

    def run():
        outcome = None
        try:
            outcome = (True, _provider_request_once(
                provider, url, method, headers, body, resolver=resolver,
                connection_factory=connection_factory, timeout=timeout,
                cancelled=cancelled, connection_state=connection_state,
                connection_lock=connection_lock))
        except FeedFetchError as error:
            outcome = (False, error)
        except Exception:
            outcome = (False, FeedFetchError("network_error"))
        finally:
            completion.put_nowait(outcome or (False, FeedFetchError("network_error")))
            active.release()

    threading.Thread(target=run, name="calendar-provider-request", daemon=True).start()
    try:
        succeeded, result = completion.get(timeout=timeout)
    except queue.Empty:
        cancelled.set()
        with connection_lock:
            connection = connection_state["connection"]
        if connection is not None:
            calendar_subscriptions._abort_connection(connection)
        raise FeedFetchError("network_error") from None
    if not succeeded:
        raise result
    try:
        parsed = json.loads(result.decode("utf-8", errors="strict"))
    except Exception:
        raise FeedFetchError("invalid_response") from None
    if not isinstance(parsed, dict):
        raise FeedFetchError("invalid_response")
    return parsed


def _provider_bearer_request(provider, url, access_token, requester, *, headers=None):
    if (not isinstance(access_token, str) or not 1 <= len(access_token) <= 16384
            or any(ord(character) < 0x20 or ord(character) == 0x7f for character in access_token)):
        raise FeedFetchError("invalid_response")
    request_headers = dict(headers or {})
    request_headers["Authorization"] = "Bearer " + access_token
    return requester(provider, url, headers=request_headers)


def _provider_entries(payload, key):
    values = payload.get(key)
    if not isinstance(values, list) or len(values) > 5000:
        raise FeedFetchError("invalid_response")
    return values


def _microsoft_next_link(value, expected_path):
    if not isinstance(value, str) or len(value) > 4096:
        raise FeedFetchError("invalid_response")
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or parsed.hostname != "graph.microsoft.com"
                or parsed.port not in (None, 443) or parsed.username is not None
                or parsed.password is not None or parsed.fragment
                or parsed.path != expected_path):
            raise ValueError
    except Exception:
        raise FeedFetchError("invalid_response") from None
    return value


def provider_calendar_list(provider, access_token, *, requester=None):
    """List at most 100 calendars using only provider read endpoints."""
    if provider not in {"google", "microsoft"}:
        raise FeedFetchError("invalid_response")
    requester = requester or provider_json_request
    calendars = []
    seen_ids = set()
    if provider == "google":
        page_token = None
        used_tokens = set()
        for _ in range(3):
            query = {"maxResults": "100"}
            if page_token:
                query["pageToken"] = page_token
            url = "https://www.googleapis.com/calendar/v3/users/me/calendarList?" + urlencode(query)
            payload = _provider_bearer_request(provider, url, access_token, requester)
            entries = _provider_entries(payload, "items")
            for entry in entries:
                if not isinstance(entry, dict):
                    raise FeedFetchError("invalid_response")
                identifier = _text(entry.get("id"), 2048, required=True)
                name = _text(entry.get("summary"), 256) or identifier
                if identifier not in seen_ids:
                    seen_ids.add(identifier)
                    calendars.append({"id": identifier, "name": name})
                if len(calendars) >= 100:
                    return calendars
            page_token = payload.get("nextPageToken")
            if page_token is None:
                return calendars
            page_token = _text(page_token, 2048, required=True)
            if page_token in used_tokens:
                raise FeedFetchError("invalid_response")
            used_tokens.add(page_token)
        if page_token:
            raise FeedFetchError("too_large")
        return calendars

    url = "https://graph.microsoft.com/v1.0/me/calendars?" + urlencode({"$select": "id,name", "$top": "100"})
    for page in range(3):
        payload = _provider_bearer_request(provider, url, access_token, requester)
        entries = _provider_entries(payload, "value")
        for entry in entries:
            if not isinstance(entry, dict):
                raise FeedFetchError("invalid_response")
            identifier = _text(entry.get("id"), 2048, required=True)
            name = _text(entry.get("name"), 256) or identifier
            if identifier not in seen_ids:
                seen_ids.add(identifier)
                calendars.append({"id": identifier, "name": name})
            if len(calendars) >= 100:
                return calendars
        next_link = payload.get("@odata.nextLink")
        if next_link is None:
            return calendars
        if page == 2:
            raise FeedFetchError("too_large")
        url = _microsoft_next_link(next_link, "/v1.0/me/calendars")
    return calendars


def _utc_query_time(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise FeedFetchError("invalid_response")
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def provider_calendar_events(provider, access_token, external_calendar_id, target_timezone,
                             *, now=None, requester=None):
    """Build a bounded full snapshot for one calendar, expanded for a two-year horizon."""
    if provider not in {"google", "microsoft"}:
        raise FeedFetchError("invalid_response")
    identifier = _text(external_calendar_id, 2048, required=True)
    try:
        ZoneInfo(target_timezone)
    except Exception:
        raise FeedFetchError("invalid_response") from None
    instant = now or datetime.now(timezone.utc)
    if not isinstance(instant, datetime) or instant.tzinfo is None:
        raise FeedFetchError("invalid_response")
    window_start = _utc_query_time(instant - timedelta(days=365))
    window_end = _utc_query_time(instant + timedelta(days=730))
    requester = requester or provider_json_request
    events = []
    if provider == "google":
        encoded_id = quote(identifier, safe="")
        page_token = None
        used_tokens = set()
        for _ in range(3):
            query = {"singleEvents": "true", "showDeleted": "false", "orderBy": "startTime",
                     "maxResults": "2500", "timeMin": window_start, "timeMax": window_end}
            if page_token:
                query["pageToken"] = page_token
            url = ("https://www.googleapis.com/calendar/v3/calendars/" + encoded_id + "/events?"
                   + urlencode(query))
            payload = _provider_bearer_request(provider, url, access_token, requester)
            events.extend(_provider_entries(payload, "items"))
            if len(events) > MAX_FEED_EVENTS:
                raise FeedFetchError("too_large")
            page_token = payload.get("nextPageToken")
            if page_token is None:
                break
            page_token = _text(page_token, 2048, required=True)
            if page_token in used_tokens:
                raise FeedFetchError("invalid_response")
            used_tokens.add(page_token)
        if page_token:
            raise FeedFetchError("too_large")
        return google_events_to_ics(events, target_timezone=target_timezone)

    encoded_id = quote(identifier, safe="")
    expected_path = "/v1.0/me/calendars/" + encoded_id + "/calendarView"
    query = {"startDateTime": window_start, "endDateTime": window_end,
             "$select": "id,subject,bodyPreview,location,start,end,isAllDay,isCancelled", "$top": "500"}
    url = "https://graph.microsoft.com" + expected_path + "?" + urlencode(query)
    for page in range(11):
        payload = _provider_bearer_request(
            provider, url, access_token, requester, headers={"Prefer": 'outlook.timezone="UTC"'})
        # Graph returns calendarView records in the collection's value field.
        events.extend(_provider_entries(payload, "value"))
        if len(events) > MAX_FEED_EVENTS:
            raise FeedFetchError("too_large")
        next_link = payload.get("@odata.nextLink")
        if next_link is None:
            break
        if page == 10:
            raise FeedFetchError("too_large")
        url = _microsoft_next_link(next_link, expected_path)
    return microsoft_events_to_ics(events, target_timezone=target_timezone)


def provider_access_token(database, household_id, account_id, provider, *, now=None):
    """Return a current access token, refreshing it once under a process-local guard."""
    instant = now or datetime.now(timezone.utc)
    if not isinstance(instant, datetime) or instant.tzinfo is None:
        raise FeedFetchError("invalid_response")
    if not _PROVIDER_REFRESH_LOCK.acquire(blocking=False):
        raise FeedFetchError("network_error")
    try:
        tokens = provider_tokens_for_account(database, household_id, account_id, provider)
        try:
            expires = datetime.fromisoformat(tokens["expires_at"].replace("Z", "+00:00"))
        except Exception:
            raise FeedFetchError("invalid_response") from None
        if expires.tzinfo is None:
            raise FeedFetchError("invalid_response")
        instant = instant.astimezone(timezone.utc)
        if expires.astimezone(timezone.utc) > instant + timedelta(seconds=60):
            return tokens["access_token"]
        if not tokens["refresh_token"]:
            raise FeedFetchError("invalid_status")
        refreshed = refresh_authorization_tokens(provider, tokens["refresh_token"], now=instant)
        ciphertext = encrypt_provider_tokens(account_id, household_id, provider, refreshed)
        with database.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            changed = connection.exec_driver_sql("""UPDATE calendar_provider_accounts SET
                token_ciphertext=?,expires_at=?,updated_at=CURRENT_TIMESTAMP,version=version+1
                WHERE id=? AND household_id=? AND provider=?""",
                (ciphertext, refreshed["expires_at"], account_id, household_id, provider)).rowcount
            if changed != 1:
                raise FeedFetchError("invalid_status")
            connection.commit()
        return refreshed["access_token"]
    except DomainError:
        raise FeedFetchError("invalid_status") from None
    finally:
        _PROVIDER_REFRESH_LOCK.release()


def provider_subscription_snapshot(database, subscription, *, now=None):
    provider = subscription["source_type"]
    if provider not in {"google", "microsoft"}:
        raise FeedFetchError("invalid_response")
    try:
        access_token = provider_access_token(
            database, subscription["household_id"], subscription["provider_account_id"], provider, now=now)
    except DomainError:
        raise FeedFetchError("invalid_status") from None
    body = provider_calendar_events(
        provider, access_token, subscription["external_calendar_id"], subscription["timezone"], now=now)
    return calendar_subscriptions.FeedResponse(200, body, None, None)


def _provider_key():
    encoded = os.environ.get("CALENDAR_PROVIDER_CREDENTIALS_KEY", "")
    try:
        key = bytes.fromhex(encoded)
    except (TypeError, ValueError):
        key = b""
    if len(key) != 32:
        raise DomainError(503, "Calendar provider connections are not configured.")
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401
    except ImportError:
        raise DomainError(503, "Calendar provider connections are not configured.") from None
    return key


def _encrypt_secret(value, aad):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return nonce + AESGCM(_provider_key()).encrypt(nonce, value, aad)


def _decrypt_secret(ciphertext, aad):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not isinstance(ciphertext, bytes) or not 29 <= len(ciphertext) <= 65536:
        raise ValueError
    return AESGCM(_provider_key()).decrypt(ciphertext[:12], ciphertext[12:], aad)


def _provider_aad(account_id, household_id, provider):
    if (provider not in {"google", "microsoft"}
            or not all(isinstance(value, str) and 1 <= len(value) <= 256
                       for value in (account_id, household_id))):
        raise DomainError(503, "Calendar provider credentials are unavailable.")
    return f"household-six:calendar-provider:v1:{household_id}:{provider}:{account_id}".encode()


def _validate_provider_tokens(tokens):
    required = {"access_token", "refresh_token", "expires_at", "token_type"}
    if not isinstance(tokens, dict) or set(tokens) != required:
        raise ValueError
    for key in required:
        value = tokens[key]
        if key == "refresh_token" and value is None:
            continue
        if not isinstance(value, str) or not 1 <= len(value) <= (16384 if key in {"access_token", "refresh_token"} else 128):
            raise ValueError
        if any(ord(character) < 0x20 or ord(character) == 0x7f for character in value):
            raise ValueError
    try:
        expires = datetime.fromisoformat(tokens["expires_at"].replace("Z", "+00:00"))
        if expires.tzinfo is None:
            raise ValueError
    except Exception:
        raise ValueError from None
    return tokens


def encrypt_provider_tokens(account_id, household_id, provider, tokens):
    try:
        safe_tokens = _validate_provider_tokens(tokens)
    except ValueError:
        raise DomainError(422, "The calendar provider response was not accepted.") from None
    plaintext = json.dumps(safe_tokens, separators=(",", ":")).encode("utf-8")
    return _encrypt_secret(plaintext, _provider_aad(account_id, household_id, provider))


def decrypt_provider_tokens(ciphertext, account_id, household_id, provider):
    try:
        raw = _decrypt_secret(ciphertext, _provider_aad(account_id, household_id, provider))
        tokens = json.loads(raw.decode("utf-8"))
        return _validate_provider_tokens(tokens)
    except DomainError:
        raise
    except Exception:
        raise DomainError(503, "Calendar provider credentials are unavailable.") from None


def _pkce_challenge(verifier):
    if not isinstance(verifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", verifier):
        raise FeedFetchError("invalid_response")
    # RFC 7636's S256 method requires SHA-256; this verifier is a CSPRNG secret, not a password.
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _state_aad(state_hash, household_id, provider):
    return f"household-six:calendar-oauth-state:v1:{household_id}:{provider}:{state_hash}".encode()


def _oauth_state_lookup_hash(state):
    # OAuth state is already high-entropy, but a keyed, domain-separated digest
    # prevents a database-only reader from checking candidate state values.
    state_key = hmac.new(
        _provider_key(), b"household-six:calendar-oauth-state-lookup:v1", hashlib.sha256).digest()
    return hmac.new(state_key, state.encode("ascii"), hashlib.sha256).hexdigest()


def _moment_iso(moment):
    if moment is None:
        moment = datetime.now(timezone.utc)
    if not isinstance(moment, datetime) or moment.tzinfo is None:
        raise DomainError(422, "The calendar authorization could not be started.")
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def create_oauth_state(database, user, session_id_hash, provider, *, now=None):
    if (provider not in {"google", "microsoft"} or not isinstance(user, dict)
            or not isinstance(user.get("id"), str) or not isinstance(user.get("household_id"), str)
            or not isinstance(session_id_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", session_id_hash)):
        raise DomainError(422, "The calendar authorization could not be started.")
    moment = _moment_iso(now)
    instant = datetime.fromisoformat(moment)
    state = secrets.token_urlsafe(32)
    # Keep only a keyed lookup digest of the 256-bit, one-use OAuth state in SQLite.
    state_hash = _oauth_state_lookup_hash(state)
    verifier = secrets.token_urlsafe(32)
    verifier_ciphertext = _encrypt_secret(
        verifier.encode("ascii"), _state_aad(state_hash, user["household_id"], provider))
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        connection.exec_driver_sql("DELETE FROM calendar_oauth_states WHERE household_id=? AND expires_at<=?",
                                   (user["household_id"], moment))
        count = connection.exec_driver_sql(
            "SELECT count(*) FROM calendar_oauth_states WHERE household_id=?",
            (user["household_id"],)).scalar_one()
        if count >= MAX_OAUTH_STATES:
            raise DomainError(429, "Calendar authorization is temporarily unavailable.")
        connection.exec_driver_sql("""INSERT INTO calendar_oauth_states
            (state_hash,provider,household_id,user_id,session_id_hash,verifier_ciphertext,expires_at)
            VALUES(?,?,?,?,?,?,?)""", (
                state_hash, provider, user["household_id"], user["id"], session_id_hash,
                verifier_ciphertext,
                (instant + timedelta(seconds=OAUTH_STATE_TTL_SECONDS)).isoformat(),
            ))
        connection.commit()
    return state, verifier, _pkce_challenge(verifier)


def consume_oauth_state(database, state, provider, user, session_id_hash, *, now=None):
    if (not isinstance(state, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", state)
            or not isinstance(user, dict) or not isinstance(user.get("id"), str)
            or not isinstance(user.get("household_id"), str)
            or not isinstance(session_id_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", session_id_hash)
            or provider not in {"google", "microsoft"}):
        return None
    now_iso = _moment_iso(now)
    # Recompute the keyed lookup digest for the session-bound, one-use token.
    try:
        state_hash = _oauth_state_lookup_hash(state)
    except DomainError:
        return None
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        record = connection.exec_driver_sql("""SELECT verifier_ciphertext FROM calendar_oauth_states
            WHERE state_hash=? AND provider=? AND household_id=? AND user_id=? AND session_id_hash=?
              AND expires_at>?""", (state_hash, provider, user["household_id"], user["id"],
                                         session_id_hash, now_iso)).fetchone()
        if not record:
            connection.commit()
            return None
        connection.exec_driver_sql("DELETE FROM calendar_oauth_states WHERE state_hash=? AND household_id=?",
                                   (state_hash, user["household_id"]))
        connection.commit()
    try:
        return _decrypt_secret(record[0], _state_aad(state_hash, user["household_id"], provider)).decode("ascii")
    except Exception:
        return None


def _require_adult(user):
    if (not isinstance(user, dict) or user.get("role") not in {"owner", "admin", "adult"}
            or not isinstance(user.get("id"), str) or not isinstance(user.get("household_id"), str)):
        raise DomainError(403, "Only an adult can manage calendar providers.")


def save_provider_account(database, user, provider, tokens):
    """Create or refresh one household connection without returning credentials."""
    _require_adult(user)
    if provider not in {"google", "microsoft"}:
        raise DomainError(422, "Choose a supported calendar provider.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        actor = connection.exec_driver_sql("""SELECT id FROM users WHERE id=? AND household_id=?
            AND role IN ('owner','admin','adult') AND disabled_at IS NULL""",
            (user["id"], user["household_id"])).fetchone()
        if not actor:
            raise DomainError(403, "Only an active adult can manage calendar providers.")
        current = connection.exec_driver_sql("""SELECT id,token_ciphertext FROM calendar_provider_accounts
            WHERE household_id=? AND provider=?""", (user["household_id"], provider)).fetchone()
        account_id = current[0] if current else secrets.token_urlsafe(24)
        safe_tokens = dict(tokens) if isinstance(tokens, dict) else tokens
        if current and isinstance(safe_tokens, dict) and safe_tokens.get("refresh_token") is None:
            prior = decrypt_provider_tokens(current[1], account_id,
                                            user["household_id"], provider)
            safe_tokens["refresh_token"] = prior["refresh_token"]
        ciphertext = encrypt_provider_tokens(account_id, user["household_id"], provider, safe_tokens)
        display_name = "Google Calendar" if provider == "google" else "Microsoft Outlook"
        expires_at = safe_tokens["expires_at"]
        if current:
            connection.exec_driver_sql("""UPDATE calendar_provider_accounts SET
                display_name=?,token_ciphertext=?,expires_at=?,updated_at=CURRENT_TIMESTAMP,version=version+1
                WHERE id=? AND household_id=? AND provider=?""",
                (display_name, ciphertext, expires_at, account_id, user["household_id"], provider))
        else:
            connection.exec_driver_sql("""INSERT INTO calendar_provider_accounts
                (id,household_id,provider,display_name,token_ciphertext,expires_at,created_by)
                VALUES(?,?,?,?,?,?,?)""", (account_id, user["household_id"], provider,
                                               display_name, ciphertext, expires_at, user["id"]))
        connection.commit()
    return {"id": account_id, "provider": provider, "displayName": display_name,
            "expiresAt": expires_at, "status": "connected"}


def load_provider_accounts(database, user):
    _require_adult(user)
    with database.connect() as connection:
        records = connection.exec_driver_sql("""SELECT id,provider,display_name,expires_at,created_at
            FROM calendar_provider_accounts WHERE household_id=? ORDER BY provider,id""",
            (user["household_id"],)).mappings().all()
    return {"providers": [{"id": item["id"], "provider": item["provider"],
                            "displayName": item["display_name"], "expiresAt": item["expires_at"],
                            "connectedAt": item["created_at"]} for item in records]}


def provider_tokens_for_account(database, household_id, account_id, provider):
    if provider not in {"google", "microsoft"}:
        raise DomainError(404, "That calendar provider account was not found.")
    with database.connect() as connection:
        record = connection.exec_driver_sql("""SELECT token_ciphertext FROM calendar_provider_accounts
            WHERE id=? AND household_id=? AND provider=?""",
            (account_id, household_id, provider)).fetchone()
    if not record:
        raise DomainError(404, "That calendar provider account was not found.")
    return decrypt_provider_tokens(record[0], account_id, household_id, provider)


def disconnect_provider_account(database, user, account_id):
    _require_adult(user)
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        account = connection.exec_driver_sql("""SELECT id,provider FROM calendar_provider_accounts
            WHERE id=? AND household_id=?""", (account_id, user["household_id"])).fetchone()
        if not account:
            raise DomainError(404, "That calendar provider account was not found.")
        linked = connection.exec_driver_sql("""SELECT 1 FROM calendar_subscriptions
            WHERE provider_account_id=? AND household_id=? LIMIT 1""",
            (account_id, user["household_id"])).fetchone()
        if linked:
            raise DomainError(409, "Remove this provider's calendar subscriptions before disconnecting it.")
        connection.exec_driver_sql("""DELETE FROM calendar_oauth_states
            WHERE household_id=? AND provider=?""", (user["household_id"], account[1]))
        connection.exec_driver_sql("DELETE FROM calendar_provider_accounts WHERE id=? AND household_id=?",
                                   (account_id, user["household_id"]))
        connection.commit()


def provider_authorization_url(provider, client_id, redirect_uri, state, code_challenge):
    """Build a server-side authorization-code URL with read-only scopes and PKCE."""
    if provider not in {"google", "microsoft"}:
        raise FeedFetchError("invalid_response")
    if (not isinstance(client_id, str) or not 1 <= len(client_id) <= 512
            or not isinstance(redirect_uri, str) or not 1 <= len(redirect_uri) <= 2048
            or not isinstance(state, str) or not 32 <= len(state) <= 256
            or not isinstance(code_challenge, str) or not 32 <= len(code_challenge) <= 128):
        raise FeedFetchError("invalid_response")
    if provider == "google":
        endpoint = GOOGLE_AUTH_ENDPOINT
        values = {
            "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": GOOGLE_SCOPE, "state": state, "access_type": "offline",
            "include_granted_scopes": "true", "prompt": "consent",
            "code_challenge": code_challenge, "code_challenge_method": "S256",
        }
    else:
        endpoint = MICROSOFT_AUTH_ENDPOINT
        values = {
            "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
            "response_mode": "query", "scope": MICROSOFT_SCOPES, "state": state,
            "code_challenge": code_challenge, "code_challenge_method": "S256",
        }
    return endpoint + "?" + urlencode(values)


def _text(value, limit, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise FeedFetchError("invalid_response")
    value = "".join(character for character in value if character in "\n\t" or ord(character) >= 0x20)
    value = value.strip()
    if len(value) > limit:
        raise FeedFetchError("too_large")
    if required and not value:
        raise FeedFetchError("invalid_response")
    return value


def _ical_escape(value):
    return (value.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\r\n", "\n").replace("\r", "\n")
            .replace("\n", "\\n"))


def _fold_line(value):
    chunks = []
    current = ""
    size = 0
    for character in value:
        encoded = character.encode("utf-8")
        if size + len(encoded) > 73 and current:
            chunks.append(current)
            current = " "
            size = 1
        current += character
        size += len(encoded)
    chunks.append(current)
    return "\r\n ".join(chunks)


def _provider_uid(provider, event_id):
    identifier = _text(event_id, MAX_PROVIDER_FIELD, required=True)
    digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
    return f"{provider}-{digest}@household-six.local"


def _provider_datetime(value, source_timezone, target_timezone):
    if not isinstance(value, str) or not value or len(value) > 64:
        raise FeedFetchError("invalid_response")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=ZoneInfo(source_timezone or "UTC"))
        return parsed.astimezone(ZoneInfo(target_timezone)).strftime("%Y%m%dT%H%M%S")
    except Exception:
        raise FeedFetchError("invalid_response") from None


def _provider_event_lines(provider, event, *, graph=False, target_timezone="UTC"):
    if not isinstance(event, dict):
        raise FeedFetchError("invalid_response")
    if graph:
        if event.get("isCancelled") is True:
            return None
        identifier = event.get("id")
        summary = event.get("subject")
        description = event.get("bodyPreview") or ""
        location_data = event.get("location")
        location = location_data.get("displayName", "") if isinstance(location_data, dict) else ""
        start_data = event.get("start")
        end_data = event.get("end")
        all_day = event.get("isAllDay") is True
    else:
        if event.get("status") == "cancelled":
            return None
        identifier = event.get("id")
        summary = event.get("summary")
        description = event.get("description") or ""
        location = event.get("location") or ""
        start_data = event.get("start")
        end_data = event.get("end")
        all_day = False
    if not isinstance(start_data, dict) or not isinstance(end_data, dict):
        raise FeedFetchError("invalid_response")
    summary = _text(summary, 512, required=True)
    description = _text(description, 2000)
    location = _text(location, 512)
    lines = ["BEGIN:VEVENT", f"UID:{_provider_uid(provider, identifier)}",
             f"SUMMARY:{_ical_escape(summary)}"]
    if description:
        lines.append(f"DESCRIPTION:{_ical_escape(description)}")
    if location:
        lines.append(f"LOCATION:{_ical_escape(location)}")
    if graph and all_day or (not graph and "date" in start_data):
        start = start_data.get("dateTime") if graph else start_data.get("date")
        end = end_data.get("dateTime") if graph else end_data.get("date")
        try:
            start_date = date.fromisoformat(start[:10])
            end_date = date.fromisoformat(end[:10])
        except Exception:
            raise FeedFetchError("invalid_response") from None
        if end_date <= start_date:
            raise FeedFetchError("invalid_response")
        lines.extend((f"DTSTART;VALUE=DATE:{start_date.strftime('%Y%m%d')}",
                      f"DTEND;VALUE=DATE:{end_date.strftime('%Y%m%d')}"))
    else:
        start_value = start_data.get("dateTime")
        end_value = end_data.get("dateTime")
        start_zone = start_data.get("timeZone") or "UTC"
        end_zone = end_data.get("timeZone") or start_zone
        start = _provider_datetime(start_value, start_zone, target_timezone)
        end = _provider_datetime(end_value, end_zone, target_timezone)
        if end <= start:
            raise FeedFetchError("invalid_response")
        lines.extend((f"DTSTART:{start}", f"DTEND:{end}"))
    lines.extend(("END:VEVENT",))
    return lines


def _events_to_ics(provider, events, *, graph=False, target_timezone="UTC"):
    if not isinstance(events, list) or len(events) > MAX_FEED_EVENTS:
        raise FeedFetchError("too_large" if isinstance(events, list) else "invalid_response")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Household Six//Calendar Provider//EN",
             "CALSCALE:GREGORIAN"]
    seen = set()
    for event in events:
        converted = _provider_event_lines(provider, event, graph=graph,
                                          target_timezone=target_timezone)
        if converted is None:
            continue
        uid = converted[1]
        if uid in seen:
            raise FeedFetchError("invalid_response")
        seen.add(uid)
        lines.extend(converted)
    lines.append("END:VCALENDAR")
    output = "\r\n".join(_fold_line(line) for line in lines) + "\r\n"
    encoded = output.encode("utf-8")
    if len(encoded) > MAX_FEED_BYTES:
        raise FeedFetchError("too_large")
    return encoded


def google_events_to_ics(events, target_timezone="UTC"):
    return _events_to_ics("google", events, target_timezone=target_timezone)


def microsoft_events_to_ics(events, target_timezone="UTC"):
    return _events_to_ics("microsoft", events, graph=True, target_timezone=target_timezone)
