"""Redaction of personal data in raw RutOS API responses.

Shared by the HA diagnostics download and ``tools/rutos_probe.py``, so both
hide the same things. Plain Python on purpose: no Home Assistant imports, the
probe tool loads this file directly.

Rule of thumb: when in doubt, redact. Keys are matched case-insensitively,
either exactly (``EXACT``) or by substring (``PARTS``); the whole value is
replaced, including nested lists/dicts (e.g. ``route``, ``ipv4-address``).
"""

from __future__ import annotations

import re
from typing import Any

REDACTED = "**REDACTED**"

# Whole key must match.
EXACT = frozenset(
    {
        # credentials / access
        "password",
        "key",  # Wi-Fi key (wireless/interfaces/config)
        "username",
        "host",
        "token",
        # identity of device and SIM
        "sn",
        "eid",  # eSIM id
        "number",
        # location: GNSS and cell (cell id + area + physical id locate the user)
        "lat",
        "lon",
        "lng",
        "lac",
        "tac",
        "ci",
        "pci",
        "pcid",
        # network layout
        "ip",
        "wan_ip",
        "default_ip",
        "route",
        "apn",
        "dns-search",
        # names the user chose for the router (can identify a person/place)
        "device_name",
        "hostname",
        "custom_name",
    }
)

# Key containing one of these substrings.
PARTS = (
    "iccid",
    "imei",
    "imsi",
    "msisdn",
    "phone",
    "serial",
    "mac",  # mac, macEth, macaddr, mac_wifi
    "latitude",
    "longitude",
    "cellid",
    "cell_id",
    "addr",  # address, ipaddrs, gwaddr, dnsaddrs, ipv4-address, local-address
    "dns-server",
    "gateway",
    "nexthop",
    "prefix",  # ip6prefix, ipv6-prefix, ipv6-prefix-assignment
    "neighbor",
    "track_ip",
    "_ip",  # src_ip, external_ip, wan_ip, default_ip, ..._ipv4/_ipv6
    "ssid",
    "passw",
    "psk",
    "secret",
    "_key",  # private_key, public_key (WireGuard), auth_key
    "private",
    "token",
)

# Credentials: never shown anywhere, not even as a local sensor.
_CREDENTIAL_EXACT = frozenset({"password", "key", "token", "secret"})
_CREDENTIAL_PARTS = ("passw", "psk", "secret", "_key", "private", "token")


# Values that are addresses whatever key they sit under (e.g. topology "ipv6").
_ADDRESS_RE = re.compile(
    r"^(\d{1,3}(\.\d{1,3}){3}(/\d{1,2}|:\d{1,5})?"  # IPv4, prefix or port
    r"|[0-9a-fA-F]{0,4}(:[0-9a-fA-F]{0,4}){3,7}(/\d{1,3})?"  # IPv6 (4+ groups)
    r"|[0-9a-fA-F:]*::[0-9a-fA-F:]*(/\d{1,3})?"  # IPv6 with ::
    r"|[0-9a-fA-F]{2}([:-][0-9a-fA-F]{2}){5})$"  # MAC
)


def looks_like_address(value: Any) -> bool:
    """IP/MAC address in a string value?"""
    return isinstance(value, str) and bool(_ADDRESS_RE.match(value.strip()))


def is_sensitive(key: str) -> bool:
    """Should the value under this key be hidden?"""
    low = key.lower()
    return low in EXACT or any(part in low for part in PARTS)


def is_credential(key: str) -> bool:
    """Password, key or token? (Everything else may become a local sensor.)"""
    low = key.lower()
    return low in _CREDENTIAL_EXACT or any(part in low for part in _CREDENTIAL_PARTS)


def redact(obj: Any) -> Any:
    """Return a copy of ``obj`` with all sensitive values replaced."""
    if isinstance(obj, dict):
        return {
            k: (REDACTED if isinstance(k, str) and is_sensitive(k) else redact(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if looks_like_address(obj):
        return REDACTED
    return obj
