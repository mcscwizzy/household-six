"""Bounded HTTPS transport for household iCalendar subscriptions."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import base64
import http.client
import ipaddress
import json
import os
import queue
import socket
import ssl
import threading
import uuid
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urljoin, urlsplit
from zoneinfo import ZoneInfo

from app.mutations import DomainError, Mutation, clean, row, statement


MAX_FEED_BYTES = 512 * 1024
MAX_FEED_EVENTS = 5000
FETCH_TIMEOUT_SECONDS = 5
MAX_URL_LENGTH = 2048
MAX_VALIDATOR_LENGTH = 512
SYNC_INTERVAL = timedelta(hours=6)
MAX_FAILURE_COUNT = 12
MAX_CALDAV_CALENDARS = 100
MAX_CALDAV_HOME_SETS = 3
CALDAV_NAMESPACE = "urn:ietf:params:xml:ns:caldav"
DAV_NAMESPACE = "DAV:"
RETRY_DELAYS = (300, 900, 1800, 3600, 7200, 14400, 21600)
_ACTIVE_FETCH = threading.BoundedSemaphore(1)
_SYNC_LOCK = threading.Lock()
_OUTBOUND_LOCK = threading.Lock()
IPV4_TRANSLATION_PREFIXES = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
)


class FeedFetchError(Exception):
    """Safe fixed-code transport error; deliberately carries no remote text."""

    def __init__(self, code):
        if code not in {
            "invalid_url", "unsafe_destination", "dns_error", "network_error",
            "redirect", "invalid_status", "too_large", "invalid_response",
        }:
            code = "network_error"
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class FeedResponse:
    status: int
    body: bytes
    etag: str | None
    last_modified: str | None
    resource_metadata: dict | None = None


def _resolved_addresses(host, resolver):
    try:
        answer = resolver(host)
    except Exception:
        raise FeedFetchError("dns_error") from None
    addresses = []
    try:
        for entry in answer:
            value = entry[4][0] if isinstance(entry, tuple) and len(entry) >= 5 else entry
            parsed = ipaddress.ip_address(str(value).split("%", 1)[0])
            if not _is_public_address(parsed):
                raise FeedFetchError("unsafe_destination")
            addresses.append(parsed.compressed)
    except FeedFetchError:
        raise
    except Exception:
        raise FeedFetchError("dns_error") from None
    if not addresses:
        raise FeedFetchError("dns_error")
    # Choose a stable first address only after vetting every answer. Rejecting
    # mixed answers prevents a resolver from steering some connections inward.
    return addresses[0]


def _is_public_address(address):
    return (address.is_global and not address.is_multicast and not (isinstance(address, ipaddress.IPv6Address)
            and any(address in prefix for prefix in IPV4_TRANSLATION_PREFIXES)))


def _system_resolver(host):
    return socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)


def validate_feed_url(url, resolver=_system_resolver):
    """Validate the public HTTPS destination and return its pinned request tuple."""
    if not isinstance(url, str) or not 1 <= len(url) <= MAX_URL_LENGTH:
        raise FeedFetchError("invalid_url")
    if (any(ord(character) < 0x20 or ord(character) == 0x7f or character.isspace() for character in url)
            or "\\" in url):
        raise FeedFetchError("invalid_url")
    try:
        parsed = urlsplit(url)
        if (parsed.scheme.lower() != "https" or parsed.username is not None or parsed.password is not None
                or parsed.fragment or parsed.port not in (None, 443) or not parsed.hostname):
            raise FeedFetchError("invalid_url")
        raw_host = parsed.hostname
        try:
            literal = ipaddress.ip_address(raw_host.split("%", 1)[0])
        except ValueError:
            try:
                host = raw_host.rstrip(".").encode("idna").decode("ascii").lower()
            except (UnicodeError, ValueError):
                raise FeedFetchError("invalid_url") from None
            if (not host or len(host) > 253 or any(not label or len(label) > 63
                    or label.startswith("-") or label.endswith("-")
                    or any(not (character.isascii() and (character.isalnum() or character == "-"))
                           for character in label) for label in host.split("."))):
                raise FeedFetchError("invalid_url")
        else:
            host = literal.compressed
            if not _is_public_address(literal):
                raise FeedFetchError("unsafe_destination")
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        if len(target) > MAX_URL_LENGTH:
            raise FeedFetchError("invalid_url")
        target.encode("ascii")
    except FeedFetchError:
        raise
    except Exception:
        raise FeedFetchError("invalid_url") from None
    address = (host if "literal" in locals() else _resolved_addresses(host, resolver)) if resolver is not None else None
    return host, address, target


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect to the previously validated address while verifying host TLS."""

    def __init__(self, host, address, timeout, context):
        super().__init__(host=host, port=443, timeout=timeout, context=context)
        self._pinned_address = address

    def connect(self):
        sock = socket.create_connection((self._pinned_address, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


def _safe_validator(value):
    if value is None:
        return None
    if (not isinstance(value, str) or len(value) > MAX_VALIDATOR_LENGTH
            or any(ord(character) < 0x20 or ord(character) > 0x7e for character in value)):
        raise FeedFetchError("invalid_response")
    return value


def _strong_etag(value):
    try:
        value = _safe_validator(value)
    except FeedFetchError:
        raise FeedFetchError("invalid_response") from None
    if (len(value) < 2 or not value.startswith('"') or not value.endswith('"')
            or any(character == '"' or ord(character) < 0x21 or ord(character) > 0x7e
                   for character in value[1:-1])):
        raise FeedFetchError("invalid_response")
    return value


def _caldav_key():
    encoded = os.environ.get("CALDAV_CREDENTIALS_KEY", "")
    try:
        key = bytes.fromhex(encoded)
    except (TypeError, ValueError):
        key = b""
    if len(key) != 32:
        raise DomainError(503, "CalDAV credentials are not configured.")
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401
    except ImportError:
        raise DomainError(503, "CalDAV credentials are not configured.") from None
    return key


def _credential_aad(subscription_id, household_id):
    if (not isinstance(subscription_id, str) or not subscription_id
            or not isinstance(household_id, str) or not household_id):
        raise DomainError(503, "CalDAV credentials are unavailable.")
    return f"household-six:caldav:v1:{household_id}:{subscription_id}".encode("utf-8")


def encrypt_caldav_credentials(subscription_id, household_id, username, password):
    """Encrypt provider credentials with household and connection bound as AEAD data."""
    if (not isinstance(username, str) or not 1 <= len(username) <= 320 or ":" in username
            or not isinstance(password, str) or not 1 <= len(password) <= 512
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in username + password)):
        raise DomainError(422, "Check the calendar account credentials and try again.")
    key = _caldav_key()
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    plaintext = json.dumps({"username": username, "password": password},
                           ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, _credential_aad(subscription_id, household_id))
    return nonce + ciphertext


def decrypt_caldav_credentials(ciphertext, subscription_id, household_id):
    """Decrypt only for the exact household and subscription that stored the secret."""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        key = _caldav_key()
        if not isinstance(ciphertext, bytes) or len(ciphertext) < 29:
            raise ValueError
        plaintext = AESGCM(key).decrypt(ciphertext[:12], ciphertext[12:],
                                        _credential_aad(subscription_id, household_id))
        value = json.loads(plaintext.decode("utf-8"))
        if (not isinstance(value, dict) or set(value) != {"username", "password"}
                or not isinstance(value["username"], str) or not isinstance(value["password"], str)):
            raise ValueError
        return value["username"], value["password"]
    except DomainError:
        raise
    except Exception:
        raise DomainError(503, "CalDAV credentials are unavailable.") from None


def _dav_multistatus(body):
    if not isinstance(body, bytes) or not body or len(body) > MAX_FEED_BYTES:
        raise FeedFetchError("invalid_response")
    try:
        # Decode before checking declarations so alternate XML byte encodings
        # cannot hide a DTD or entity declaration from the safety check.
        xml_text = body.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        raise FeedFetchError("invalid_response") from None
    upper = xml_text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise FeedFetchError("invalid_response")
    try:
        root = ET.fromstring(xml_text)
        if root.tag != f"{{{DAV_NAMESPACE}}}multistatus":
            raise ValueError
        return root
    except FeedFetchError:
        raise
    except Exception:
        raise FeedFetchError("invalid_response") from None


def _caldav_ics(body):
    root = _dav_multistatus(body)
    try:
        calendar_data = [node.text for node in root.iter(f"{{{CALDAV_NAMESPACE}}}calendar-data")
                         if node.text and node.text.strip()]
        if not calendar_data:
            return b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"
        from icalendar import Calendar
        aggregate = Calendar()
        aggregate.add("prodid", "-//Household Six//CalDAV read-only//EN")
        aggregate.add("version", "2.0")
        seen_timezones = set()
        event_count = 0
        for data in calendar_data:
            parsed = Calendar.from_ical(data)
            if not isinstance(parsed, Calendar):
                raise ValueError
            for component in parsed.subcomponents:
                if component.name == "VTIMEZONE":
                    timezone_id = str(component.get("TZID", ""))
                    if timezone_id and timezone_id not in seen_timezones:
                        aggregate.add_component(component)
                        seen_timezones.add(timezone_id)
                elif component.name == "VEVENT":
                    event_count += 1
                    if event_count > MAX_FEED_EVENTS:
                        raise FeedFetchError("too_large")
                    aggregate.add_component(component)
        normalized = aggregate.to_ical()
        if not isinstance(normalized, bytes) or len(normalized) > MAX_FEED_BYTES:
            raise FeedFetchError("too_large")
        return normalized
    except FeedFetchError:
        raise
    except Exception:
        raise FeedFetchError("invalid_response") from None


def _caldav_discovery_body(properties):
    names = {
        "principal": b"<D:current-user-principal/>",
        "home": b"<C:calendar-home-set/>",
        "calendars": (b"<D:displayname/><D:resourcetype/>"
                      b"<C:supported-calendar-component-set/>"),
    }
    if properties not in names:
        raise FeedFetchError("invalid_response")
    return (b'<?xml version="1.0" encoding="utf-8"?>'
            b'<D:propfind xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
            b"<D:prop>" + names[properties] + b"</D:prop></D:propfind>")


def _dav_href(base_url, value, origin_host):
    if (not isinstance(value, str) or not 1 <= len(value) <= MAX_URL_LENGTH
            or any(ord(character) < 0x20 or ord(character) == 0x7f or character.isspace()
                   for character in value) or "\\" in value):
        raise FeedFetchError("invalid_response")
    try:
        resolved = urljoin(base_url, value)
        parsed = urlsplit(resolved)
        host = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        try:
            same_host = ipaddress.ip_address(host) == ipaddress.ip_address(origin_host)
        except ValueError:
            same_host = host == origin_host
        if (parsed.scheme.lower() != "https" or not same_host or parsed.username is not None
                or parsed.password is not None or parsed.port not in (None, 443)
                or parsed.query or parsed.fragment or not parsed.path.startswith("/")):
            raise FeedFetchError("invalid_response")
        target = parsed.path
        target.encode("ascii")
        if len(target) > MAX_URL_LENGTH or "\\" in target:
            raise FeedFetchError("invalid_response")
        authority = f"[{origin_host}]" if ":" in origin_host else origin_host
        return f"https://{authority}{target}", target
    except FeedFetchError:
        raise
    except Exception:
        raise FeedFetchError("invalid_response") from None


def _caldav_collection_resource_target(base_url, href, origin_host):
    parsed = urlsplit(base_url)
    if parsed.query or parsed.fragment:
        raise FeedFetchError("invalid_url")
    base_path = (parsed.path or "/").rstrip("/") + "/"
    authority = f"[{origin_host}]" if ":" in origin_host else origin_host
    collection_url = f"https://{authority}{base_path}"
    _resource_url, target = _dav_href(collection_url, href, origin_host)
    prefix = base_path
    try:
        decoded_path = unquote(target, errors="strict")
        decoded_prefix = unquote(prefix, errors="strict")
    except (UnicodeDecodeError, ValueError):
        raise FeedFetchError("invalid_response") from None
    if (not target.startswith(prefix) or not decoded_path.startswith(decoded_prefix)
            or "%" in decoded_path or "\\" in decoded_path
            or any(segment in {".", ".."} for segment in decoded_path.split("/"))
            or any(ord(character) < 0x20 or ord(character) == 0x7f for character in decoded_path)):
        raise FeedFetchError("invalid_response")
    return target


def _successful_dav_properties(response):
    for propstat in response.findall(f"{{{DAV_NAMESPACE}}}propstat"):
        status = (propstat.findtext(f"{{{DAV_NAMESPACE}}}status") or "").split()
        if len(status) < 2 or status[1] != "200":
            continue
        prop = propstat.find(f"{{{DAV_NAMESPACE}}}prop")
        if prop is not None:
            yield prop


def _caldav_resource_metadata(body, base_url):
    """Map a CalDAV UID to its bounded same-collection href and entity tag."""
    from icalendar import Calendar
    root = _dav_multistatus(body)
    host, _address, _target = validate_feed_url(base_url, resolver=None)
    resources = {}
    component_count = 0
    try:
        for response in root.findall(f"{{{DAV_NAMESPACE}}}response"):
            successful = list(_successful_dav_properties(response))
            resource_prop = next((prop for prop in successful
                                  if (prop.find(f"{{{CALDAV_NAMESPACE}}}calendar-data") is not None
                                      and prop.find(f"{{{CALDAV_NAMESPACE}}}calendar-data").text
                                      and prop.find(f"{{{CALDAV_NAMESPACE}}}calendar-data").text.strip())), None)
            if resource_prop is None:
                continue
            calendar_data = resource_prop.find(f"{{{CALDAV_NAMESPACE}}}calendar-data")
            href = response.findtext(f"{{{DAV_NAMESPACE}}}href")
            if not href:
                raise ValueError
            target = _caldav_collection_resource_target(base_url, href, host)
            etag = next((prop.findtext(f"{{{DAV_NAMESPACE}}}getetag") for prop in successful
                         if prop.find(f"{{{DAV_NAMESPACE}}}getetag") is not None), None)
            if etag is not None:
                etag = _safe_validator(etag)
            parsed = Calendar.from_ical(calendar_data.text)
            if not isinstance(parsed, Calendar):
                raise ValueError
            for component in parsed.subcomponents:
                if component.name != "VEVENT":
                    continue
                component_count += 1
                if component_count > MAX_FEED_EVENTS:
                    raise FeedFetchError("too_large")
                uid = " ".join(str(component.get("UID", "")).split())
                if not 1 <= len(uid) <= 255:
                    raise ValueError
                metadata = {"href": target, "etag": etag}
                existing = resources.get(uid)
                if existing is not None and existing != metadata:
                    # A UID split across DAV resources cannot be updated safely
                    # as one iCalendar object, so reject the ambiguous snapshot.
                    raise ValueError
                resources[uid] = metadata
        return resources
    except FeedFetchError:
        raise
    except Exception:
        raise FeedFetchError("invalid_response") from None


def _dav_property_hrefs(root, property_name):
    namespace = DAV_NAMESPACE if property_name == "current-user-principal" else CALDAV_NAMESPACE
    tag = f"{{{namespace}}}{property_name}"
    for response in root.findall(f"{{{DAV_NAMESPACE}}}response"):
        for prop in _successful_dav_properties(response):
            value = prop.find(tag)
            if value is not None:
                hrefs = [node.text for node in value.findall(f"{{{DAV_NAMESPACE}}}href")]
                if hrefs:
                    return hrefs
    raise FeedFetchError("invalid_response")


def _propfind_response(host, address, target, depth, username, password, properties, *,
                       connection_factory, timeout, cancelled, connection_state, connection_lock):
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    headers = {"Accept": "application/xml", "Accept-Encoding": "identity",
               "Authorization": "Basic " + token, "Content-Type": "application/xml; charset=utf-8",
               "Depth": str(depth), "User-Agent": "HouseholdSix-Calendar/1.0"}
    connection = None
    try:
        if cancelled.is_set():
            raise FeedFetchError("network_error")
        connection = connection_factory(host, address, timeout, ssl.create_default_context())
        with connection_lock:
            connection_state["connection"] = connection
        if cancelled.is_set():
            raise FeedFetchError("network_error")
        connection.request("PROPFIND", target, body=_caldav_discovery_body(properties),
                           headers=headers)
        response = connection.getresponse()
        status = int(response.status)
        if 300 <= status < 400:
            raise FeedFetchError("redirect")
        if status != 207:
            raise FeedFetchError("invalid_status")
        encoding = response.getheader("Content-Encoding")
        if encoding and encoding.strip().lower() not in {"", "identity"}:
            raise FeedFetchError("invalid_response")
        length = response.getheader("Content-Length")
        if length is not None:
            if not length.isascii() or not length.isdecimal():
                raise FeedFetchError("invalid_response")
            if int(length) > MAX_FEED_BYTES:
                raise FeedFetchError("too_large")
        body = response.read(MAX_FEED_BYTES + 1)
        if not isinstance(body, bytes) or len(body) > MAX_FEED_BYTES:
            raise FeedFetchError("too_large" if isinstance(body, bytes) else "invalid_response")
        return _dav_multistatus(body)
    except FeedFetchError:
        raise
    except (OSError, TimeoutError, ssl.SSLError, http.client.HTTPException, ValueError):
        raise FeedFetchError("network_error") from None
    except Exception:
        raise FeedFetchError("network_error") from None
    finally:
        if connection is not None:
            _abort_connection(connection)
            with connection_lock:
                if connection_state.get("connection") is connection:
                    connection_state["connection"] = None


def _discovery_request(host, address, url, depth, username, password, properties, *,
                       connection_factory, timeout, cancelled, connection_state, connection_lock):
    _validated_host, _validated_address, target = validate_feed_url(url, resolver=None)
    if _validated_host != host or _validated_address not in (None, address):
        raise FeedFetchError("invalid_response")
    factory = connection_factory or _PinnedHTTPSConnection
    return _propfind_response(host, address, target, depth, username, password, properties,
                              connection_factory=factory, timeout=timeout, cancelled=cancelled,
                              connection_state=connection_state, connection_lock=connection_lock)


def _discover_caldav_calendars(url, username, password, *, resolver, connection_factory, timeout,
                               cancelled, connection_state, connection_lock):
    host, address, target = validate_feed_url(url, resolver=resolver)
    if cancelled.is_set():
        raise FeedFetchError("network_error")
    parsed = urlsplit(url)
    if parsed.query or parsed.fragment:
        raise FeedFetchError("invalid_url")
    origin = f"https://[{host}]" if ":" in host else f"https://{host}"
    base_url = origin + target
    principal_root = _discovery_request(host, address, base_url, 0, username, password, "principal",
                                        connection_factory=connection_factory,
                                        timeout=timeout, cancelled=cancelled,
                                        connection_state=connection_state, connection_lock=connection_lock)
    principal_hrefs = _dav_property_hrefs(principal_root, "current-user-principal")
    _principal_url, principal_target = _dav_href(base_url, principal_hrefs[0], host)
    home_root = _discovery_request(host, address, origin + principal_target, 0, username, password, "home",
                                   connection_factory=connection_factory, timeout=timeout, cancelled=cancelled,
                                   connection_state=connection_state, connection_lock=connection_lock)
    home_hrefs = _dav_property_hrefs(home_root, "calendar-home-set")[:MAX_CALDAV_HOME_SETS]
    found = []
    seen = set()
    for home_href in home_hrefs:
        _home_url, home_target = _dav_href(origin + principal_target, home_href, host)
        calendars_root = _discovery_request(host, address, origin + home_target, 1, username, password, "calendars",
                                            connection_factory=connection_factory,
                                            timeout=timeout, cancelled=cancelled,
                                            connection_state=connection_state, connection_lock=connection_lock)
        for response in calendars_root.findall(f"{{{DAV_NAMESPACE}}}response"):
            props = next(_successful_dav_properties(response), None)
            if props is None:
                continue
            resource_type = props.find(f"{{{DAV_NAMESPACE}}}resourcetype")
            if (resource_type is None
                    or resource_type.find(f"{{{CALDAV_NAMESPACE}}}calendar") is None):
                continue
            components = props.find(f"{{{CALDAV_NAMESPACE}}}supported-calendar-component-set")
            supported = {node.get("name", "").upper() for node in components.findall(
                f"{{{CALDAV_NAMESPACE}}}comp")} if components is not None else set()
            if "VEVENT" not in supported:
                continue
            href = response.findtext(f"{{{DAV_NAMESPACE}}}href")
            if not href:
                continue
            calendar_url, _calendar_target = _dav_href(origin + home_target, href, host)
            if calendar_url in seen:
                continue
            if len(found) >= MAX_CALDAV_CALENDARS:
                raise FeedFetchError("too_large")
            seen.add(calendar_url)
            name = props.findtext(f"{{{DAV_NAMESPACE}}}displayname") or calendar_url.rstrip("/").rsplit("/", 1)[-1]
            name = " ".join(str(name).split())[:160] or "Calendar"
            found.append({"name": name, "url": calendar_url})
    return found


def discover_caldav_calendars(url, username, password, *, resolver=_system_resolver, connection_factory=None):
    """Discover VEVENT calendars on one pinned HTTPS CalDAV origin using read-only DAV requests."""
    if (not isinstance(username, str) or not 1 <= len(username) <= 320 or ":" in username
            or not isinstance(password, str) or not 1 <= len(password) <= 512
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in username + password)):
        raise FeedFetchError("invalid_response")
    if not _ACTIVE_FETCH.acquire(blocking=False):
        raise FeedFetchError("network_error")
    completion = queue.Queue(maxsize=1)
    cancelled = threading.Event()
    connection_state = {"connection": None}
    connection_lock = threading.Lock()

    def run_discovery():
        outcome = None
        try:
            outcome = (True, _discover_caldav_calendars(
                url, username, password, resolver=resolver, connection_factory=connection_factory,
                timeout=FETCH_TIMEOUT_SECONDS, cancelled=cancelled,
                connection_state=connection_state, connection_lock=connection_lock))
        except FeedFetchError as error:
            outcome = (False, error)
        except Exception:
            outcome = (False, FeedFetchError("network_error"))
        finally:
            completion.put_nowait(outcome or (False, FeedFetchError("network_error")))
            _ACTIVE_FETCH.release()

    threading.Thread(target=run_discovery, name="caldav-discovery", daemon=True).start()
    try:
        succeeded, result = completion.get(timeout=FETCH_TIMEOUT_SECONDS)
    except queue.Empty:
        cancelled.set()
        with connection_lock:
            connection = connection_state["connection"]
        if connection is not None:
            _abort_connection(connection)
        raise FeedFetchError("network_error") from None
    if not succeeded:
        raise result
    return result


