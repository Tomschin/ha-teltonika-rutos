"""Roughly how many entities each feature would create, for the setup dialog."""

from __future__ import annotations

from typing import Any

from .catalog import (
    DEVICE_FIRMWARE,
    EP_DHCP_LEASES,
    EP_INTERFACES_CONFIG,
    EP_MODEM_FW,
    EP_PACKAGES,
    EP_SIM_CARDS_STATUS,
    EP_SIM_SWITCH_CONFIG,
    EP_TOPOLOGY_SCAN,
    EP_WIFI_INTERFACES,
    GROUP_CLIENTS,
    GROUP_CLIENTS_WIRED,
    GROUP_DATA_USAGE,
    GROUP_GNSS,
    GROUP_IO,
    GROUP_MOBILE,
    GROUP_SIM_CARDS,
    GROUP_SIM_SWITCH,
    GROUP_SPEEDTEST,
    GROUP_WAN,
    GROUP_WAN_CONTROL,
    GROUPS_BY_KEY,
    STATUS_OK,
    area_groups,
    flatten,
)
from .parse import (
    MODEM_FIELDS,
    newest_scan,
    parse_clients,
    parse_io,
    parse_modems,
    parse_usage_month,
    parse_wan,
    parse_wan_links,
)

# Not sensors: shown as device details.
_MODEM_DETAILS = {"model", "firmware"}
# Restart connection, switch SIM, restart modem.
_MODEM_BUTTONS = 3
# Location, fix, altitude, speed, course, satellites, "home follows".
_GPS_ENTITIES = 7
# Router update, FOTA switch, update preference, notifications.
_FIRMWARE_ENTITIES = 4


def _list(data: Any) -> list[dict[str, Any]]:
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _hand_made(group: str, responses: dict[str, Any]) -> int:
    """Entities a platform builds for a group (besides the generic ones)."""
    if group == GROUP_MOBILE:
        modems = parse_modems(responses.get("modems/status"))
        return sum(
            _MODEM_BUTTONS
            + sum(m.get(k) is not None for k in MODEM_FIELDS if k not in _MODEM_DETAILS)
            for m in modems.values()
        )
    if group == GROUP_DATA_USAGE:
        return 2 if parse_usage_month(responses.get("data_usage/month/status")) else 0
    if group == GROUP_SIM_CARDS:
        return len({s.get("modem") for s in _list(responses.get(EP_SIM_CARDS_STATUS))})
    if group == GROUP_SIM_SWITCH:
        return sum(bool(s.get("id")) for s in _list(responses.get(EP_SIM_SWITCH_CONFIG)))
    if group == GROUP_WAN:
        wan = parse_wan(responses.get("interfaces/status"))
        if wan is None:
            return 0
        values = (wan.connected, wan.ip, wan.ipv6, wan.interface, wan.wan_type)
        return sum(v is not None for v in values)
    if group == GROUP_WAN_CONTROL:
        links = parse_wan_links(responses.get(EP_INTERFACES_CONFIG))
        return len(links) + 1 if links else 0
    if group == GROUP_SPEEDTEST:
        return 1
    if group == GROUP_GNSS:
        return _GPS_ENTITIES
    if group == GROUP_IO:
        return len(parse_io(responses.get("io/status")))
    if group == GROUP_CLIENTS:
        clients = parse_clients(
            responses.get(EP_WIFI_INTERFACES), responses.get(EP_DHCP_LEASES), None
        )
        # One sensor with their number, one tracker per connected device.
        return 1 + sum(c.connected for c in clients.values())
    if group == GROUP_CLIENTS_WIRED:
        clients = parse_clients(None, None, newest_scan(responses.get(EP_TOPOLOGY_SCAN)))
        return sum(c.connected for c in clients.values())
    return 0


def count_entities(area: str, status: dict[str, str], responses: dict[str, Any]) -> int:
    """Entities the feature would create on this router, roughly."""
    count = _FIRMWARE_ENTITIES if area == DEVICE_FIRMWARE else 0
    if area == DEVICE_FIRMWARE:
        count += sum(
            bool(p.get("installed_version")) for p in _list(responses.get(EP_PACKAGES))
        )
        modem_fw = responses.get(EP_MODEM_FW)
        if isinstance(modem_fw, dict):
            count += len(_list(modem_fw.get("modems")))
    for key in area_groups(area):
        if status.get(key) != STATUS_OK:
            continue
        group = GROUPS_BY_KEY[key]
        count += _hand_made(key, responses)
        if not group.generic:
            continue
        for endpoint in group.endpoints:
            for path in flatten(responses.get(endpoint)):
                if group.curated and group.is_covered(path):
                    continue
                count += group.is_enabled_field(endpoint, path)
    return count
