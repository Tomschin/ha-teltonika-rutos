"""Defensive parsing of RutOS API payloads.

Field names vary between RutOS releases and device families, so every value
is looked up via a list of candidate keys (dotted paths allowed). Anything
not found yields ``None`` and the corresponding entity is simply not created.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .redact import is_credential

_MISSING_STRINGS = {"", "n/a", "na", "-", "none", "null", "unknown"}
_VERSION_RE = re.compile(r"(\d+(?:\.\d+){1,4})")


def dig(data: Any, *paths: str) -> Any:
    """Return the first non-empty value found under any of the dotted paths."""
    for path in paths:
        cur = data
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
                cur = cur[int(part)]
            else:
                cur = None
                break
        if not _is_missing(cur):
            return cur
    return None


def find_key(data: Any, *names: str, max_depth: int = 4) -> Any:
    """Breadth-first search for the first key matching one of ``names``."""
    level = [data]
    for _ in range(max_depth):
        nxt: list[Any] = []
        for node in level:
            if isinstance(node, dict):
                for name in names:
                    if name in node and not _is_missing(node[name]):
                        return node[name]
                nxt.extend(v for v in node.values() if isinstance(v, (dict, list)))
            elif isinstance(node, list):
                nxt.extend(v for v in node if isinstance(v, (dict, list)))
        level = nxt
    return None


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and value.strip().lower() in _MISSING_STRINGS


def to_float(value: Any) -> float | None:
    """Coerce numbers delivered as strings (``"-69"``, ``"16 dB"``)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = re.search(r"-?\d+(?:\.\d+)?", value)
        if match:
            return float(match.group())
    return None


_NUMBER_WITH_UNIT = re.compile(r"\s*-?\d+(?:\.\d+)?\s*[^\d\s]*\s*")


def is_number(value: Any) -> bool:
    """Is this a number, maybe with a unit (``"-69"``, ``"16 dB"``)? Stricter
    than ``to_float``, which also finds the digits in ``"server03.example"``."""
    if isinstance(value, str):
        return _NUMBER_WITH_UNIT.fullmatch(value) is not None
    return to_float(value) is not None


def _to_int(value: Any) -> int | None:
    number = to_float(value)
    return None if number is None else round(number)


