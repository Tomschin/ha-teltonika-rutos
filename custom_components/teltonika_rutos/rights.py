"""Which router rights a feature needs, and whether the user has them.

RutOS answers ``users/acls/options`` with the rights of the logged-in user:
``{"api": {"/sim_switch/*": ["read", "write"], "/data_usage/*": ["read"], ...}}``.
Each feature lists the API paths it reads (its endpoints) and writes; the
options show per feature which rights are needed, and whether they are there.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any

EP_ACLS = "users/acls/options"

READ = "read"
WRITE = "write"

# Result of a check, worst first.
RIGHTS_NO_READ = "no_read"
RIGHTS_NO_WRITE = "no_write"
RIGHTS_OK = "ok"
RIGHTS_UNKNOWN = "unknown"

# Router menu page behind an API path (System > Administration > Access
# Control grants rights per page); first matching prefix wins.
_PAGES: tuple[tuple[str, str], ...] = (
    ("modems/", "Network → Mobile"),
    ("sim_cards/", "Network → Mobile → SIM"),
    ("sim_switch/", "Network → Mobile → SIM switch"),
    ("data_limit/", "Network → Mobile → Data limit"),
    ("data_usage/", "Network → Mobile"),
    ("messages/", "Services → Mobile Utilities → Messages"),
    ("gps/", "Services → GPS"),
    ("interfaces/", "Network → Interfaces"),
    ("io/scheduler/", "Services → Input/Output → Scheduler"),
    ("io/", "Services → Input/Output"),
    ("impulse_counter/", "Services → Input/Output → Impulse Counter"),
    ("package_manager/", "System → Package Manager"),
    ("wireless/", "Network → Wireless"),
    ("dhcp/", "Status → Network → LAN"),
    ("topology/", "Status → Network → Topology"),
    ("failover/", "Network → Failover"),
    ("internet_connection/", "Network → Internet Status"),
    ("speedtest/", "System → Maintenance → Speed Test"),
    ("tailscale/", "Services → VPN → Tailscale"),
    ("openvpn/", "Services → VPN → OpenVPN"),
    ("ipsec/", "Services → VPN → IPsec"),
    ("starlink/", "Status → Starlink"),
    ("firmware/", "System → Firmware"),
    ("fota/", "System → Firmware"),
    ("services/", "Status → Services"),
    ("profiles/", "System → Administration → Profiles"),
    ("system/device/", "System → Device"),
    ("integrity/", "System → Maintenance → Integrity"),
    ("ports_settings/", "Network → Ports"),
    ("network/devices/", "Network → Devices"),
    ("dot1x/", "Network → Ports → 802.1X"),
    ("ddns/", "Services → Dynamic DNS"),
    ("samba/", "Services → Network Shares"),
    ("hotspot/", "Services → Hotspot"),
    ("rms/", "Services → Cloud Solutions → RMS"),
)


def page(path: str) -> str:
    """Router menu page that grants the right for an API path."""
    path = path.lstrip("/")
    return next((name for prefix, name in _PAGES if path.startswith(prefix)), path)


def parse_acls(data: Any) -> dict[str, set[str]] | None:
    """Rights from ``users/acls/options``: pattern -> {"read", "write"}."""
    api = data.get("api") if isinstance(data, Mapping) else None
    if not isinstance(api, Mapping):
        return None
    return {
        str(pattern): {str(p) for p in perms}
        for pattern, perms in api.items()
        if isinstance(perms, (list, tuple, set))
    }


def allowed(acls: Mapping[str, set[str]], path: str, mode: str) -> bool:
    """May the user read/write this API path?"""
    # Placeholders like {modem_id} stand for any id.
    path = "/" + re.sub(r"\{[^}]*\}", "x", path.lstrip("/"))
    for pattern, perms in acls.items():
        if mode not in perms:
            continue
        if fnmatchcase(path, pattern) or path == pattern.rstrip("*").rstrip("/"):
            return True
    return False


@dataclass(frozen=True, slots=True)
class RightsCheck:
    """Rights a feature needs and the result of checking them."""

    state: str
    read_pages: tuple[str, ...]
    write_pages: tuple[str, ...]
    # Pages the user lacks the right for.
    missing: tuple[str, ...] = ()


def _pages(paths: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(page(p) for p in paths))


def check(
    reads: Iterable[str],
    writes: Iterable[str],
    acls: Mapping[str, set[str]] | None,
    readable: bool | None = None,
) -> RightsCheck:
    """Check the rights for these reads and writes.

    ``acls`` None: the rights could not be read; ``readable`` (the router's
    answer when the feature was probed) then still tells about reading.
    """
    reads, writes = tuple(reads), tuple(writes)
    read_pages, write_pages = _pages(reads), _pages(writes)
    if acls is None:
        if readable is False:
            return RightsCheck(RIGHTS_NO_READ, read_pages, write_pages, read_pages)
        return RightsCheck(RIGHTS_UNKNOWN, read_pages, write_pages)
    no_read = [p for p in reads if not allowed(acls, p, READ)]
    if no_read or readable is False:
        return RightsCheck(
            RIGHTS_NO_READ, read_pages, write_pages, _pages(no_read) or read_pages
        )
    no_write = [p for p in writes if not allowed(acls, p, WRITE)]
    if no_write:
        return RightsCheck(RIGHTS_NO_WRITE, read_pages, write_pages, _pages(no_write))
    return RightsCheck(RIGHTS_OK, read_pages, write_pages)