def _caldav_report_body():
    return (b'<?xml version="1.0" encoding="utf-8"?>'
            b'<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:">'
            b'<D:prop><D:getetag/><C:calendar-data/></D:prop>'
            b'<C:filter><C:comp-filter name="VCALENDAR">'
            b'<C:comp-filter name="VEVENT"/></C:comp-filter></C:filter>'
            b'</C:calendar-query>')


def _fetch_caldav(url, username, password, *, resolver, connection_factory, timeout,
                  cancelled, connection_state, connection_lock):
    host, address, target = validate_feed_url(url, resolver=resolver)
    if (not isinstance(username, str) or not isinstance(password, str)
            or ":" in username
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in username + password)):
        raise FeedFetchError("invalid_response")
    if cancelled.is_set():
        raise FeedFetchError("network_error")
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    headers = {"Accept": "application/xml", "Accept-Encoding": "identity",
               "Authorization": "Basic " + token, "Content-Type": "application/xml; charset=utf-8",
               "Depth": "1", "User-Agent": "HouseholdSix-Calendar/1.0"}
    factory = connection_factory or _PinnedHTTPSConnection
    connection = None
    try:
        connection = factory(host, address, timeout, ssl.create_default_context())
        with connection_lock:
            connection_state["connection"] = connection
        if cancelled.is_set():
            raise FeedFetchError("network_error")
        connection.request("REPORT", target, body=_caldav_report_body(), headers=headers)
        response = connection.getresponse()
        status = int(response.status)
        if 300 <= status < 400:
            raise FeedFetchError("redirect")
        if status != 207:
            raise FeedFetchError("invalid_status")
        encoding = response.getheader("Content-Encoding")
        if encoding and encoding.strip().lower() not in {"", "identity"}:
            raise FeedFetchError("invalid_response")
        length = response.getheader("Content-Length")
        if length is not None:
            if not length.isascii() or not length.isdecimal():
                raise FeedFetchError("invalid_response")
            if int(length) > MAX_FEED_BYTES:
                raise FeedFetchError("too_large")
        body = response.read(MAX_FEED_BYTES + 1)
        if not isinstance(body, bytes) or len(body) > MAX_FEED_BYTES:
            raise FeedFetchError("too_large" if isinstance(body, bytes) else "invalid_response")
        normalized = _caldav_ics(body)
        resources = (_caldav_resource_metadata(body, url)
                     if not urlsplit(url).query else {})
        return FeedResponse(200, normalized, None, None, resources)
    except FeedFetchError:
        raise
    except (OSError, TimeoutError, ssl.SSLError, http.client.HTTPException, ValueError):
        raise FeedFetchError("network_error") from None
    except Exception:
        raise FeedFetchError("network_error") from None
    finally:
        if connection is not None:
            _abort_connection(connection)