def to_bool(value: Any) -> bool | None:
    """Coerce RutOS booleans (``true``, ``"1"``, ``"yes"``)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"1", "true", "yes", "on", "up", "connected", "enabled"}:
            return True
        if low in {"0", "false", "no", "off", "down", "disconnected", "disabled"}:
            return False
    return None


def version_tuple(version: str | None) -> tuple[int, ...] | None:
    """``RUTC_R_00.07.24.8`` -> ``(0, 7, 24, 8)``."""
    if not version:
        return None
    match = _VERSION_RE.search(str(version))
    if not match:
        return None
    return tuple(int(p) for p in match.group(1).split("."))


# --------------------------------------------------------------------------- #
# Device                                                                      #
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class DeviceInfo:
    """Identity of the router."""

    model: str | None = None
    name: str | None = None
    serial: str | None = None
    mac: str | None = None
    firmware: str | None = None
    hostname: str | None = None
    hw_version: str | None = None
    uptime: float | None = None


_PRODUCT_CODE_RE = re.compile(r"^([A-Z]{3,4})(\d{2,3})")


def _model_from(system: Any) -> str | None:
    # mnfinfo.name is the order code: "RUTC5021XXXX" -> "RUTC50",
    # "RUT241010000" -> "RUT241", "TRB140003000" -> "TRB140".
    # Four-letter families (RUTX, RUTC, RUTM) use two digits, others three.
    code = dig(system, "mnfinfo.name")
    if isinstance(code, str) and (match := _PRODUCT_CODE_RE.match(code)):
        letters, digits = match.groups()
        if len(letters) == 4:
            digits = digits[:2]
        elif len(digits) == 3:
            return letters + digits
        else:
            digits = ""
        if digits:
            return letters + digits
    model = dig(system, "static.model", "board.model.name")
    return model if isinstance(model, str) else None


def parse_device(system: Any) -> DeviceInfo:
    """Parse ``GET /system/device/status``.

    Example (RUTC50, R_00.07.24.8): ``mnfinfo.{name,serial,mac,hwver}``,
    ``static.{fw_version,device_name,hostname,model}``. No uptime here; it is
    taken from the loopback interface in ``parse_uptime``.
    """
    return DeviceInfo(
        model=_model_from(system),
        name=dig(system, "static.device_name", "static.hostname")
        or find_key(system, "device_name", "hostname"),
        serial=dig(system, "mnfinfo.serial", "mnfinfo.sn", "static.serial")
        or find_key(system, "serial", "serial_number", "sn"),
        mac=dig(system, "mnfinfo.mac", "mnfinfo.mac_eth", "static.mac")
        or find_key(system, "mac", "mac_address"),
        firmware=dig(system, "static.fw_version", "static.firmware")
        or find_key(system, "fw_version", "firmware_version"),
        hostname=dig(system, "static.hostname") or find_key(system, "hostname"),
        hw_version=dig(system, "mnfinfo.hwver", "static.hw_version"),
        uptime=to_float(dig(system, "uptime", "static.uptime")),
    )


def parse_hardware(system: Any) -> dict[str, bool | None]:
    """Which optional hardware the router reports in ``board``.

    ``None`` means "unknown" (older firmware or stripped response): the
    integration then falls back to probing the endpoint.
    Example (RUTC50): ``board.hwinfo.{gps,mobile,wifi,...}``, ``board.modems[]``.
    """
    hwinfo = dig(system, "board.hwinfo")
    modems = dig(system, "board.modems")
    has_modem: bool | None = None
    if isinstance(modems, list):
        has_modem = bool(modems)
    elif isinstance(hwinfo, dict) and "mobile" in hwinfo:
        has_modem = to_bool(hwinfo.get("mobile"))
    has_gps: bool | None = None
    if isinstance(hwinfo, dict) and "gps" in hwinfo:
        has_gps = to_bool(hwinfo.get("gps"))
    elif isinstance(modems, list):
        has_gps = any(to_bool(m.get("gps")) for m in modems if isinstance(m, dict))
    has_io: bool | None = None
    if isinstance(hwinfo, dict) and ("ios" in hwinfo or "io" in hwinfo):
        has_io = bool(to_bool(hwinfo.get("ios")) or to_bool(hwinfo.get("io")))
    has_wifi: bool | None = None
    if isinstance(hwinfo, dict) and "wifi" in hwinfo:
        has_wifi = to_bool(hwinfo.get("wifi"))
    return {"mobile": has_modem, "gnss": has_gps, "io": has_io, "wifi": has_wifi}


@dataclass(slots=True)
class IoPin:
    """One input/output pin from ``io/status``."""

    id: str
    name: str
    direction: str | None
    state: bool | None
    state_text: str | None


def parse_io(data: Any) -> dict[str, IoPin]:
    """``io/status``: list of pins, e.g. ``{"id": "din1", "direction": "in",
    "value": 0, "io_name": "Input", "custom_name": ..., "hr_state": ...}``."""
    pins: dict[str, IoPin] = {}
    if not isinstance(data, list):
        return pins
    for item in data:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        pin_id = str(item["id"])
        name = item.get("custom_name") or item.get("io_name") or pin_id
        pins[pin_id] = IoPin(
            id=pin_id,
            name=str(name),
            direction=item.get("direction"),
            state=to_bool(item.get("value")),
            state_text=item.get("hr_state"),
        )
    return pins


@dataclass(slots=True)
class Client:
    """A device in the router's network (Wi-Fi client, name from DHCP)."""

    mac: str
    hostname: str | None = None
    ip: str | None = None
    connected: bool = False
    # How it is connected right now: Wi-Fi association / found by the LAN scan.
    wifi: bool = False
    wired: bool = False
    band: str | None = None
    signal: int | None = None
    # LAN port of a wired device ("LAN 1"), if the router knows it.
    port: str | None = None
    # Router network the device is in ("lan", "guest", ...), and the Wi-Fi name.
    network: str | None = None
    ssid: str | None = None


