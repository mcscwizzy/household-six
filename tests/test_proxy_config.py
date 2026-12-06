"""Trusted reverse-proxy address handling tests."""
import asyncio
import unittest

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.proxy import trusted_proxy_settings


class TrustedProxySettingsTest(unittest.TestCase):
    def test_proxy_headers_are_disabled_by_default(self):
        self.assertEqual(trusted_proxy_settings(None), (False, ""))
        self.assertEqual(trusted_proxy_settings("  "), (False, ""))

    def test_only_explicit_ip_addresses_and_networks_are_trusted(self):
        self.assertEqual(
            trusted_proxy_settings("127.0.0.1, 10.20.0.0/24, 2001:db8::1"),
            (True, "127.0.0.1/32,10.20.0.0/24,2001:db8::1/128"),
        )

    def test_wildcards_hostnames_and_malformed_entries_fail_closed(self):
        for value in ("*", "0.0.0.0/0", "proxy.home.arpa", "127.0.0.1,", ",127.0.0.1", "127.0.0.1,,10.0.0.0/8"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    trusted_proxy_settings(value)

    def test_forwarded_client_and_scheme_are_used_only_from_trusted_peer(self):
        async def observed_scope(trusted_hosts, peer):
            observed = {}

            async def capture(scope, receive, send):
                observed.update(client=scope["client"], scheme=scope["scheme"])

            app = ProxyHeadersMiddleware(capture, trusted_hosts=trusted_hosts)
            scope = {
                "type": "http",
                "client": peer,
                "scheme": "http",
                "headers": [
                    (b"x-forwarded-for", b"203.0.113.9"),
                    (b"x-forwarded-proto", b"https"),
                ],
            }
            await app(scope, None, None)
            return observed

        _, trusted = trusted_proxy_settings("127.0.0.1")
        accepted = asyncio.run(observed_scope(trusted, ("127.0.0.1", 50123)))
        self.assertEqual(accepted, {"client": ("203.0.113.9", 0), "scheme": "https"})

        _, trusted = trusted_proxy_settings("10.0.0.5")
        rejected = asyncio.run(observed_scope(trusted, ("127.0.0.1", 50123)))
        self.assertEqual(rejected, {"client": ("127.0.0.1", 50123), "scheme": "http"})


if __name__ == "__main__":
    unittest.main()