def fetch_caldav_feed(url, username, password, *, resolver=_system_resolver, connection_factory=None):
    """Execute one pinned, bounded, read-only CalDAV calendar-query REPORT."""
    if not _ACTIVE_FETCH.acquire(blocking=False):
        raise FeedFetchError("network_error")
    completion = queue.Queue(maxsize=1)
    cancelled = threading.Event()
    connection_state = {"connection": None}
    connection_lock = threading.Lock()

    def run_fetch():
        outcome = None
        try:
            outcome = (True, _fetch_caldav(
                url, username, password, resolver=resolver, connection_factory=connection_factory,
                timeout=FETCH_TIMEOUT_SECONDS, cancelled=cancelled,
                connection_state=connection_state, connection_lock=connection_lock))
        except FeedFetchError as error:
            outcome = (False, error)
        except Exception:
            outcome = (False, FeedFetchError("network_error"))
        finally:
            completion.put_nowait(outcome or (False, FeedFetchError("network_error")))
            _ACTIVE_FETCH.release()

    threading.Thread(target=run_fetch, name="caldav-feed-fetch", daemon=True).start()
    try:
        ok, result = completion.get(timeout=FETCH_TIMEOUT_SECONDS)
    except queue.Empty:
        cancelled.set()
        with connection_lock:
            connection = connection_state["connection"]
        if connection is not None:
            _abort_connection(connection)
        raise FeedFetchError("network_error") from None
    if not ok:
        raise result
    return result


def _write_caldav_once(base_url, href, username, password, method, body, etag, *,
                       resolver, connection_factory, timeout, cancelled,
                       connection_state, connection_lock):
    if method not in {"PUT", "DELETE"}:
        raise FeedFetchError("invalid_response")
    if (not isinstance(username, str) or not isinstance(password, str) or ":" in username
            or not 1 <= len(username) <= 320 or not 1 <= len(password) <= 512
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in username + password)):
        raise FeedFetchError("invalid_response")
    if method == "PUT":
        if not isinstance(body, bytes) or not body:
            raise FeedFetchError("invalid_response")
        if len(body) > MAX_FEED_BYTES:
            raise FeedFetchError("too_large")
    elif body is not None:
        raise FeedFetchError("invalid_response")
    if etag is not None:
        etag = _strong_etag(etag)
    if method == "DELETE" and etag is None:
        # Never issue an unconditional remote deletion.
        raise FeedFetchError("invalid_response")
    host, address, _base_target = validate_feed_url(base_url, resolver=resolver)
    parsed_base = urlsplit(base_url)
    if parsed_base.query or parsed_base.fragment:
        raise FeedFetchError("invalid_url")
    target = _caldav_collection_resource_target(base_url, href, host)
    if cancelled.is_set():
        raise FeedFetchError("network_error")
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    headers = {"Accept": "application/xml", "Accept-Encoding": "identity",
               "Authorization": "Basic " + token,
               "User-Agent": "HouseholdSix-Calendar/1.0"}
    if method == "PUT":
        headers["Content-Type"] = "text/calendar; charset=utf-8"
    if etag is None:
        headers["If-None-Match"] = "*"
    else:
        headers["If-Match"] = etag
    connection = None
    try:
        factory = connection_factory or _PinnedHTTPSConnection
        connection = factory(host, address, timeout, ssl.create_default_context())
        with connection_lock:
            connection_state["connection"] = connection
        if cancelled.is_set():
            raise FeedFetchError("network_error")
        connection.request(method, target, body=body, headers=headers)
        response = connection.getresponse()
        status = int(response.status)
        if 300 <= status < 400:
            raise FeedFetchError("redirect")
        if status in {408, 429} or status >= 500:
            raise FeedFetchError("network_error")
        if status not in {200, 201, 204, 404, 409, 412}:
            raise FeedFetchError("invalid_status")
        encoding = response.getheader("Content-Encoding")
        if encoding and encoding.strip().lower() not in {"", "identity"}:
            raise FeedFetchError("invalid_response")
        response_etag = response.getheader("ETag")
        if response_etag is not None:
            response_etag = _strong_etag(response_etag)
        return FeedResponse(status, b"", response_etag, None)
    except FeedFetchError:
        raise
    except (OSError, TimeoutError, ssl.SSLError, http.client.HTTPException, ValueError):
        raise FeedFetchError("network_error") from None
    except Exception:
        raise FeedFetchError("network_error") from None
    finally:
        if connection is not None:
            _abort_connection(connection)
            with connection_lock:
                if connection_state.get("connection") is connection:
                    connection_state["connection"] = None


def write_caldav_resource(base_url, href, username, password, *, method, body=None, etag=None,
                          resolver=_system_resolver, connection_factory=None):
    """Write one same-origin resource with conditional PUT/DELETE semantics.

    A missing ETag makes PUT create-only. Updates and deletions require the
    caller's exact server ETag, so a stale local copy cannot silently overwrite
    a newer remote event.
    """
    if not _ACTIVE_FETCH.acquire(blocking=False):
        raise FeedFetchError("network_error")
    completion = queue.Queue(maxsize=1)
    cancelled = threading.Event()
    connection_state = {"connection": None}
    connection_lock = threading.Lock()

    def run_write():
        outcome = None
        try:
            outcome = (True, _write_caldav_once(
                base_url, href, username, password, method, body, etag,
                resolver=resolver, connection_factory=connection_factory,
                timeout=FETCH_TIMEOUT_SECONDS, cancelled=cancelled,
                connection_state=connection_state, connection_lock=connection_lock))
        except FeedFetchError as error:
            outcome = (False, error)
        except Exception:
            outcome = (False, FeedFetchError("network_error"))
        finally:
            completion.put_nowait(outcome or (False, FeedFetchError("network_error")))
            _ACTIVE_FETCH.release()

    threading.Thread(target=run_write, name="caldav-write", daemon=True).start()
    try:
        ok, result = completion.get(timeout=FETCH_TIMEOUT_SECONDS)
    except queue.Empty:
        cancelled.set()
        with connection_lock:
            connection = connection_state["connection"]
        if connection is not None:
            _abort_connection(connection)
        raise FeedFetchError("network_error") from None
    if not ok:
        raise result
    return result


def _abort_socket(sock):
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass
        try:
            sock.close()
        except (OSError, AttributeError):
            pass


def _abort_connection(connection):
    _abort_socket(getattr(connection, "sock", None))
    try:
        connection.close()
    except Exception:
        pass


def _fetch_public_page(url, *, resolver, connection_factory, timeout, max_bytes,
                       cancelled, connection_state, connection_lock):
    host, address, target = validate_feed_url(url, resolver=resolver)
    if cancelled.is_set():
        raise FeedFetchError("network_error")
    headers = {"Accept": "text/html, application/xhtml+xml;q=0.9",
               "Accept-Encoding": "identity", "User-Agent": "HouseholdSix-Recipe-Import/1.0"}
    factory = connection_factory or _PinnedHTTPSConnection
    connection = None
    response = None
    try:
        connection = factory(host, address, timeout, ssl.create_default_context())
        with connection_lock:
            connection_state["connection"] = connection
        if cancelled.is_set():
            raise FeedFetchError("network_error")
        connection.request("GET", target, headers=headers)
        with connection_lock:
            connection_state["socket"] = getattr(connection, "sock", None)
        response = connection.getresponse()
        with connection_lock:
            connection_state["response"] = response
        if cancelled.is_set():
            raise FeedFetchError("network_error")
        status = int(response.status)
        if 300 <= status < 400:
            raise FeedFetchError("redirect")
        if status != 200:
            raise FeedFetchError("invalid_status")
        encoding = response.getheader("Content-Encoding")
        if encoding and encoding.strip().lower() not in {"", "identity"}:
            raise FeedFetchError("invalid_response")
        content_type = response.getheader("Content-Type") or ""
        if content_type.split(";", 1)[0].strip().lower() not in {"text/html", "application/xhtml+xml"}:
            raise FeedFetchError("invalid_response")
        length = response.getheader("Content-Length")
        if length is not None:
            if not isinstance(length, str) or not length.isascii() or not length.isdecimal():
                raise FeedFetchError("invalid_response")
            if int(length) > max_bytes:
                raise FeedFetchError("too_large")
        body = response.read(max_bytes + 1)
        if not isinstance(body, bytes):
            raise FeedFetchError("invalid_response")
        if len(body) > max_bytes:
            raise FeedFetchError("too_large")
        return body
    except FeedFetchError:
        raise
    except (OSError, TimeoutError, ssl.SSLError, http.client.HTTPException, ValueError):
        raise FeedFetchError("network_error") from None
    except Exception:
        raise FeedFetchError("network_error") from None
    finally:
        close_response = getattr(response, "close", None)
        if callable(close_response):
            try:
                close_response()
            except Exception:
                pass
        if connection is not None:
            _abort_connection(connection)


def fetch_public_page(url, *, resolver=_system_resolver, connection_factory=None,
                      timeout=FETCH_TIMEOUT_SECONDS, max_bytes=MAX_FEED_BYTES):
    """Fetch public HTML over pinned HTTPS with one process-wide hard deadline."""
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not 0 < timeout <= FETCH_TIMEOUT_SECONDS
            or type(max_bytes) is not int or not 1 <= max_bytes <= MAX_FEED_BYTES):
        raise FeedFetchError("invalid_response")
    if not _ACTIVE_FETCH.acquire(blocking=False):
        raise FeedFetchError("network_error")
    completion = queue.Queue(maxsize=1)
    cancelled = threading.Event()
    connection_state = {"connection": None, "socket": None, "response": None}
    connection_lock = threading.Lock()

    def run_fetch():
        outcome = None
        try:
            outcome = (True, _fetch_public_page(
                url, resolver=resolver, connection_factory=connection_factory,
                timeout=timeout, max_bytes=max_bytes, cancelled=cancelled,
                connection_state=connection_state, connection_lock=connection_lock))
        except FeedFetchError as error:
            outcome = (False, error)
        except Exception:
            outcome = (False, FeedFetchError("network_error"))
        finally:
            completion.put_nowait(outcome or (False, FeedFetchError("network_error")))
            _ACTIVE_FETCH.release()

    threading.Thread(target=run_fetch, name="recipe-page-fetch", daemon=True).start()
    try:
        succeeded, result = completion.get(timeout=timeout)
    except queue.Empty:
        cancelled.set()
        with connection_lock:
            connection = connection_state["connection"]
            sock = connection_state["socket"]
            response = connection_state["response"]
        _abort_socket(sock)
        close_response = getattr(response, "close", None)
        if callable(close_response):
            try:
                close_response()
            except Exception:
                pass
        if connection is not None:
            _abort_connection(connection)
        raise FeedFetchError("network_error") from None
    if not succeeded:
        raise result
    return result