def _norm_mac(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    mac = value.strip().lower().replace("-", ":")
    return mac if re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", mac) else None


def parse_clients(
    wireless: Any, leases: Any, scan: dict[str, Any] | None = None
) -> dict[str, Client]:
    """Devices by MAC: connected = associated with one of the router's Wi-Fi
    access points (``wireless/interfaces/status`` -> ``clients``), or found
    as a wired device by the router's last LAN scan (``scan``, one entry of
    ``topology/scan/status``). DHCP leases (``dhcp/leases/ipv4/status``) only
    add names and addresses; a lease lasts for hours after a device left, so
    it says nothing about presence."""
    clients: dict[str, Client] = {}
    if isinstance(wireless, list):
        for iface in wireless:
            if not isinstance(iface, dict) or iface.get("mode") not in (None, "ap"):
                continue
            for item in iface.get("clients") or []:
                if not isinstance(item, dict):
                    continue
                mac = _norm_mac(item.get("macaddr"))
                if not mac:
                    continue
                # "-44 dBm"
                signal = item.get("signal")
                if isinstance(signal, str):
                    signal = next(iter(signal.split()), None)
                clients[mac] = Client(
                    mac=mac,
                    hostname=item.get("hostname") if item.get("hostname") not in ("", "*") else None,
                    ip=item.get("ipaddr") or None,
                    connected=True,
                    wifi=True,
                    band=item.get("band"),
                    signal=_to_int(signal),
                    network=item.get("interface") or None,
                    ssid=iface.get("ssid") or None,
                )
    if isinstance(leases, list):
        for item in leases:
            if not isinstance(item, dict):
                continue
            mac = _norm_mac(item.get("macaddr"))
            if not mac:
                continue
            client = clients.setdefault(mac, Client(mac=mac))
            hostname = item.get("hostname")
            if hostname and hostname != "*":
                client.hostname = client.hostname or hostname
            client.ip = client.ip or item.get("ipaddr") or None
            client.network = client.network or item.get("interface") or None
    # Wi-Fi devices are known better from the association list above.
    for item in (scan or {}).get("results") or []:
        if not isinstance(item, dict) or item.get("type") != "wired":
            continue
        mac = _norm_mac(item.get("mac"))
        # "active" is "0" once the router no longer sees the device.
        if not mac or str(item.get("active", "1")) == "0":
            continue
        client = clients.setdefault(mac, Client(mac=mac))
        client.connected = client.wired = True
        hostname = item.get("hostname")
        if hostname and hostname not in ("*", "-"):
            client.hostname = client.hostname or hostname
        client.ip = client.ip or item.get("ip") or None
        port = item.get("port")
        client.port = port if port and port != "-" else None
        client.network = client.network or item.get("interface") or None
    return clients


def newest_scan(data: Any) -> dict[str, Any] | None:
    """Most recent entry of ``topology/scan/status`` (finished or running)."""
    if not isinstance(data, list):
        return None
    scans = [s for s in data if isinstance(s, dict)]
    return max(scans, key=lambda s: _to_int(s.get("start")) or 0, default=None)


def scan_targets(topology: Any) -> list[str]:
    """What ``topology/actions/start_scan`` wants: "<device>:<network>/<prefix>"
    for each LAN bridge of ``topology/status``, e.g. "br-lan:192.168.1.0/24"."""
    interfaces = topology.get("interfaces") if isinstance(topology, dict) else None
    targets: list[str] = []
    for iface in interfaces or []:
        if not isinstance(iface, dict) or iface.get("type") != "lan" or iface.get("disabled"):
            continue
        device, ip = iface.get("device"), iface.get("ip")
        if not device or not isinstance(ip, str) or not ip:
            continue
        ip = ip.split(",")[0].strip()
        try:
            network = ipaddress.ip_interface(ip if "/" in ip else f"{ip}/24").network
        except ValueError:
            continue
        targets.append(f"{device}:{network}")
    return targets


def parse_uptime(interfaces: Any) -> float | None:
    """System uptime ~= uptime of the loopback interface (up since boot)."""
    if not isinstance(interfaces, list):
        return None
    for iface in interfaces:
        if isinstance(iface, dict) and dig(iface, "id") == "loopback":
            return to_float(iface.get("uptime"))
    return None


# --------------------------------------------------------------------------- #
# Modems                                                                      #
# --------------------------------------------------------------------------- #

# key -> candidate field names inside one modem object
MODEM_FIELDS: dict[str, tuple[str, ...]] = {
    "operator": ("operator", "provider", "oper"),
    "connection_type": ("conntype", "net_mode", "network_type", "service_mode"),
    "band": ("band", "active_band", "netband"),
    "rssi": ("rssi", "signal"),
    "rsrp": ("rsrp",),
    "rsrq": ("rsrq",),
    "sinr": ("sinr",),
    "signal_quality": ("signal_quality",),
    "temperature": ("temperature", "temp"),
    "modem_state": ("state", "modem_state", "connection_state"),
    "network_state": ("netstate", "operator_state"),
    "sim_state": ("simstate", "sim_state"),
    "active_sim": ("active_sim", "simslot"),
    "cell_id": ("cellid", "cell_id", "ci"),
    "imei": ("imei",),
    "iccid": ("iccid",),
    "model": ("model", "name"),
    "firmware": ("version", "firmware", "fw_version", "revision"),
    "roaming": ("roaming", "roam"),
    "data_connected": ("data_conn_state", "data_connection"),
}


@dataclass(slots=True)
class Modem:
    """One cellular modem."""

    modem_id: str
    raw: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str) -> Any:
        """Look up a normalised field."""
        names = MODEM_FIELDS.get(key, (key,))
        value = dig(self.raw, *names)
        if key == "roaming" and value is None:
            # RutOS 7.2x: netstate "Registered, home" / "Registered, roaming"
            netstate = dig(self.raw, "netstate", "operator_state")
            if isinstance(netstate, str) and "registered" in netstate.lower():
                return "roaming" in netstate.lower()
            return None
        if value is None and key in {"rssi", "rsrp", "rsrq", "sinr", "band"}:
            # Older firmwares nest signal values: {"signal": {"rsrp": ...}}.
            # Never search deeper for other keys (cell_info lists contain
            # neighbour-cell values that would be misleading).
            nested = self.raw.get("signal")
            if isinstance(nested, dict):
                value = dig(nested, *names)
        if key == "temperature":
            temp = to_float(value)
            # Older firmwares report tenths of a degree.
            if temp is not None and abs(temp) > 150:
                temp = temp / 10
            return temp
        return value


