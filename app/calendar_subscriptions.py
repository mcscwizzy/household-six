"""Bounded, read-only HTTPS transport for household iCalendar subscriptions."""
from dataclasses import dataclass
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit


MAX_FEED_BYTES = 512 * 1024
FETCH_TIMEOUT_SECONDS = 5
MAX_URL_LENGTH = 2048
MAX_VALIDATOR_LENGTH = 512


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
            if not parsed.is_global:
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


def _system_resolver(host):
    return socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)


def validate_feed_url(url, resolver=_system_resolver):
    """Validate the public HTTPS destination and return its pinned request tuple."""
    if not isinstance(url, str) or not 1 <= len(url) <= MAX_URL_LENGTH:
        raise FeedFetchError("invalid_url")
    if any(ord(character) < 0x20 or ord(character) == 0x7f for character in url) or "\\" in url:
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
            if not literal.is_global:
                raise FeedFetchError("unsafe_destination")
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        if len(target) > MAX_URL_LENGTH:
            raise FeedFetchError("invalid_url")
    except FeedFetchError:
        raise
    except Exception:
        raise FeedFetchError("invalid_url") from None
    address = _resolved_addresses(host, resolver) if "literal" not in locals() else host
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
            or any(ord(character) < 0x20 or ord(character) == 0x7f for character in value)):
        raise FeedFetchError("invalid_response")
    return value


def fetch_feed(url, etag=None, last_modified=None, *, resolver=_system_resolver, connection_factory=None):
    """Fetch one public HTTPS iCalendar response without redirects or unbounded reads."""
    host, address, target = validate_feed_url(url, resolver=resolver)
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
        connection = factory(host, address, FETCH_TIMEOUT_SECONDS, ssl.create_default_context())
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
            try:
                connection.close()
            except Exception:
                pass