def _fetch_feed(url, etag, last_modified, *, resolver, connection_factory, timeout,
                cancelled, connection_state, connection_lock):
    host, address, target = validate_feed_url(url, resolver=resolver)
    if cancelled.is_set():
        raise FeedFetchError("network_error")
    headers = {"Accept": "text/calendar, application/ics, application/octet-stream;q=0.8",
               "Accept-Encoding": "identity", "User-Agent": "HouseholdSix-Calendar/1.0"}
    etag = _safe_validator(etag)
    last_modified = _safe_validator(last_modified)
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    factory = connection_factory or _PinnedHTTPSConnection
    connection = None
    try:
        connection = factory(host, address, timeout, ssl.create_default_context())
        with connection_lock:
            connection_state["connection"] = connection
        if cancelled.is_set():
            raise FeedFetchError("network_error")
        connection.request("GET", target, headers=headers)
        response = connection.getresponse()
        status = int(response.status)
        if status == 304:
            return FeedResponse(status=304, body=b"", etag=_safe_validator(response.getheader("ETag")),
                                last_modified=_safe_validator(response.getheader("Last-Modified")))
        if 300 <= status < 400:
            raise FeedFetchError("redirect")
        if status != 200:
            raise FeedFetchError("invalid_status")
        encoding = response.getheader("Content-Encoding")
        if encoding and encoding.strip().lower() not in {"", "identity"}:
            raise FeedFetchError("invalid_response")
        length = response.getheader("Content-Length")
        if length is not None:
            if not length.isascii() or not length.isdecimal():
                raise FeedFetchError("invalid_response")
            if int(length) > MAX_FEED_BYTES:
                raise FeedFetchError("too_large")
        body = response.read(MAX_FEED_BYTES + 1)
        if not isinstance(body, bytes):
            raise FeedFetchError("invalid_response")
        if len(body) > MAX_FEED_BYTES:
            raise FeedFetchError("too_large")
        return FeedResponse(status=200, body=body, etag=_safe_validator(response.getheader("ETag")),
                            last_modified=_safe_validator(response.getheader("Last-Modified")))
    except FeedFetchError:
        raise
    except (OSError, TimeoutError, ssl.SSLError, http.client.HTTPException, ValueError):
        raise FeedFetchError("network_error") from None
    except Exception:
        # Third-party connection factories used by tests and embedders must not
        # turn transport exception messages into application-visible content.
        raise FeedFetchError("network_error") from None
    finally:
        if connection is not None:
            _abort_connection(connection)


def fetch_feed(url, etag=None, last_modified=None, *, resolver=_system_resolver, connection_factory=None):
    """Fetch with a hard caller deadline and at most one active transport operation.

    A platform resolver or socket implementation may not honor interruption. The
    abandoned operation is isolated in one daemon thread and retains the shared
    slot until it exits; additional fetches fail closed while it is still active.
    """
    timeout = FETCH_TIMEOUT_SECONDS
    if not _ACTIVE_FETCH.acquire(blocking=False):
        raise FeedFetchError("network_error")
    completion = queue.Queue(maxsize=1)
    cancelled = threading.Event()
    connection_state = {"connection": None}
    connection_lock = threading.Lock()

    def run_fetch():
        outcome = None
        try:
            outcome = (True, _fetch_feed(
                url, etag, last_modified, resolver=resolver,
                connection_factory=connection_factory, timeout=timeout,
                cancelled=cancelled, connection_state=connection_state,
                connection_lock=connection_lock))
        except FeedFetchError as error:
            outcome = (False, error)
        except Exception:
            outcome = (False, FeedFetchError("network_error"))
        finally:
            completion.put_nowait(outcome or (False, FeedFetchError("network_error")))
            _ACTIVE_FETCH.release()

    threading.Thread(target=run_fetch, name="calendar-feed-fetch", daemon=True).start()
    try:
        succeeded, result = completion.get(timeout=timeout)
    except queue.Empty:
        cancelled.set()
        with connection_lock:
            connection = connection_state["connection"]
        if connection is not None:
            _abort_connection(connection)
        raise FeedFetchError("network_error") from None
    if not succeeded:
        raise result
    return result


def _utc_now(now=None):
    point = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(point, datetime) or point.tzinfo is None:
        raise ValueError("A timezone-aware sync time is required.")
    return point.astimezone(timezone.utc)


def _iso(point):
    return point.astimezone(timezone.utc).isoformat(timespec="seconds")


def _serialize_subscription(record):
    return {
        "id": record["id"], "name": record["name"], "calendarId": record["calendar_id"],
        "calendarName": record["calendar_name"], "sourceType": record["source_type"],
        "syncMode": record["sync_mode"],
        "outboundPendingCount": int(record.get("outbound_pending_count", 0) or 0),
        "outboundConflictCount": int(record.get("outbound_conflict_count", 0) or 0),
        "status": record["status"],
        "safeErrorCode": record["safe_error_code"], "lastSyncAt": record["last_sync_at"],
        "nextSyncAt": record["next_sync_at"], "failureCount": record["failure_count"],
    }


def _subscription_record(connection, subscription_id, household):
    return row(connection, """SELECT s.*,c.name AS calendar_name FROM calendar_subscriptions s
        JOIN calendars c ON c.id=s.calendar_id AND c.household_id=s.household_id
        WHERE s.id=:id AND s.household_id=:household AND s.archived_at IS NULL""",
        id=subscription_id, household=household)


def create_subscription(database, user, data, *, resolver=None, allow_bidirectional=False):
    """Create an adult-managed calendar source; bidirectional CalDAV is separately opt-in."""
    if user["role"] not in {"owner", "admin", "adult"}:
        raise DomainError(403, "Only an adult can manage calendar subscriptions.")
    allowed = {"csrf", "mutationId", "name", "url", "calendarId", "sourceType", "username", "appPassword",
               "providerAccountId", "externalCalendarId", "syncMode"}
    if not isinstance(data, dict) or set(data) - allowed:
        raise DomainError(422, "Check the calendar subscription fields and try again.")
    name = clean(data.get("name"), 80, required=True)
    source_type = data.get("sourceType", "ics")
    if not isinstance(source_type, str) or source_type not in {"ics", "caldav", "google", "microsoft"}:
        raise DomainError(422, "Choose a supported read-only calendar source.")
    sync_mode = data.get("syncMode", "read_only")
    if not isinstance(sync_mode, str) or sync_mode not in {"read_only", "bidirectional"}:
        raise DomainError(422, "Choose a supported calendar sync mode.")
    if sync_mode == "bidirectional":
        if source_type != "caldav":
            raise DomainError(422, "Bidirectional synchronization is available only for CalDAV.")
        if allow_bidirectional is not True:
            raise DomainError(403, "Bidirectional CalDAV is not enabled.")
    provider_account_id = None
    external_calendar_id = None
    if source_type in {"google", "microsoft"}:
        if any(key in data for key in ("url", "username", "appPassword")):
            raise DomainError(422, "Check the calendar subscription fields and try again.")
        provider_account_id = clean(data.get("providerAccountId"), 64, required=True)
        external_calendar_id = data.get("externalCalendarId")
        if (not isinstance(external_calendar_id, str) or not 1 <= len(external_calendar_id) <= 2048
                or any(ord(character) < 0x20 or ord(character) == 0x7f for character in external_calendar_id)):
            raise DomainError(422, "Choose a calendar from the connected provider.")
        url = ("https://www.googleapis.com/calendar/v3" if source_type == "google"
               else "https://graph.microsoft.com/v1.0")
    else:
        if "providerAccountId" in data or "externalCalendarId" in data:
            raise DomainError(422, "Provider calendars require a connected account.")
        url = data.get("url")
        try:
            validate_feed_url(url, resolver=resolver)
        except FeedFetchError:
            raise DomainError(422, "Choose a public HTTPS calendar address.") from None
    calendar_id = clean(data.get("calendarId"), 64, required=True)
    household = user["household_id"]
    now = _utc_now()
    subscription_id = str(uuid.uuid4())
    credentials_ciphertext = None
    if source_type in {"google", "microsoft"}:
        provider_account_id = clean(provider_account_id, 64, required=True)
    if source_type == "caldav":
        credentials_ciphertext = encrypt_caldav_credentials(
            subscription_id, household, data.get("username"), data.get("appPassword"))
    elif "username" in data or "appPassword" in data:
        raise DomainError(422, "Credentials are only accepted for CalDAV sources.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        calendar = row(connection, "SELECT id FROM calendars WHERE household_id=:h AND id=:id",
                       h=household, id=calendar_id)
        if not calendar:
            raise DomainError(422, "Choose a calendar in this household.")
        if sync_mode == "bidirectional" and row(connection, """SELECT 1 FROM calendar_subscriptions
                WHERE household_id=:household AND calendar_id=:calendar AND sync_mode='bidirectional'
                  AND archived_at IS NULL LIMIT 1""", household=household, calendar=calendar_id):
            raise DomainError(409, "This calendar already has a bidirectional CalDAV source.")
        if source_type in {"google", "microsoft"}:
            account = row(connection, """SELECT id FROM calendar_provider_accounts
                WHERE id=:id AND household_id=:household AND provider=:provider""",
                id=provider_account_id, household=household, provider=source_type)
            if not account:
                raise DomainError(422, "Connect this calendar provider before adding one of its calendars.")
        mutation = Mutation(connection, user, "calendar.subscription.create", data, None)
        if mutation.replay_id:
            existing = _subscription_record(connection, mutation.replay_id, household)
            if not existing:
                raise DomainError(409, "This calendar subscription request could not be replayed.")
            connection.commit()
            return 201, _serialize_subscription(existing), None
        statement(connection, """INSERT INTO calendar_subscriptions
            (id,household_id,calendar_id,name,source_url,source_type,credentials_ciphertext,
             provider_account_id,external_calendar_id,sync_mode,status,next_sync_at,created_by)
            VALUES(:id,:household,:calendar,:name,:url,:source_type,:credentials,
                   :provider_account,:external_calendar,:sync_mode,'pending',:next_sync,:actor)""",
            id=subscription_id, household=household, calendar=calendar_id, name=name, url=url,
            source_type=source_type, credentials=credentials_ciphertext,
            provider_account=provider_account_id, external_calendar=external_calendar_id,
            sync_mode=sync_mode, next_sync=_iso(now), actor=user["id"])
        mutation.finish(subscription_id, 1)
        created = _subscription_record(connection, subscription_id, household)
        connection.commit()
    return 201, _serialize_subscription(created), subscription_id


def load_subscriptions(database, user):
    with database.connect() as connection:
        records = statement(connection, """SELECT s.*,c.name AS calendar_name,
            (SELECT count(*) FROM calendar_outbound_jobs j WHERE j.household_id=s.household_id
              AND j.subscription_id=s.id AND j.status IN ('pending','retrying')) AS outbound_pending_count,
            (SELECT count(*) FROM calendar_outbound_jobs j WHERE j.household_id=s.household_id
              AND j.subscription_id=s.id AND j.status='conflict') AS outbound_conflict_count
            FROM calendar_subscriptions s
            JOIN calendars c ON c.id=s.calendar_id AND c.household_id=s.household_id
            WHERE s.household_id=:household AND s.archived_at IS NULL
            ORDER BY c.name COLLATE NOCASE,s.name COLLATE NOCASE,s.id LIMIT 100""",
            household=user["household_id"]).mappings().all()
    return {"subscriptions": [_serialize_subscription(item) for item in records]}