def parse_modems(data: Any) -> dict[str, Modem]:
    """Parse ``GET /modems/status`` (list, or dict keyed by modem id)."""
    items: list[dict[str, Any]] = []
    if isinstance(data, list):
        items = [m for m in data if isinstance(m, dict)]
    elif isinstance(data, dict):
        if isinstance(data.get("modems"), list):
            items = [m for m in data["modems"] if isinstance(m, dict)]
        elif all(isinstance(v, dict) for v in data.values()):
            items = [{"id": k, **v} for k, v in data.items()]
        else:
            items = [data]
    modems: dict[str, Modem] = {}
    for idx, item in enumerate(items):
        modem_id = str(dig(item, "id", "modem_id", "usb_id") or f"modem{idx + 1}")
        modems[modem_id] = Modem(modem_id, item)
    return modems


# --------------------------------------------------------------------------- #
# GPS                                                                         #
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class GpsFix:
    """Current GNSS position."""

    latitude: float | None = None
    longitude: float | None = None
    altitude: float | None = None
    speed: float | None = None
    course: float | None = None
    satellites: int | None = None
    accuracy: float | None = None
    fix: bool | None = None
    timestamp: Any = None

    @property
    def valid(self) -> bool:
        """Position usable?"""
        if self.latitude is None or self.longitude is None:
            return False
        if self.latitude == 0 and self.longitude == 0:
            return False
        return self.fix is not False


def parse_gps(data: Any) -> GpsFix | None:
    """Parse ``GET /gps/position/status``."""
    if not isinstance(data, (dict, list)):
        return None
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    fix_raw = find_key(data, "fix_status", "fix", "status", "valid")
    fix = to_bool(fix_raw)
    if fix is None and fix_raw is not None:
        # e.g. "3D fix", "no fix"
        text = str(fix_raw).lower()
        fix = "no" not in text and ("fix" in text or text.isdigit() and int(text) > 0)
    return GpsFix(
        latitude=to_float(find_key(data, "latitude", "lat")),
        longitude=to_float(find_key(data, "longitude", "lon", "lng")),
        altitude=to_float(find_key(data, "altitude", "alt")),
        speed=to_float(find_key(data, "speed")),
        course=to_float(find_key(data, "angle", "course", "heading")),
        satellites=_to_int(find_key(data, "satellites", "sats", "satellite_count")),
        accuracy=to_float(find_key(data, "accuracy", "hdop")),
        fix=fix,
        timestamp=find_key(data, "timestamp", "fix_time", "time"),
    )


# --------------------------------------------------------------------------- #
# WAN                                                                         #
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class WanState:
    """Summary of the WAN side."""

    connected: bool | None = None
    interface: str | None = None
    ip: str | None = None
    ipv6: str | None = None
    ipv6_prefix: str | None = None
    wan_type: str | None = None
    interfaces: dict[str, bool | None] = field(default_factory=dict)


_IPV6_PROTOS = {"dhcpv6", "6in4", "6to4", "6rd"}


def _is_wan(iface: dict[str, Any]) -> bool:
    """RutOS 7.2x tags WAN interfaces with ``area_type: "wan"``.

    Helper aliases such as ``mob1s1a1_4`` / ``mob1s1a1_6`` carry no area_type
    and are skipped, as are pure IPv6 interfaces (``wan6``).
    """
    if str(iface.get("proto", "")).lower() in _IPV6_PROTOS:
        return False
    area = iface.get("area_type")
    if area is not None:
        return str(area).lower() == "wan"
    # Older firmwares: fall back to naming conventions.
    ident = str(dig(iface, "id", "name", "interface") or "").lower()
    return ident.startswith(("wan", "mob", "wwan")) and "_" not in ident


