"""Explicit reverse-proxy trust configuration for Uvicorn."""
from __future__ import annotations

import ipaddress


def trusted_proxy_settings(value: str | None) -> tuple[bool, str]:
    """Return Uvicorn proxy-header options for an explicit IP/CIDR allowlist.

    Forwarded headers are disabled by default. Hostnames, empty list entries,
    wildcard values, and catch-all networks are rejected so an environment typo
    cannot silently expand the set of peers allowed to assert client identity.
    """
    if value is None or not value.strip():
        return False, ""

    entries = value.split(",")
    trusted = []
    for entry in entries:
        candidate = entry.strip()
        if not candidate or candidate == "*":
            raise ValueError("TRUSTED_PROXY_IPS must contain explicit IP addresses or CIDR networks.")
        try:
            network = ipaddress.ip_network(candidate, strict=False)
        except ValueError as exc:
            raise ValueError("TRUSTED_PROXY_IPS must contain explicit IP addresses or CIDR networks.") from exc
        if network.prefixlen == 0:
            raise ValueError("TRUSTED_PROXY_IPS cannot contain a catch-all network.")
        normalized = str(network)
        if normalized not in trusted:
            trusted.append(normalized)

    return True, ",".join(trusted)
