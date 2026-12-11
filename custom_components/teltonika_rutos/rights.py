"""Which router page grants the right for an API path (for Repairs texts)."""

from __future__ import annotations

# Router menu page behind an API path (System > Administration > Access
# Control grants rights per page); first matching prefix wins.
_PAGES: tuple[tuple[str, str], ...] = (
    ("modems/", "Network → Mobile"),
    ("sim_cards/", "Network → Mobile → SIM"),
    ("sim_switch/", "Network → Mobile → SIM switch"),
    ("data_limit/", "Network → Mobile → Data limit"),
    ("data_usage/", "Network → Mobile"),
    ("gps/", "Services → GPS"),
    ("interfaces/", "Network → Interfaces"),
    ("io/", "Services → Input/Output"),
    ("package_manager/", "System → Package Manager"),
    ("wireless/", "Network → Wireless"),
    ("dhcp/", "Status → Network → LAN"),
    ("topology/", "Status → Network → Topology"),
    ("failover/", "Network → Failover"),
    ("internet_connection/", "Network → Internet Status"),
    ("speedtest/", "System → Maintenance → Speed Test"),
    ("tailscale/", "Services → VPN → Tailscale"),
    ("firmware/", "System → Firmware"),
    ("fota/", "System → Firmware"),
    ("services/", "Status → Services"),
    ("system/device/", "System → Device"),
    ("integrity/", "System → Maintenance → Integrity"),
    ("ports_settings/", "Network → Ports"),
    ("network/devices/", "Network → Devices"),
    ("samba/", "Services → Network Shares"),
)


def page(path: str) -> str:
    """Router menu page that grants the right for an API path."""
    path = path.lstrip("/")
    return next((name for prefix, name in _PAGES if path.startswith(prefix)), path)