def _first_ip(iface: dict[str, Any]) -> str | None:
    for key in ("ipaddrs", "ipv4-address", "ipv4_address", "ipaddr"):
        value = iface.get(key)
        if isinstance(value, list) and value:
            first = value[0]
            if isinstance(first, dict):
                first = first.get("address") or first.get("ip")
            return str(first).split("/")[0] if first else None
        if isinstance(value, str) and value:
            return value.split("/")[0]
    return None


def _first_ipv6(iface: dict[str, Any]) -> str | None:
    """Global IPv6 address (``ip6addrs`` or ``ipv6-address``), without prefix length."""
    for key in ("ip6addrs", "ipv6-address", "ipv6_address"):
        value = iface.get(key)
        if not isinstance(value, list):
            continue
        for entry in value:
            addr = entry.get("address") if isinstance(entry, dict) else entry
            if isinstance(addr, str) and addr and not addr.lower().startswith("fe80"):
                return addr.split("/")[0]
    return None


def _ipv6_prefix(iface: dict[str, Any]) -> str | None:
    prefix = iface.get("ip6prefix")
    if isinstance(prefix, str) and prefix:
        return prefix
    for entry in iface.get("ipv6-prefix") or []:
        if isinstance(entry, dict) and entry.get("address"):
            return f"{entry['address']}/{entry.get('mask', '')}".rstrip("/")
    return None


def _wan_type(iface: dict[str, Any]) -> str | None:
    net = str(iface.get("network_type", "")).lower()
    ident = str(dig(iface, "id", "name") or "").lower()
    proto = str(iface.get("proto", "")).lower()
    if not (net or ident or proto):
        # Restricted RutOS users only get {up, ipaddrs, area_type}.
        return None
    if net == "mobile" or ident.startswith("mob") or proto in {"wwan", "qmi", "qmux", "ncm", "mbim"}:
        return "mobile"
    if net in {"wireless", "wifi"} or "wifi" in ident or "wlan" in ident:
        return "wifi"
    return "wired"


def parse_wan(data: Any) -> WanState | None:
    """Parse ``GET /interfaces/status`` (list of OpenWrt-style interface dumps)."""
    if isinstance(data, dict):
        items = data.get("interfaces") if isinstance(data.get("interfaces"), list) else [
            {"id": k, **v} for k, v in data.items() if isinstance(v, dict)
        ]
    elif isinstance(data, list):
        items = data
    else:
        return None
    wans = [i for i in items if isinstance(i, dict) and _is_wan(i)]
    if not wans:
        return None
    state = WanState()
    active: list[dict[str, Any]] = []
    for iface in wans:
        ident = dig(iface, "id", "name", "interface")
        up = to_bool(iface.get("up"))
        if up is None:
            up = to_bool(iface.get("is_up"))
        if ident is not None:
            state.interfaces[str(ident)] = up
        if up:
            active.append(iface)
    if active:
        # Lowest metric = interface currently carrying the default route.
        best = min(active, key=lambda i: to_float(i.get("metric")) or 0)
        ident = dig(best, "id", "name", "interface")
        state.interface = str(ident) if ident is not None else None
        state.ip = _first_ip(best)
        state.ipv6 = _first_ipv6(best)
        state.ipv6_prefix = _ipv6_prefix(best)
        state.wan_type = _wan_type(best)
        if state.ipv6 is None:
            # IPv6 may live on a helper interface (e.g. mob1s1a1_6) or wan6.
            base = state.interface
            for iface in items:
                if not isinstance(iface, dict) or not to_bool(iface.get("up")):
                    continue
                ident = str(dig(iface, "id", "name") or "")
                if ident in {f"{base}_6", "wan6"} and (addr := _first_ipv6(iface)):
                    state.ipv6 = addr
                    state.ipv6_prefix = state.ipv6_prefix or _ipv6_prefix(iface)
                    break
    state.connected = bool(active)
    return state


# --------------------------------------------------------------------------- #
# WAN control: which connections are on, and which one is used first          #
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class WanLink:
    """One internet connection from ``interfaces/config``."""

    id: str
    name: str
    label: str
    kind: str
    enabled: bool
    metric: int
    # Slot number of a mobile link; older versions named eSIMs after it.
    sim: str = ""