def get_subscription_for_household(database, user, subscription_id):
    with database.connect() as connection:
        record = _subscription_record(connection, subscription_id, user["household_id"])
    if not record:
        raise DomainError(404, "That calendar subscription was not found.")
    return _serialize_subscription(record)


def delete_subscription(database, user, subscription_id, data):
    """Remove the private feed URL and soft-delete only its source-owned events."""
    if user["role"] not in {"owner", "admin", "adult"}:
        raise DomainError(403, "Only an adult can manage calendar subscriptions.")
    if not isinstance(data, dict) or set(data) - {"csrf", "mutationId"}:
        raise DomainError(422, "Check the calendar subscription request and try again.")
    from app import calendar_service
    household = user["household_id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, "calendar.subscription.delete", data, subscription_id)
        if mutation.replay_id:
            connection.commit()
            return 204, None, None
        subscription = row(connection, """SELECT id FROM calendar_subscriptions
            WHERE id=:id AND household_id=:household AND archived_at IS NULL""",
            id=subscription_id, household=household)
        if not subscription:
            raise DomainError(404, "That calendar subscription was not found.")
        mappings = statement(connection, """SELECT event_id,recurrence_id,origin FROM calendar_subscription_events
            WHERE subscription_id=:id AND household_id=:household""",
            id=subscription_id, household=household).mappings().all()
        for mapping in mappings:
            if mapping["origin"] == "local":
                continue
            if mapping["recurrence_id"]:
                statement(connection, """DELETE FROM calendar_occurrence_overrides
                    WHERE household_id=:household AND override_item_id=:event""",
                    household=household, event=mapping["event_id"])
            statement(connection, """UPDATE items SET deleted_at=COALESCE(deleted_at,CURRENT_TIMESTAMP),
                version=CASE WHEN deleted_at IS NULL THEN version+1 ELSE version END,
                updated_at=CASE WHEN deleted_at IS NULL THEN CURRENT_TIMESTAMP ELSE updated_at END
                WHERE id=:event AND household_id=:household AND kind='event'""",
                event=mapping["event_id"], household=household)
            calendar_service.sync_event_reminder(connection, user, mapping["event_id"])
        statement(connection, "DELETE FROM calendar_subscriptions WHERE id=:id AND household_id=:household",
                  id=subscription_id, household=household)
        mutation.finish(subscription_id, 1)
        connection.commit()
    return 204, None, subscription_id


def _mark_failure(database, subscription_id, household_id, code, now):
    allowed = {"invalid_url", "unsafe_destination", "dns_error", "network_error", "redirect",
               "invalid_status", "too_large", "invalid_response", "parse_error"}
    if code not in allowed:
        code = "network_error"
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        current = row(connection, """SELECT failure_count FROM calendar_subscriptions
            WHERE id=:id AND household_id=:household AND archived_at IS NULL""",
            id=subscription_id, household=household_id)
        if not current:
            connection.commit()
            return {"id": subscription_id, "status": "missing"}
        failures = min(MAX_FAILURE_COUNT, current["failure_count"] + 1)
        delay = RETRY_DELAYS[min(failures - 1, len(RETRY_DELAYS) - 1)]
        statement(connection, """UPDATE calendar_subscriptions SET status='error',safe_error_code=:error,
            failure_count=:failures,next_sync_at=:next,updated_at=CURRENT_TIMESTAMP
            WHERE id=:id AND household_id=:household AND archived_at IS NULL""",
            error=code, failures=failures, next=_iso(now + timedelta(seconds=delay)),
            id=subscription_id, household=household_id)
        connection.commit()
    return {"id": subscription_id, "status": "error", "safeErrorCode": code, "failureCount": failures}


def _event_fields(connection, subscription, raw_fields, calendar_service):
    data = {**raw_fields, "calendarId": subscription["calendar_id"], "assignedTo": ""}
    return calendar_service.validate(connection, subscription["household_id"], data,
                                     ZoneInfo(subscription["timezone"]))


def _current_source_event(connection, household, event_id):
    from app import calendar_service
    return row(connection, calendar_service.EVENTS_SQL + " AND i.id=:id", h=household, id=event_id)


def _same_event(record, fields, uid):
    if not record:
        return False
    return (
        record["title"] == fields["title"] and record["details"] == fields["details"]
        and record["assigned_to"] == fields["assigned"] and record["due_at"] == fields["starts"]
        and record["starts_at"] == fields["starts"] and record["ends_at"] == fields["ends"]
        and int(record["all_day"]) == fields["all_day"] and record["recurrence_rule"] == fields["rule"]
        and json.loads(record["exceptions"] or "[]") == json.loads(fields["exceptions"] or "[]")
        and record["ics_uid"] == uid and record["event_timezone"] == fields["event_timezone"]
        and (record["category"] or "general") == fields["category"]
        and record["calendar_id"] == fields["calendar_id"]
    )


def _same_remote_event(record, fields, uid):
    if not record:
        return False
    # iCalendar does not carry Household Six member assignments, so retain
    # those local assignments when remote fields otherwise match.
    comparison = {**dict(record), "assigned_to": fields["assigned"]}
    return _same_event(comparison, fields, uid)


def _upsert_source_event(connection, actor, subscription, uid, recurrence_id, raw_fields, now,
                         remote_metadata=None, origin="remote", preserve_assignment=False):
    from app import calendar_service
    household = subscription["household_id"]
    mapping = row(connection, """SELECT event_id FROM calendar_subscription_events
        WHERE household_id=:household AND subscription_id=:subscription
        AND external_uid=:uid AND recurrence_id=:recurrence""",
        household=household, subscription=subscription["id"], uid=uid, recurrence=recurrence_id)
    entity = mapping["event_id"] if mapping else str(uuid.uuid4())
    state = row(connection, "SELECT version,deleted_at FROM items WHERE id=:id AND household_id=:household AND kind='event'",
                 id=entity, household=household)
    if state and state["deleted_at"] is not None:
        statement(connection, "UPDATE items SET deleted_at=NULL WHERE id=:id AND household_id=:household",
                  id=entity, household=household)
    fields = _event_fields(connection, subscription, raw_fields, calendar_service)
    current = _current_source_event(connection, household, entity) if state and state["deleted_at"] is None else None
    if current and preserve_assignment:
        fields["assigned"] = current["assigned_to"]
    if state and state["deleted_at"] is not None:
        version = state["version"] + 1
        current = None
    elif current:
        version = current["version"] + (0 if _same_event(current, fields, uid) else 1)
    else:
        version = 1
    if not _same_event(current, fields, uid):
        calendar_service.save_event(connection, actor, entity, fields, version, uid)
    if not mapping and remote_metadata is None:
        statement(connection, """INSERT INTO calendar_subscription_events
            (subscription_id,household_id,external_uid,recurrence_id,event_id,last_seen_at)
            VALUES(:subscription,:household,:uid,:recurrence,:event,:seen)""",
            subscription=subscription["id"], household=household, uid=uid, recurrence=recurrence_id,
            event=entity, seen=_iso(now))
    elif not mapping:
        statement(connection, """INSERT INTO calendar_subscription_events
            (subscription_id,household_id,external_uid,recurrence_id,event_id,last_seen_at,remote_href,remote_etag,origin)
            VALUES(:subscription,:household,:uid,:recurrence,:event,:seen,:href,:etag,:origin)""",
            subscription=subscription["id"], household=household, uid=uid, recurrence=recurrence_id,
            event=entity, seen=_iso(now), href=remote_metadata.get("href"), etag=remote_metadata.get("etag"),
            origin=origin)
    elif remote_metadata is not None:
        statement(connection, """UPDATE calendar_subscription_events SET last_seen_at=:seen,
            remote_href=:href,remote_etag=:etag,origin=:origin
            WHERE household_id=:household AND subscription_id=:subscription
            AND external_uid=:uid AND recurrence_id=:recurrence""",
            seen=_iso(now), href=remote_metadata.get("href"), etag=remote_metadata.get("etag"),
            origin=origin, household=household, subscription=subscription["id"], uid=uid, recurrence=recurrence_id)
    else:
        statement(connection, """UPDATE calendar_subscription_events SET last_seen_at=:seen
            WHERE household_id=:household AND subscription_id=:subscription
            AND external_uid=:uid AND recurrence_id=:recurrence""",
            seen=_iso(now), household=household, subscription=subscription["id"],
            uid=uid, recurrence=recurrence_id)
    return entity, fields


def _same_local_series(connection, subscription, uid, master_fields, overrides):
    from app import calendar_service

    household = subscription["household_id"]
    master_mapping = row(connection, """SELECT event_id,origin FROM calendar_subscription_events
        WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid
          AND recurrence_id=''""", household=household, subscription=subscription["id"], uid=uid)
    if not master_mapping or master_mapping["origin"] != "local":
        return None
    master_id = master_mapping["event_id"]
    override_dates = {item["occurrenceDate"] for item in overrides}
    source_exceptions = set(master_fields["exceptions"])
    stored_master = {**master_fields, "exceptions": sorted(source_exceptions | override_dates)}
    master = _current_source_event(connection, household, master_id)
    normalized = _event_fields(connection, subscription, stored_master, calendar_service)
    if not _same_remote_event(master, normalized, uid):
        return False
    current_overrides = statement(connection, """SELECT i.id,o.occurrence_date FROM calendar_occurrence_overrides o
        JOIN items i ON i.id=o.override_item_id AND i.household_id=o.household_id
        WHERE o.household_id=:household AND o.series_item_id=:master AND i.deleted_at IS NULL""",
        household=household, master=master_id).mappings().all()
    actual_by_date = {item["occurrence_date"]: item["id"] for item in current_overrides}
    remote_by_date = {item["occurrenceDate"]: item for item in overrides}
    if set(actual_by_date) != set(remote_by_date):
        return False
    for occurrence, remote in remote_by_date.items():
        current = _current_source_event(connection, household, actual_by_date[occurrence])
        fields = {**remote["fields"], "repeat": "", "rule": None, "exceptions": []}
        normalized = _event_fields(connection, subscription, fields, calendar_service)
        if not _same_remote_event(current, normalized, uid):
            return False
    return True


def _record_local_conflict(connection, actor, subscription, uid, master_fields, overrides,
                           remote_metadata, now):
    from app import calendar_service

    mapping = row(connection, """SELECT event_id FROM calendar_subscription_events
        WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid
          AND recurrence_id=''""", household=subscription["household_id"],
        subscription=subscription["id"], uid=uid)
    if not mapping:
        return
    job = row(connection, """SELECT id,operation FROM calendar_outbound_jobs
        WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
        household=subscription["household_id"], subscription=subscription["id"], uid=uid)
    if not job:
        calendar_service._queue_caldav_resource(
            connection, actor, mapping["event_id"], subscription["id"], "put")
        job = row(connection, """SELECT id,operation FROM calendar_outbound_jobs
            WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
            household=subscription["household_id"], subscription=subscription["id"], uid=uid)
    if not job:
        return
    remote_payload = json.dumps({"master": master_fields, "overrides": overrides},
                                ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(remote_payload) > MAX_FEED_BYTES:
        remote_payload = None
    remote_metadata = remote_metadata or {}
    error = "precondition_failed" if remote_metadata.get("etag") else "remote_missing"
    statement(connection, """UPDATE calendar_outbound_jobs SET status='conflict',safe_error_code=:error,
        resource_href=COALESCE(:href,resource_href),last_remote_etag=:etag,remote_payload=:payload,
        next_attempt_at=:next,updated_at=CURRENT_TIMESTAMP
        WHERE id=:id AND household_id=:household""",
        error=error, href=remote_metadata.get("href"), etag=remote_metadata.get("etag"),
        payload=remote_payload, next=_iso(now),
        id=job["id"], household=subscription["household_id"])
    statement(connection, """UPDATE calendar_subscription_events SET last_seen_at=:seen,
        remote_href=COALESCE(:href,remote_href),remote_etag=:etag,origin='local'
        WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
        seen=_iso(now), href=remote_metadata.get("href"), etag=remote_metadata.get("etag"),
        household=subscription["household_id"], subscription=subscription["id"], uid=uid)


def _record_local_remote_match(connection, subscription, uid, remote_metadata, now):
    remote_metadata = remote_metadata or {}
    statement(connection, """UPDATE calendar_subscription_events SET last_seen_at=:seen,
        remote_href=COALESCE(:href,remote_href),remote_etag=:etag,origin='local'
        WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
        seen=_iso(now), href=remote_metadata.get("href"), etag=remote_metadata.get("etag"),
        household=subscription["household_id"], subscription=subscription["id"], uid=uid)
    statement(connection, """UPDATE calendar_outbound_jobs SET status='complete',safe_error_code=NULL,
        last_remote_etag=:etag,remote_payload=NULL,expected_etag=:etag,next_attempt_at=:next,
        updated_at=CURRENT_TIMESTAMP WHERE household_id=:household AND subscription_id=:subscription
          AND external_uid=:uid AND operation='put'""",
        etag=remote_metadata.get("etag"), next=_iso(now), household=subscription["household_id"],
        subscription=subscription["id"], uid=uid)


def _reconcile_source_series(connection, actor, subscription, uid, master_fields, overrides, now,
                             remote_metadata=None, preserve_assignment=False):
    from app import calendar_service

    override_dates = {item["occurrenceDate"] for item in overrides}
    source_exceptions = set(master_fields["exceptions"])
    stored_master = {**master_fields, "exceptions": sorted(source_exceptions | override_dates)}
    master_id, _master_normalized = _upsert_source_event(
        connection, actor, subscription, uid, "", stored_master, now,
        remote_metadata=remote_metadata, preserve_assignment=preserve_assignment)
    seen = {(uid, "")}
    master_row = _current_source_event(connection, subscription["household_id"], master_id)
    if not master_row:
        raise DomainError(422, "The subscribed event could not be stored.")
    master = calendar_service.event_data(master_row, ZoneInfo(subscription["timezone"]))
    master["exceptions"] = sorted(source_exceptions - override_dates)
    for override in overrides:
        occurrence = calendar_service.parse_date(override["occurrenceDate"])
        _, scheduled = calendar_service.recurrence_position(master, occurrence)
        recurrence = override["recurrenceId"]
        if master["allDay"]:
            if recurrence != occurrence.isoformat():
                raise DomainError(422, "The subscribed event has an unsupported modified occurrence.")
        elif recurrence != scheduled.replace(tzinfo=None).isoformat():
            raise DomainError(422, "The subscribed event has an unsupported modified occurrence.")
        override_fields = {**override["fields"], "repeat": "", "rule": None, "exceptions": []}
        override_id, _ = _upsert_source_event(connection, actor, subscription, uid, recurrence,
                                              override_fields, now, remote_metadata=remote_metadata,
                                              preserve_assignment=preserve_assignment)
        seen.add((uid, recurrence))
        existing_override = row(connection, """SELECT override_item_id FROM calendar_occurrence_overrides
            WHERE household_id=:household AND override_item_id=:id""",
            household=subscription["household_id"], id=override_id)
        if existing_override:
            statement(connection, """UPDATE calendar_occurrence_overrides SET series_item_id=:series,
                occurrence_date=:occurrence WHERE household_id=:household AND override_item_id=:id""",
                series=master_id, occurrence=occurrence.isoformat(), household=subscription["household_id"],
                id=override_id)
        else:
            statement(connection, """INSERT INTO calendar_occurrence_overrides
                (override_item_id,household_id,series_item_id,occurrence_date)
                VALUES(:override,:household,:series,:occurrence)""",
                override=override_id, household=subscription["household_id"], series=master_id,
                occurrence=occurrence.isoformat())
    return master_id, seen


def load_outbound_conflicts(database, user, subscription_id):
    """Return adult-only, household-scoped conflict summaries without DAV URLs or secrets."""
    if user["role"] not in {"owner", "admin", "adult"}:
        raise DomainError(403, "Only an adult can review calendar conflicts.")
    with database.connect() as connection:
        source = row(connection, """SELECT id FROM calendar_subscriptions
            WHERE id=:id AND household_id=:household AND source_type='caldav'
              AND sync_mode='bidirectional' AND archived_at IS NULL""",
            id=subscription_id, household=user["household_id"])
        if not source:
            raise DomainError(404, "That calendar subscription was not found.")
        conflicts = statement(connection, """SELECT j.id,j.operation,j.event_id,j.safe_error_code,
                j.remote_payload,i.version AS event_version,i.title AS local_title
            FROM calendar_outbound_jobs j LEFT JOIN items i
              ON i.id=j.event_id AND i.household_id=j.household_id
            WHERE j.subscription_id=:subscription AND j.household_id=:household AND j.status='conflict'
            ORDER BY j.updated_at,j.id LIMIT 100""", subscription=subscription_id,
            household=user["household_id"]).mappings().all()
    result = []
    for conflict in conflicts:
        remote_title = None
        if conflict["remote_payload"]:
            try:
                remote = json.loads(bytes(conflict["remote_payload"]).decode("utf-8"))
                if isinstance(remote, dict) and isinstance(remote.get("master"), dict):
                    value = remote["master"].get("title")
                    if isinstance(value, str) and len(value) <= 120:
                        remote_title = value
            except (UnicodeDecodeError, ValueError, TypeError):
                remote_title = None
        result.append({
            "id": conflict["id"], "operation": conflict["operation"],
            "eventId": conflict["event_id"], "eventVersion": conflict["event_version"],
            "localTitle": conflict["local_title"], "remoteTitle": remote_title,
            "safeErrorCode": conflict["safe_error_code"],
            "canUseRemote": bool(conflict["remote_payload"] or conflict["safe_error_code"] == "remote_missing"),
        })
    return {"conflicts": result}


def _delete_local_series(connection, actor, subscription, uid, master_id):
    from app import calendar_service

    household = actor["household_id"]
    overrides = statement(connection, """SELECT override_item_id FROM calendar_occurrence_overrides
        WHERE household_id=:household AND series_item_id=:master""",
        household=household, master=master_id).scalars().all()
    for override_id in overrides:
        statement(connection, """UPDATE items SET deleted_at=COALESCE(deleted_at,CURRENT_TIMESTAMP),
            version=CASE WHEN deleted_at IS NULL THEN version+1 ELSE version END,updated_at=CURRENT_TIMESTAMP
            WHERE household_id=:household AND id=:id AND kind='event'""",
            household=household, id=override_id)
        statement(connection, """DELETE FROM calendar_occurrence_overrides
            WHERE household_id=:household AND override_item_id=:id""",
            household=household, id=override_id)
        calendar_service.sync_event_reminder(connection, actor, override_id)
    statement(connection, """UPDATE items SET deleted_at=COALESCE(deleted_at,CURRENT_TIMESTAMP),
        version=CASE WHEN deleted_at IS NULL THEN version+1 ELSE version END,updated_at=CURRENT_TIMESTAMP
        WHERE household_id=:household AND id=:id AND kind='event'""",
        household=household, id=master_id)
    statement(connection, """DELETE FROM calendar_subscription_events WHERE household_id=:household
        AND subscription_id=:subscription AND external_uid=:uid""",
        household=household, subscription=subscription["id"], uid=uid)
    calendar_service.sync_event_reminder(connection, actor, master_id)


def resolve_outbound_conflict(database, user, subscription_id, job_id, data):
    """Apply an adult's explicit keep-local/use-remote decision to a CalDAV conflict."""
    if user["role"] not in {"owner", "admin", "adult"}:
        raise DomainError(403, "Only an adult can resolve calendar conflicts.")
    if not isinstance(data, dict) or set(data) - {"csrf", "mutationId", "choice", "expectedVersion"}:
        raise DomainError(422, "Check the calendar conflict fields and try again.")
    choice = data.get("choice")
    if choice not in {"keep_local", "use_remote"}:
        raise DomainError(422, "Choose which calendar version to keep.")
    expected = data.get("expectedVersion")
    if type(expected) is not int or not 1 <= expected < 2**63:
        raise DomainError(422, "Refresh this calendar event and try again.")
    from app import calendar_service

    household = user["household_id"]
    now = _utc_now()
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, "calendar.subscription.conflict.resolve", data, job_id)
        conflict = row(connection, """SELECT j.*,s.source_url,s.calendar_id,h.timezone AS household_timezone
            FROM calendar_outbound_jobs j JOIN calendar_subscriptions s
              ON s.id=j.subscription_id AND s.household_id=j.household_id
            JOIN households h ON h.id=s.household_id
            WHERE j.id=:job AND j.subscription_id=:subscription AND j.household_id=:household
              AND j.status='conflict' AND s.source_type='caldav' AND s.sync_mode='bidirectional'
              AND s.archived_at IS NULL""", job=job_id, subscription=subscription_id, household=household)
        if not conflict:
            if mutation.replay_id:
                replay = row(connection, """SELECT status FROM calendar_outbound_jobs
                    WHERE id=:job AND subscription_id=:subscription AND household_id=:household""",
                    job=job_id, subscription=subscription_id, household=household)
                if replay:
                    connection.commit()
                    return {"id": job_id, "status": replay["status"], "replayed": True}
            raise DomainError(404, "That calendar conflict was not found.")
        if mutation.replay_id:
            connection.commit()
            return {"id": job_id, "status": conflict["status"], "replayed": True}
        current = row(connection, """SELECT version,deleted_at FROM items
            WHERE id=:event AND household_id=:household AND kind='event'""",
            event=conflict["event_id"], household=household)
        if not current or current["version"] != expected:
            raise DomainError(409, "This calendar event changed. Refresh and try again.")
        uid = conflict["external_uid"]
        if choice == "keep_local":
            if conflict["operation"] == "delete" and not conflict["last_remote_etag"]:
                raise DomainError(409, "The remote version has no safe delete validator. Review the source again.")
            if conflict["operation"] == "delete" and conflict["safe_error_code"] == "remote_missing":
                statement(connection, """DELETE FROM calendar_subscription_events WHERE household_id=:household
                    AND subscription_id=:subscription AND external_uid=:uid""",
                    household=household, subscription=subscription_id, uid=uid)
                statement(connection, """UPDATE calendar_outbound_jobs SET status='complete',safe_error_code=NULL,
                    remote_payload=NULL,next_attempt_at=:now,updated_at=CURRENT_TIMESTAMP
                    WHERE id=:id AND household_id=:household""",
                    now=_iso(now), id=job_id, household=household)
            else:
                etag = conflict["last_remote_etag"]
                statement(connection, """UPDATE calendar_subscription_events SET remote_etag=:etag,origin='local'
                    WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
                    etag=etag, household=household, subscription=subscription_id, uid=uid)
                statement(connection, """UPDATE calendar_outbound_jobs SET status='pending',
                    expected_etag=:etag,attempt_count=0,next_attempt_at=:now,safe_error_code=NULL,
                    remote_payload=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household""",
                    etag=etag, now=_iso(now), id=job_id, household=household)
        else:
            remote_payload = conflict["remote_payload"]
            master_mapping = row(connection, """SELECT event_id FROM calendar_subscription_events
                WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid
                  AND recurrence_id=''""", household=household, subscription=subscription_id, uid=uid)
            if remote_payload:
                try:
                    decoded = json.loads(bytes(remote_payload).decode("utf-8"))
                except (UnicodeDecodeError, ValueError, TypeError):
                    raise DomainError(409, "The saved remote calendar version is unavailable. Sync the source again.") from None
                if (not isinstance(decoded, dict) or set(decoded) != {"master", "overrides"}
                        or not isinstance(decoded["master"], dict) or not isinstance(decoded["overrides"], list)
                        or len(decoded["overrides"]) > 200):
                    raise DomainError(409, "The saved remote calendar version is unavailable. Sync the source again.")
                subscription = row(connection, """SELECT s.*,h.timezone FROM calendar_subscriptions s
                    JOIN households h ON h.id=s.household_id WHERE s.id=:id AND s.household_id=:household""",
                    id=subscription_id, household=household)
                actor = {"id": user["id"], "role": user["role"], "household_id": household,
                         "timezone": subscription["timezone"]}
                desired_dates = {item.get("occurrenceDate") for item in decoded["overrides"]
                                 if isinstance(item, dict) and isinstance(item.get("occurrenceDate"), str)}
                master_id = master_mapping["event_id"] if master_mapping else conflict["event_id"]
                old_overrides = statement(connection, """SELECT override_item_id,occurrence_date
                    FROM calendar_occurrence_overrides WHERE household_id=:household AND series_item_id=:master""",
                    household=household, master=master_id).mappings().all()
                for old_override in old_overrides:
                    if old_override["occurrence_date"] in desired_dates:
                        continue
                    statement(connection, """DELETE FROM calendar_subscription_events WHERE household_id=:household
                        AND subscription_id=:subscription AND event_id=:event""",
                        household=household, subscription=subscription_id, event=old_override["override_item_id"])
                    statement(connection, """UPDATE items SET deleted_at=COALESCE(deleted_at,CURRENT_TIMESTAMP),
                        version=CASE WHEN deleted_at IS NULL THEN version+1 ELSE version END,
                        updated_at=CURRENT_TIMESTAMP WHERE household_id=:household AND id=:event""",
                        household=household, event=old_override["override_item_id"])
                    statement(connection, """DELETE FROM calendar_occurrence_overrides
                        WHERE household_id=:household AND override_item_id=:event""",
                        household=household, event=old_override["override_item_id"])
                    calendar_service.sync_event_reminder(connection, actor, old_override["override_item_id"])
                remote_metadata = {"href": conflict["resource_href"], "etag": conflict["last_remote_etag"]}
                _reconcile_source_series(connection, actor, subscription, uid, decoded["master"],
                                         decoded["overrides"], now, remote_metadata,
                                         preserve_assignment=True)
            elif conflict["safe_error_code"] == "remote_missing":
                if master_mapping:
                    subscription = row(connection, """SELECT s.*,h.timezone FROM calendar_subscriptions s
                        JOIN households h ON h.id=s.household_id WHERE s.id=:id AND s.household_id=:household""",
                        id=subscription_id, household=household)
                    actor = {"id": user["id"], "role": user["role"], "household_id": household,
                             "timezone": subscription["timezone"]}
                    _delete_local_series(connection, actor, subscription, uid, master_mapping["event_id"])
            else:
                raise DomainError(409, "The remote calendar version cannot be applied. Sync the source again.")
            statement(connection, """UPDATE calendar_outbound_jobs SET status='complete',safe_error_code=NULL,
                remote_payload=NULL,expected_etag=last_remote_etag,next_attempt_at=:now,
                updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household""",
                now=_iso(now), id=job_id, household=household)
        version = row(connection, """SELECT version FROM items
            WHERE id=:event AND household_id=:household AND kind='event'""",
            event=conflict["event_id"], household=household)
        mutation.finish(job_id, version["version"] if version else current["version"])
        connection.commit()
    return {"id": job_id, "status": "complete" if choice == "use_remote" else
            ("complete" if conflict["operation"] == "delete" and conflict["safe_error_code"] == "remote_missing"
             else "pending"), "choice": choice}


def _reconcile(database, subscription_id, household_id, records, response, now):
    from app import calendar_service
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        subscription = row(connection, """SELECT s.*,h.timezone,u.id AS actor_id,u.role AS actor_role
            FROM calendar_subscriptions s JOIN households h ON h.id=s.household_id
            JOIN users u ON u.id=s.created_by AND u.household_id=s.household_id
            WHERE s.id=:id AND s.household_id=:household AND s.archived_at IS NULL""",
            id=subscription_id, household=household_id)
        if not subscription:
            raise DomainError(404, "That calendar subscription was not found.")
        actor = {"id": subscription["actor_id"], "household_id": subscription["household_id"],
                 "role": subscription["actor_role"], "timezone": subscription["timezone"]}
        resource_metadata = (response.resource_metadata
                             if subscription["source_type"] == "caldav" else None)
        seen = set()
        for uid, master_fields, overrides in records:
            metadata = resource_metadata.get(uid) if resource_metadata is not None else None
            local_mapping = row(connection, """SELECT event_id,origin FROM calendar_subscription_events
                WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid
                  AND recurrence_id=''""", household=subscription["household_id"],
                subscription=subscription_id, uid=uid)
            if (subscription["source_type"] == "caldav" and subscription["sync_mode"] == "bidirectional"
                    and local_mapping and local_mapping["origin"] == "local"):
                identical = _same_local_series(connection, subscription, uid, master_fields, overrides)
                if identical:
                    _record_local_remote_match(connection, subscription, uid, metadata, now)
                else:
                    _record_local_conflict(connection, actor, subscription, uid, master_fields,
                                           overrides, metadata, now)
                local_mappings = statement(connection, """SELECT external_uid,recurrence_id
                    FROM calendar_subscription_events WHERE household_id=:household
                      AND subscription_id=:subscription AND external_uid=:uid""",
                    household=subscription["household_id"], subscription=subscription_id, uid=uid).mappings().all()
                seen.update((item["external_uid"], item["recurrence_id"]) for item in local_mappings)
                continue
            _master_id, event_keys = _reconcile_source_series(
                connection, actor, subscription, uid, master_fields, overrides, now, metadata)
            seen.update(event_keys)
        old = statement(connection, """SELECT external_uid,recurrence_id,event_id,origin FROM calendar_subscription_events
            WHERE household_id=:household AND subscription_id=:id""",
            household=subscription["household_id"], id=subscription_id).mappings().all()
        stale = [mapping for mapping in old if (mapping["external_uid"], mapping["recurrence_id"]) not in seen]
        handled_missing = set()
        for mapping in stale:
            uid = mapping["external_uid"]
            if (subscription["source_type"] == "caldav" and subscription["sync_mode"] == "bidirectional"
                    and mapping["origin"] == "local"):
                if uid in handled_missing:
                    continue
                handled_missing.add(uid)
                master_mapping = row(connection, """SELECT event_id FROM calendar_subscription_events
                    WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid
                      AND recurrence_id=''""", household=subscription["household_id"],
                    subscription=subscription_id, uid=uid)
                if not master_mapping:
                    continue
                local_event = row(connection, """SELECT deleted_at FROM items
                    WHERE household_id=:household AND id=:event AND kind='event'""",
                    household=subscription["household_id"], event=master_mapping["event_id"])
                job = row(connection, """SELECT id,operation,status,expected_etag FROM calendar_outbound_jobs
                    WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
                    household=subscription["household_id"], subscription=subscription_id, uid=uid)
                if job and job["operation"] == "delete":
                    statement(connection, """DELETE FROM calendar_subscription_events WHERE household_id=:household
                        AND subscription_id=:subscription AND external_uid=:uid""",
                        household=subscription["household_id"], subscription=subscription_id, uid=uid)
                    statement(connection, """UPDATE calendar_outbound_jobs SET status='complete',safe_error_code=NULL,
                        remote_payload=NULL,last_remote_etag=NULL,updated_at=CURRENT_TIMESTAMP
                        WHERE id=:id AND household_id=:household""", id=job["id"],
                        household=subscription["household_id"])
                    continue
                if not local_event or local_event["deleted_at"] is not None:
                    statement(connection, """DELETE FROM calendar_subscription_events WHERE household_id=:household
                        AND subscription_id=:subscription AND external_uid=:uid""",
                        household=subscription["household_id"], subscription=subscription_id, uid=uid)
                    continue
                if not job:
                    from app import calendar_service
                    calendar_service._queue_caldav_resource(
                        connection, actor, master_mapping["event_id"], subscription_id, "put")
                    job = row(connection, """SELECT id,operation,status,expected_etag FROM calendar_outbound_jobs
                        WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
                        household=subscription["household_id"], subscription=subscription_id, uid=uid)
                if job and job["operation"] == "put" and job["expected_etag"] is None:
                    # A create-only write is already safe when the feed has not
                    # observed the resource; If-None-Match protects it on retry.
                    continue
                if job:
                    statement(connection, """UPDATE calendar_outbound_jobs SET status='conflict',
                        safe_error_code='remote_missing',last_remote_etag=NULL,remote_payload=NULL,
                        next_attempt_at=:now,updated_at=CURRENT_TIMESTAMP
                        WHERE id=:id AND household_id=:household""", now=_iso(now), id=job["id"],
                        household=subscription["household_id"])
                continue
            if mapping["recurrence_id"]:
                statement(connection, """DELETE FROM calendar_occurrence_overrides
                    WHERE household_id=:household AND override_item_id=:event""",
                    household=subscription["household_id"], event=mapping["event_id"])
            statement(connection, """UPDATE items SET deleted_at=COALESCE(deleted_at,CURRENT_TIMESTAMP),
                version=CASE WHEN deleted_at IS NULL THEN version+1 ELSE version END,
                updated_at=CASE WHEN deleted_at IS NULL THEN CURRENT_TIMESTAMP ELSE updated_at END
                WHERE id=:event AND household_id=:household AND kind='event'""",
                event=mapping["event_id"], household=subscription["household_id"])
            calendar_service.sync_event_reminder(connection, actor, mapping["event_id"], now=now)
        statement(connection, """UPDATE calendar_subscriptions SET status='synced',safe_error_code=NULL,
            etag=:etag,last_modified=:modified,last_sync_at=:synced,next_sync_at=:next,failure_count=0,
            updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household""",
            etag=response.etag, modified=response.last_modified, synced=_iso(now),
            next=_iso(now + SYNC_INTERVAL), id=subscription_id, household=subscription["household_id"])
        record = _subscription_record(connection, subscription_id, subscription["household_id"])
        connection.commit()
    return {**_serialize_subscription(record), "eventCount": len(seen), "removed": len(stale)}


def sync_subscription(database, subscription_id, *, household_id, fetcher=fetch_feed,
                      caldav_fetcher=None, provider_fetcher=None, now=None):
    """Fetch and atomically reconcile one feed, preserving old events on failure."""
    if not isinstance(household_id, str) or not household_id:
        raise DomainError(404, "That calendar subscription was not found.")
    if not _SYNC_LOCK.acquire(blocking=False):
        raise DomainError(409, "A calendar feed sync is already running.")
    try:
        return _sync_subscription(database, subscription_id, household_id=household_id,
                                  fetcher=fetcher, caldav_fetcher=caldav_fetcher or fetch_caldav_feed,
                                  provider_fetcher=provider_fetcher, now=now)
    finally:
        _SYNC_LOCK.release()


def _sync_subscription(database, subscription_id, *, household_id, fetcher, caldav_fetcher,
                       provider_fetcher, now):
    moment = _utc_now(now)
    with database.connect() as connection:
        subscription = row(connection, """SELECT s.*,h.timezone FROM calendar_subscriptions s
            JOIN households h ON h.id=s.household_id WHERE s.id=:id AND s.household_id=:household
            AND s.archived_at IS NULL""", id=subscription_id, household=household_id)
    if not subscription:
        raise DomainError(404, "That calendar subscription was not found.")
    try:
        if subscription["source_type"] == "caldav":
            try:
                username, password = decrypt_caldav_credentials(
                    subscription["credentials_ciphertext"], subscription_id, subscription["household_id"])
            except DomainError:
                return _mark_failure(database, subscription_id, household_id, "invalid_response", moment)
            response = caldav_fetcher(subscription["source_url"], username, password)
        elif subscription["source_type"] in {"google", "microsoft"}:
            if provider_fetcher is None:
                from app.calendar_providers import provider_subscription_snapshot
                provider_fetcher = provider_subscription_snapshot
            response = provider_fetcher(database, subscription, now=moment)
        else:
            response = fetcher(subscription["source_url"], subscription["etag"], subscription["last_modified"])
        if not isinstance(response, FeedResponse) or type(response.status) is not int:
            raise FeedFetchError("invalid_response")
        response = FeedResponse(response.status, response.body,
                                _safe_validator(response.etag), _safe_validator(response.last_modified),
                                response.resource_metadata)
        if response.status == 304:
            with database.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                current = _subscription_record(connection, subscription_id, subscription["household_id"])
                if not current:
                    raise DomainError(404, "That calendar subscription was not found.")
                statement(connection, """UPDATE calendar_subscriptions SET status='synced',safe_error_code=NULL,
                    etag=COALESCE(:etag,etag),last_modified=COALESCE(:modified,last_modified),last_sync_at=:synced,
                    next_sync_at=:next,failure_count=0,updated_at=CURRENT_TIMESTAMP
                    WHERE id=:id AND household_id=:household""",
                    etag=_safe_validator(response.etag), modified=_safe_validator(response.last_modified),
                    synced=_iso(moment), next=_iso(moment + SYNC_INTERVAL), id=subscription_id,
                    household=household_id)
                current = _subscription_record(connection, subscription_id, subscription["household_id"])
                connection.commit()
            return _serialize_subscription(current)
        if response.status != 200 or not isinstance(response.body, bytes) or len(response.body) > MAX_FEED_BYTES:
            raise FeedFetchError("invalid_response" if response.status == 200 else "invalid_status")
        try:
            raw = response.body.decode("utf-8", errors="strict")
            records = calendar_service_read_ics(raw, subscription["timezone"])
        except Exception:
            return _mark_failure(database, subscription_id, household_id, "parse_error", moment)
        try:
            return _reconcile(database, subscription_id, household_id, records, response, moment)
        except DomainError:
            return _mark_failure(database, subscription_id, household_id, "parse_error", moment)
    except FeedFetchError as error:
        return _mark_failure(database, subscription_id, household_id, error.code, moment)
    except DomainError:
        raise
    except Exception:
        return _mark_failure(database, subscription_id, household_id, "network_error", moment)


def calendar_service_read_ics(raw, timezone_name):
    from app import calendar_service
    try:
        zone = ZoneInfo(timezone_name)
    except Exception:
        raise DomainError(422, "This household has an unsupported timezone.") from None
    return calendar_service.read_ics(raw, zone, allow_empty=True, max_bytes=MAX_FEED_BYTES,
                                     max_events=MAX_FEED_EVENTS)


def sync_due(database, *, now=None, max_jobs=2, fetcher=fetch_feed, provider_fetcher=None,
             allowed_sources=None):
    """Lease and process no more than two due feeds sequentially per poll."""
    moment = _utc_now(now)
    try:
        limit = max(0, min(2, int(max_jobs)))
    except (TypeError, ValueError, OverflowError):
        limit = 0
    if not limit:
        return []
    sources = ({"ics", "caldav", "google", "microsoft"} if allowed_sources is None
               else set(allowed_sources) & {"ics", "caldav", "google", "microsoft"})
    if not sources:
        return []
    lease_expiry = _iso(moment + timedelta(minutes=2))
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        due = statement(connection, """SELECT id,household_id FROM calendar_subscriptions
            WHERE archived_at IS NULL AND next_sync_at<=:now
              AND ((:allow_ics=1 AND source_type='ics') OR (:allow_caldav=1 AND source_type='caldav')
                OR (:allow_google=1 AND source_type='google') OR (:allow_microsoft=1 AND source_type='microsoft'))
            ORDER BY next_sync_at,id LIMIT :limit""", now=_iso(moment), limit=limit,
            allow_ics=int("ics" in sources), allow_caldav=int("caldav" in sources),
            allow_google=int("google" in sources), allow_microsoft=int("microsoft" in sources)).mappings().all()
        for subscription in due:
            statement(connection, """UPDATE calendar_subscriptions SET next_sync_at=:lease,
                updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household AND archived_at IS NULL""",
                lease=lease_expiry, id=subscription["id"], household=subscription["household_id"])
        connection.commit()
    results = []
    for subscription in due:
        try:
            results.append(sync_subscription(database, subscription["id"],
                                             household_id=subscription["household_id"],
                                             fetcher=fetcher, provider_fetcher=provider_fetcher, now=moment))
        except DomainError as error:
            if error.status != 409:
                raise
    return results


def start_worker(database, *, enabled, poll_seconds=None, allowed_sources=None, outbound_enabled=False):
    """Start the optional single-process feed worker only after explicit opt-in."""
    if not enabled:
        return None
    try:
        delay = float(poll_seconds if poll_seconds is not None else os.environ.get("CALENDAR_ICS_POLL_SECONDS", "30"))
    except (TypeError, ValueError):
        delay = 30.0
    delay = max(5.0, min(300.0, delay))
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            try:
                sync_due(database, max_jobs=2, allowed_sources=allowed_sources)
                if outbound_enabled and "caldav" in (allowed_sources or ()):
                    process_outbound_due(database, max_jobs=2)
            except Exception:
                pass
            stop.wait(delay)

    threading.Thread(target=loop, name="household-calendar-feeds", daemon=True).start()
    return stop


def _outbound_finish(database, job, *, now, status, error=None, etag=None, retry_at=None):
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        current = row(connection, """SELECT j.id,j.operation,j.external_uid,j.subscription_id,j.household_id,
                j.resource_href,s.archived_at,s.sync_mode FROM calendar_outbound_jobs j
            JOIN calendar_subscriptions s ON s.id=j.subscription_id AND s.household_id=j.household_id
            WHERE j.id=:id AND j.household_id=:household""", id=job["id"], household=job["household_id"])
        if not current or current["archived_at"] is not None or current["sync_mode"] != "bidirectional":
            connection.commit()
            return
        if status == "complete" and current["operation"] == "delete":
            statement(connection, """DELETE FROM calendar_subscription_events
                WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
                household=current["household_id"], subscription=current["subscription_id"],
                uid=current["external_uid"])
        elif status == "complete" and current["operation"] == "put":
            statement(connection, """UPDATE calendar_subscription_events SET last_seen_at=:seen,
                remote_href=:href,remote_etag=:etag,origin='local'
                WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
                seen=_iso(now), href=current["resource_href"], etag=etag,
                household=current["household_id"], subscription=current["subscription_id"],
                uid=current["external_uid"])
        statement(connection, """UPDATE calendar_outbound_jobs SET status=:status,
            next_attempt_at=:next,safe_error_code=:error,last_remote_etag=:etag,
            updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household""",
            status=status, next=_iso(retry_at or now), error=error, etag=etag,
            id=current["id"], household=current["household_id"])
        connection.commit()


def process_outbound_due(database, *, now=None, max_jobs=2, writer=write_caldav_resource):
    """Process at most two durable conditional CalDAV resource writes per poll."""
    moment = _utc_now(now)
    try:
        limit = max(0, min(2, int(max_jobs)))
    except (TypeError, ValueError, OverflowError):
        limit = 0
    if not limit or not _OUTBOUND_LOCK.acquire(blocking=False):
        return []
    try:
        with database.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            due = statement(connection, """SELECT j.*,s.source_url,s.credentials_ciphertext
                FROM calendar_outbound_jobs j
                JOIN calendar_subscriptions s ON s.id=j.subscription_id AND s.household_id=j.household_id
                JOIN items i ON i.id=j.event_id AND i.household_id=j.household_id AND i.kind='event'
                JOIN calendar_events e ON e.item_id=i.id AND e.household_id=i.household_id
                WHERE j.status IN ('pending','retrying') AND j.next_attempt_at<=:now
                  AND s.source_type='caldav' AND s.sync_mode='bidirectional' AND s.archived_at IS NULL
                  AND COALESCE(NULLIF(e.ics_uid,''),e.item_id || '@household-six.local')=j.external_uid
                ORDER BY j.next_attempt_at,j.id LIMIT :limit""",
                now=_iso(moment), limit=limit).mappings().all()
            claimed = []
            for job in due:
                attempts = min(12, int(job["attempt_count"]) + 1)
                lease = moment + timedelta(minutes=2)
                statement(connection, """UPDATE calendar_outbound_jobs SET status='retrying',
                    attempt_count=:attempts,next_attempt_at=:lease,safe_error_code=NULL,
                    updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household
                      AND status IN ('pending','retrying') AND next_attempt_at<=:now""",
                    attempts=attempts, lease=_iso(lease), id=job["id"], household=job["household_id"],
                    now=_iso(moment))
                claimed.append({**dict(job), "attempt_count": attempts})
            connection.commit()
        outcomes = []
        for job in claimed:
            try:
                username, password = decrypt_caldav_credentials(
                    job["credentials_ciphertext"], job["subscription_id"], job["household_id"])
            except DomainError:
                _outbound_finish(database, job, now=moment, status="error", error="credentials_unavailable")
                outcomes.append({"id": job["id"], "status": "error", "safeErrorCode": "credentials_unavailable"})
                continue
            method = "PUT" if job["operation"] == "put" else "DELETE"
            try:
                response = writer(job["source_url"], job["resource_href"], username, password,
                                  method=method, body=job["payload"], etag=job["expected_etag"])
                if not isinstance(response, FeedResponse) or type(response.status) is not int:
                    raise FeedFetchError("invalid_response")
                response_etag = _safe_validator(response.etag)
                if method == "PUT" and response.status in {200, 201, 204}:
                    if response_etag is None:
                        _outbound_finish(database, job, now=moment, status="conflict",
                                         error="precondition_failed")
                        outcomes.append({"id": job["id"], "status": "conflict",
                                         "safeErrorCode": "precondition_failed"})
                    else:
                        _outbound_finish(database, job, now=moment, status="complete", etag=response_etag)
                        outcomes.append({"id": job["id"], "status": "complete"})
                    continue
                if method == "DELETE" and response.status in {200, 204, 404}:
                    _outbound_finish(database, job, now=moment, status="complete")
                    outcomes.append({"id": job["id"], "status": "complete"})
                    continue
                if response.status in {409, 412}:
                    _outbound_finish(database, job, now=moment, status="conflict",
                                     error="precondition_failed", etag=response_etag)
                    outcomes.append({"id": job["id"], "status": "conflict",
                                     "safeErrorCode": "precondition_failed"})
                    continue
                if response.status == 404 and method == "PUT":
                    _outbound_finish(database, job, now=moment, status="conflict", error="remote_missing")
                    outcomes.append({"id": job["id"], "status": "conflict", "safeErrorCode": "remote_missing"})
                    continue
                raise FeedFetchError("invalid_status")
            except FeedFetchError as failure:
                safe_error = "network_error" if failure.code in {"network_error", "dns_error"} else "invalid_status"
                if job["attempt_count"] >= 12:
                    status, retry_at = "error", moment
                else:
                    status = "retrying"
                    retry_at = moment + timedelta(seconds=RETRY_DELAYS[
                        min(job["attempt_count"] - 1, len(RETRY_DELAYS) - 1)])
                _outbound_finish(database, job, now=moment, status=status, error=safe_error, retry_at=retry_at)
                outcomes.append({"id": job["id"], "status": status, "safeErrorCode": safe_error})
            except Exception:
                status = "error" if job["attempt_count"] >= 12 else "retrying"
                retry_at = (moment if status == "error" else moment + timedelta(seconds=RETRY_DELAYS[
                    min(job["attempt_count"] - 1, len(RETRY_DELAYS) - 1)]))
                _outbound_finish(database, job, now=moment, status=status, error="network_error", retry_at=retry_at)
                outcomes.append({"id": job["id"], "status": status, "safeErrorCode": "network_error"})
        return outcomes
    finally:
        _OUTBOUND_LOCK.release()