def _wan_label(iface: dict[str, Any], kind: str) -> str:
    name = str(iface.get("name") or iface.get("id"))
    if kind == "mobile" and iface.get("esim_profile"):
        return f"eSIM {iface['esim_profile']}"
    if kind == "mobile" and iface.get("sim"):
        return f"SIM {iface['sim']}"
    if kind == "wifi":
        return f"Wi-Fi {name}"
    return f"Ethernet {name}"


def parse_wan_links(config: Any) -> list[WanLink]:
    """Internet connections the user can switch, best priority first.

    Skips LAN, pure IPv6 helpers (``wan6``) and unmanaged ports (proto none).
    Lower metric = used first while failover is off.
    """
    links: list[WanLink] = []
    for iface in config if isinstance(config, list) else []:
        if not isinstance(iface, dict) or not iface.get("id"):
            continue
        proto = str(iface.get("proto", "")).lower()
        if str(iface.get("area_type", "")).lower() != "wan" or proto in _IPV6_PROTOS | {"none"}:
            continue
        kind = _wan_type(iface) or "wired"
        if proto == "dhcp" and str(iface.get("name", "")).lower().startswith(("wifi", "wlan")):
            kind = "wifi"
        links.append(
            WanLink(
                id=str(iface["id"]),
                name=str(iface.get("name") or iface["id"]),
                label=_wan_label(iface, kind),
                kind=kind,
                enabled=to_bool(iface.get("enabled")) is not False,
                metric=int(to_float(iface.get("metric")) or 0),
                sim=str(iface.get("sim") or "") if kind == "mobile" else "",
            )
        )
    seen: dict[str, int] = {}
    for link in links:
        seen[link.label] = seen.get(link.label, 0) + 1
    for link in links:
        if seen[link.label] > 1:
            link.label = f"{link.label} ({link.id})"
    links.sort(key=lambda link: (link.metric, not link.enabled))
    return links


_WAN_CONFIG_KEYS = (
    "id", "name", "proto", "area_type", "enabled", "metric", "sim", "modem", "esim_profile",
)


def slim_interfaces_config(config: Any) -> Any:
    """``interfaces/config`` without credentials and LAN details."""
    if not isinstance(config, list):
        return config
    return [
        {k: item[k] for k in _WAN_CONFIG_KEYS if k in item}
        for item in config
        if isinstance(item, dict)
    ]


def primary_link(links: list[WanLink]) -> WanLink | None:
    """Connection used first: lowest metric among the switched-on ones."""
    return next((link for link in links if link.enabled), None)


def _slots(metrics: list[int]) -> list[int]:
    """Sorted, strictly increasing metrics that keep the existing numbers where possible."""
    out: list[int] = []
    for m in sorted(metrics):
        out.append(max(m, out[-1] + 1) if out else max(m, 1))
    return out


def reorder_metrics(items: list[tuple[str, int]], first: str) -> dict[str, int]:
    """New metrics with ``first`` in front; the others keep their order.

    ``items`` are (id, metric). Returns only the ids whose metric changes.
    """
    order = sorted(items, key=lambda item: (item[0] != first, item[1]))
    slots = _slots([metric for _, metric in items])
    current = dict(items)
    return {
        ident: slot
        for (ident, _), slot in zip(order, slots, strict=True)
        if current[ident] != slot
    }


def failover_members(rules: Any, policies: Any, members: Any) -> list[dict[str, Any]]:
    """Members of the policy used by the first failover rule (default: mwan)."""
    rule_list = [r for r in rules if isinstance(r, dict)] if isinstance(rules, list) else []
    rule_list.sort(key=lambda r: to_float(r.get("priority")) or 0)
    policy_id = rule_list[0].get("use_policy") if rule_list else None
    policy = next(
        (
            p
            for p in (policies if isinstance(policies, list) else [])
            if isinstance(p, dict) and p.get("id") == policy_id
        ),
        None,
    )
    wanted = set(policy.get("use_member") or []) if policy else set()
    return [
        m
        for m in (members if isinstance(members, list) else [])
        if isinstance(m, dict) and m.get("id") in wanted
    ]


# --------------------------------------------------------------------------- #
# Mobile data usage                                                           #
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class DataUsage:
    """Received / sent bytes (mobile)."""

    rx: int = 0
    tx: int = 0

    @property
    def total(self) -> int:
        """rx + tx."""
        return self.rx + self.tx


def _usage_rows(data: Any) -> list[tuple[int, int, int]]:
    rows: list[tuple[int, int, int]] = []
    if not isinstance(data, list):
        return rows
    for row in data:
        if isinstance(row, (list, tuple)) and len(row) >= 3:
            try:
                rows.append((int(row[0]), int(row[1]), int(row[2])))
            except (TypeError, ValueError):
                continue
    return rows


def parse_usage_month(data: Any) -> tuple[DataUsage, DataUsage] | None:
    """Parse ``GET /data_usage/month/status``.

    Payload: ``[[day_start_ts, rx_bytes, tx_bytes], ...]`` for the current
    month, one row per day. Returns (today, month).
    """
    rows = _usage_rows(data)
    if not rows:
        return None
    rows.sort()
    _, rx_today, tx_today = rows[-1]
    return (
        DataUsage(rx_today, tx_today),
        DataUsage(sum(r[1] for r in rows), sum(r[2] for r in rows)),
    )


# --------------------------------------------------------------------------- #
# Firmware                                                                    #
# --------------------------------------------------------------------------- #


def parse_default_gateway(routes: str) -> str | None:
    """Default gateway (IPv4) from Linux' ``/proc/net/route``; with several,
    the one with the lowest metric."""
    best: tuple[int, str] | None = None
    for line in routes.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 7 or fields[1] != "00000000":
            continue
        try:
            gateway = int(fields[2], 16)
            metric = int(fields[6])
        except ValueError:
            continue
        if not gateway or (best and best[0] <= metric):
            continue
        # Hex in host byte order (little endian): 0101A8C0 = 192.168.1.1.
        best = (metric, ".".join(str(b) for b in gateway.to_bytes(4, "little")))
    return best[1] if best else None


def parse_available_firmware(data: Any, channel: str = "stable") -> str | None:
    """Parse ``GET /firmware/device/updates/status`` -> offered version or None.

    Example (RutOS 7.24)::

        {"device": {"version": "RUTC_R_00.07.26.3", "size": 35521550,
                    "date": "2026-11-20", "stable_version": "newest",
                    "stable_size": 0, "stable_date": "N/A"}}

    ``version`` is the *latest* channel. ``stable_version`` is the stable
    channel; ``"newest"`` means the installed firmware already is the newest
    stable one. Returns None when the selected channel has nothing to offer.
    """
    if data is None:
        return None
    if isinstance(data, str):
        return data if version_tuple(data) else None
    device_part = dig(data, "device") if isinstance(data, dict) else None
    if channel == "stable":
        scope = device_part if isinstance(device_part, dict) else data
        if isinstance(scope, dict) and "stable_version" in scope:
            stable = scope.get("stable_version")
            # "newest", "N/A", "" -> nothing newer on the stable channel
            return stable if isinstance(stable, str) and version_tuple(stable) else None
        # Older firmware without a stable/latest split: fall through.
    for scope in (device_part, data):
        if scope is None:
            continue
        version = (
            dig(scope, "version", "fw_version", "firmware", "new_version", "available")
            if isinstance(scope, dict)
            else None
        ) or find_key(scope, "version", "fw_version", "new_version")
        if isinstance(version, str) and version_tuple(version):
            return version
    return None


def parse_progress(data: Any) -> tuple[float | None, str | None]:
    """Parse ``GET /firmware/device/progress/status`` -> (percent, state).

    Example: ``{"process": "succeeded", "percents": "100"}``. Note that this
    keeps reporting the result of the *previous* download until a new one
    starts.
    """
    percent = to_float(find_key(data, "percents", "percent", "progress", "percentage"))
    if percent is None:
        done = to_float(find_key(data, "downloaded", "received"))
        total = to_float(find_key(data, "size", "total"))
        if done is not None and total:
            percent = done / total * 100
    state = find_key(data, "process", "state", "status", "stage")
    return percent, (str(state).lower() if state is not None else None)


MODEM_UPDATE_RUNNING = frozenset({"downloading", "waiting", "updating", "started"})


def parse_modem_progress(data: Any, modem: str) -> tuple[str | None, str | None]:
    """Parse ``GET /firmware/modem/progress/status`` for one modem -> (state, error).

    Example: ``{"status": "failed", "modems": [{"id": "2-1.1", "status":
    "failed", "error": "No update found!", "error_code": "170"}]}``. Like the
    router firmware, it keeps the result of the previous run until a new one
    starts. States while running: downloading, waiting, updating.
    """
    modems = data.get("modems") if isinstance(data, dict) else None
    entry = next(
        (m for m in modems or [] if isinstance(m, dict) and str(m.get("id")) == modem),
        None,
    )
    if entry is None:
        return None, None
    state = entry.get("status")
    error = entry.get("error") or None
    if entry.get("error_code") not in (None, "", "0"):
        error = f"{error or 'error'} ({entry['error_code']})"
    return (str(state).lower() if state is not None else None), error


# --------------------------------------------------------------------------- #
# Custom values (user-defined endpoint + path)                                #
# --------------------------------------------------------------------------- #

_ENDPOINT_RE = re.compile(r"^[a-z0-9_]+(/[a-z0-9_]+)*$")
# Never offered for custom values: actions change things, login hands out tokens.
_FORBIDDEN_SEGMENTS = {"actions", "login", "logout"}


def _children(node: Any) -> list[str]:
    if isinstance(node, dict):
        return sorted(str(k) for k in node)
    if isinstance(node, list):
        return [str(i) for i in range(len(node))]
    return []


def list_values(data: Any, max_items: int = 300) -> list[tuple[str, Any]]:
    """All single values in an API response as ``(path, value)``, for the
    value picker. Credentials (see ``redact``) are left out, and so are empty
    values."""
    found: list[tuple[str, Any]] = []

    def walk(node: Any, path: str) -> None:
        if len(found) >= max_items:
            return
        if isinstance(node, dict):
            for key, val in node.items():
                if isinstance(key, str) and is_credential(key):
                    continue
                walk(val, f"{path}.{key}" if path else str(key))
        elif isinstance(node, list):
            for idx, val in enumerate(node):
                walk(val, f"{path}.{idx}" if path else str(idx))
        elif not _is_missing(node):
            found.append((path, node))

    walk(data, "")
    return found


# --- speed test -------------------------------------------------------------

# ``speedtest/status`` states after which no test is running. The API docs do
# not list the values; FINISHED and NOT_RUNNING (after a router restart) are
# confirmed on a RUTC50, the rest are guesses that only end the wait early.
SPEEDTEST_DONE_STATES = frozenset(
    {
        "FINISHED",
        "NOT_RUNNING",
        "ERROR",
        "FAILED",
        "CANCELED",
        "CANCELLED",
        "STOPPED",
        "IDLE",
        "",
    }
)


def speedtest_state(status: Any) -> str:
    """State of the router's speed test in upper case ("" if unknown)."""
    if isinstance(status, dict):
        return str(status.get("state") or "").strip().upper()
    return ""


def speedtest_servers(options: Any, last: Any = None, limit: int = 3) -> list[str]:
    """Server addresses to try for a new test, best first.

    ``options`` is the router's server list (``speedtest/options``): servers
    marked ``preferred`` first, then by ``distance``. Each server contributes
    its ``url`` and, as a fallback, its ``host``. The server of the last test
    (``last``) is the final fallback.
    """
    servers = [s for s in options if isinstance(s, dict)] if isinstance(options, list) else []

    def rank(server: dict[str, Any]) -> tuple[int, float]:
        preferred = to_float(server.get("preferred")) or 0
        distance = to_float(server.get("distance"))
        return (0 if preferred > 0 else 1, distance if distance is not None else float("inf"))

    out: list[str] = []
    for server in sorted(servers, key=rank)[:limit]:
        for key in ("url", "host"):
            value = server.get(key)
            if isinstance(value, str) and value.strip() and value.strip() not in out:
                out.append(value.strip())
    if isinstance(last, str) and last.strip() and last.strip() not in out:
        out.append(last.strip())
    return out


@dataclass(slots=True)
class FotaConfig:
    """The router's own FOTA settings (System > Firmware > FOTA Settings)."""

    section: str = "general"
    enabled: bool | None = None
    # Offer "latest" firmware instead of "stable".
    latest: bool | None = None
    notify: bool | None = None


def _flag(value: Any) -> bool | None:
    if value is None:
        return None
    return str(value).strip().lower() in ("1", "true", "on", "yes")


def parse_fota(data: Any) -> FotaConfig | None:
    """fota/config: a list with one section ("general") or the section itself."""
    if isinstance(data, list):
        data = next((d for d in data if isinstance(d, dict)), None)
    if not isinstance(data, dict):
        return None
    return FotaConfig(
        section=str(data.get("id") or data.get(".name") or "general"),
        enabled=_flag(data.get("enabled")),
        latest=_flag(data.get("latest")),
        notify=_flag(data.get("notify")),
    )


def sim_label(sim: Mapping[str, Any]) -> str:
    """Name of a SIM slot as the router shows it: "SIM 1", "SIM 2", "eSIM 1".

    Works for ``sim_cards/status`` (``sim``) and the SIM settings (``position``).
    """
    if sim.get("esim_profile"):
        return f"eSIM {sim['esim_profile']}"
    return f"SIM {sim.get('sim') or sim.get('position') or '?'}"
