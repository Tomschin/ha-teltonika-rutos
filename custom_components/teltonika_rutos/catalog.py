"""Catalog of value groups: which RutOS read endpoints belong together.

Source: RutOS Web API reference (RUTC50, RutOS 7.24, API v1.16).
The integration probes every group once on setup; the router's answer
decides what is offered (data / no permission / package missing / no data).

Groups marked ``curated`` have hand-made entities (names, units, device
classes). All other groups get one generic sensor per value; only the values
matching ``enabled`` are enabled by default, the rest can be enabled by the
user. Adding a group here is enough to offer it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any

from .parse import MODEM_FIELDS
from .redact import is_credential, is_sensitive

# Group status after probing the router.
STATUS_OK = "ok"
STATUS_NO_PERMISSION = "no_permission"
STATUS_NOT_INSTALLED = "not_installed"
STATUS_NO_DATA = "no_data"
STATUS_NO_HARDWARE = "no_hardware"
STATUS_ERROR = "error"
# Statuses that can be selected (no_data: package there, device may come).
SELECTABLE = {STATUS_OK, STATUS_NO_DATA, STATUS_ERROR}


@dataclass(frozen=True, slots=True)
class FieldMeta:
    """Unit etc. for generic values whose name matches ``pattern``."""

    pattern: str
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = "measurement"
    scale: float = 1.0
    # Decimal places shown (the stored value keeps all of them).
    precision: int = 1


@dataclass(frozen=True, slots=True)
class Group:
    """One value group = one or more read endpoints."""

    key: str
    endpoints: tuple[str, ...]
    # Never read more often than this (seconds), whatever the read interval.
    min_interval: int = 0
    # Hardware flag from parse_hardware() that must not be False.
    hardware: str | None = None
    # Main entities are hand-made in the platforms.
    curated: bool = False
    # Curated groups: also add every other value as a (disabled) generic sensor.
    extras: bool = True
    # Curated groups: field names already covered by hand-made entities.
    covered: frozenset[str] = frozenset()
    # Group comes from an optional router package (Package Manager).
    package: bool = False
    # Data about other devices/people (presence): explicit consent when the
    # feature is added, never shown in the diagnostics download.
    personal: bool = False
    # Read once at start and then only when asked (e.g. after a speed test).
    on_demand: bool = False
    # Generic values enabled by default, as fnmatch patterns on "endpoint:path".
    enabled: tuple[str, ...] = ()
    meta: tuple[FieldMeta, ...] = field(default=())
    # Top menu of the router's web interface the feature is found under; the
    # options group the features the same way.
    menu: str = "network"
    # API paths the feature's entities write to (switches, selects, buttons);
    # the options show whether the router user may write them.
    writes: tuple[str, ...] = ()
    # Further yes/no values of this group ("endpoint:path" patterns) besides
    # the field names every group knows (BOOL_FIELDS).
    bools: tuple[str, ...] = ()
    # Status texts ("Running", "Disabled", ...) shown as running yes/no, named
    # after the list item (e.g. the service), as "endpoint:path" patterns.
    running: tuple[str, ...] = ()

    @property
    def generic(self) -> bool:
        """Does this group get generic sensors?"""
        return not self.curated or self.extras

    def is_covered(self, path: str) -> bool:
        """Value already shown by a hand-made entity?"""
        return path.rsplit(".", 1)[-1] in self.covered

    def is_enabled_field(self, endpoint: str, path: str) -> bool:
        """Should the generic sensor for this value be enabled by default?"""
        name = f"{endpoint}:{path}"
        return any(fnmatchcase(name, pattern) for pattern in self.enabled)

    def is_running_field(self, endpoint: str, path: str) -> bool:
        """Status text shown as running yes/no?"""
        return any(fnmatchcase(f"{endpoint}:{path}", p) for p in self.running)

    def is_bool(self, endpoint: str, path: str, value: object) -> bool:
        """Yes/no value? Then it becomes a binary sensor, not a text sensor."""
        if isinstance(value, bool) or self.is_running_field(endpoint, path):
            return True
        if str(value).strip().lower() not in BOOL_TEXTS:
            return False
        last = path.rsplit(".", 1)[-1].lower()
        return (
            last in BOOL_FIELDS
            or last.endswith(BOOL_SUFFIXES)
            or any(fnmatchcase(f"{endpoint}:{path}", p) for p in self.bools)
        )

    def field_meta(self, path: str) -> FieldMeta | None:
        """Unit etc. for a generic value."""
        last = path.rsplit(".", 1)[-1]
        return next((m for m in self.meta if fnmatchcase(last, m.pattern)), None)


# Yes/no values: field names (last part of the path) and the texts they hold.
BOOL_FIELDS = frozenset(
    {"enabled", "up", "running", "is_up", "online", "primary", "active", "connected"}
)
BOOL_SUFFIXES = ("_sup", "_enabled")
BOOL_TEXTS = frozenset({"0", "1", "true", "false"})

# Top menus of the router's web interface.
MENU_STATUS = "status"
MENU_NETWORK = "network"
MENU_SERVICES = "services"
MENU_SYSTEM = "system"
MENUS = (MENU_STATUS, MENU_NETWORK, MENU_SERVICES, MENU_SYSTEM)
# Groups set on the "Firmware updates" page instead of a menu.
MENU_FIRMWARE = "firmware"

GROUP_MOBILE = "mobile"
GROUP_GNSS = "gnss"
# Satellite systems the receiver uses (GLONASS, Galileo, BeiDou).
GROUP_GNSS_SYSTEMS = "gnss_systems"
GROUP_WAN = "wan"
GROUP_DATA_USAGE = "data_usage"
GROUP_IO = "io"
GROUP_PACKAGES = "packages"
GROUP_CLIENTS = "clients"
GROUP_CLIENTS_WIRED = "clients_wired"
GROUP_WAN_CONTROL = "wan_control"
GROUP_SPEEDTEST = "speedtest"
GROUP_MODEM_FIRMWARE = "modem_firmware"
GROUP_SIM_CARDS = "sim_cards"
GROUP_SIM_SWITCH = "sim_switch"

EP_PACKAGES = "package_manager/all_packages/status"
EP_WIFI_INTERFACES = "wireless/interfaces/status"
EP_DHCP_LEASES = "dhcp/leases/ipv4/status"
# Result of the router's network scan; the scan itself is started by scan.py.
EP_TOPOLOGY_SCAN = "topology/scan/status"
# Settings behind the WAN switches and the failover order (wan_control).
EP_INTERFACES_CONFIG = "interfaces/config"
EP_FAILOVER_RULES = "failover/rules/config"
EP_FAILOVER_POLICIES = "failover/policies/config"
EP_FAILOVER_MEMBERS = "failover/members/config"
# Last speed test; a new test is started by speedtest.py.
EP_SPEEDTEST_STATUS = "speedtest/status"
EP_MODEM_FW = "firmware/modem/status"
EP_MODEM_FW_UPDATES = "firmware/modem/updates/status"
EP_SIM_CARDS_STATUS = "sim_cards/status"
EP_SIM_CARDS_CONFIG = "sim_cards/config"
EP_SIM_SWITCH_CONFIG = "sim_switch/config"
# Outputs are switched with POST io/<pin>/actions/change_state (value 0/1).
EP_IO_CHANGE_STATE = "io/{pin}/actions/change_state"

# Raw modem fields behind the hand-made modem sensors (see parse.MODEM_FIELDS).
_MODEM_COVERED = {
    name for names in MODEM_FIELDS.values() for name in names
}

CATALOG: tuple[Group, ...] = (
    # --- hand-made entities (existing groups) ---
    Group(
        GROUP_MOBILE,
        ("modems/status",),
        hardware="mobile",
        curated=True,
        covered=frozenset(_MODEM_COVERED),
        writes=("modems/{modem_id}/actions/restart_connection",),
    ),
    Group(
        GROUP_GNSS,
        ("gps/position/status",),
        menu=MENU_SERVICES,
        hardware="gnss",
        curated=True,
        covered=frozenset(
            {"fix_status", "altitude", "speed", "angle", "satellites", "accuracy", "timestamp"}
        ),
        enabled=("*:latitude", "*:longitude", "*:utc_timestamp"),
        meta=(
            FieldMeta("latitude", unit="°", state_class=None, precision=6),
            FieldMeta("longitude", unit="°", state_class=None, precision=6),
            FieldMeta("utc_timestamp", device_class="timestamp", state_class=None),
        ),
    ),
    Group(
        GROUP_GNSS_SYSTEMS,
        ("gps/global",),
        menu=MENU_SERVICES,
        hardware="gnss",
        enabled=("*_sup",),
    ),
    Group(GROUP_WAN, ("interfaces/status",), curated=True),
    # Time series (one row per day) - no single values to show.
    Group(GROUP_DATA_USAGE, ("data_usage/month/status",), menu=MENU_STATUS, curated=True, extras=False),
    Group(
        GROUP_IO,
        ("io/status",),
        menu=MENU_SERVICES,
        hardware="io",
        curated=True,
        covered=frozenset({"value", "hr_state", "io_name", "direction", "custom_name"}),
        writes=(EP_IO_CHANGE_STATE,),
    ),
    Group(
        GROUP_PACKAGES,
        (EP_PACKAGES,),
        menu=MENU_FIRMWARE,
        curated=True,
        extras=False,
    ),
    # Devices in the network (presence): Wi-Fi clients, names from DHCP leases.
    Group(
        GROUP_CLIENTS,
        (EP_WIFI_INTERFACES, EP_DHCP_LEASES),
        menu=MENU_STATUS,
        hardware="wifi",
        curated=True,
        extras=False,
        personal=True,
    ),
    # Wired devices (presence): the router scans its LAN every few minutes.
    # Starting the scan needs a write right (Status > Network > Topology).
    Group(
        GROUP_CLIENTS_WIRED,
        (EP_TOPOLOGY_SCAN,),
        writes=("topology/actions/start_scan",),
        menu=MENU_STATUS,
        # One scan takes about half a minute on the router.
        min_interval=300,
        curated=True,
        extras=False,
        personal=True,
    ),
    # Switch internet connections on/off and pick the one used first.
    # Reads settings (rarely change); writing needs write access to Network.
    Group(
        GROUP_WAN_CONTROL,
        (EP_INTERFACES_CONFIG, EP_FAILOVER_RULES, EP_FAILOVER_POLICIES, EP_FAILOVER_MEMBERS),
        writes=(EP_INTERFACES_CONFIG, EP_FAILOVER_MEMBERS),
        curated=True,
        extras=False,
    ),
    # --- generic sensors ---
    Group(
        "internet_connection",
        ("internet_connection/status",),
        enabled=("*",),
    ),
    Group(
        "failover",
        ("failover/status",),
        enabled=("*.online", "*.status"),
    ),
    # Default SIM: a select (writes the SIM card settings).
    Group(
        GROUP_SIM_CARDS,
        (EP_SIM_CARDS_STATUS,),
        hardware="mobile",
        enabled=("*.primary",),
        writes=(EP_SIM_CARDS_CONFIG,),
    ),
    # Automatic SIM switching per SIM: switches (settings), rule counters.
    Group(
        GROUP_SIM_SWITCH,
        ("sim_switch/status", EP_SIM_SWITCH_CONFIG),
        hardware="mobile",
        writes=(EP_SIM_SWITCH_CONFIG,),
        enabled=("sim_switch/status:*.fail_count", "sim_switch/status:*.max_fail"),
    ),
    # Last result, read at start and after a test started from Home Assistant
    # (a test downloads hundreds of MB, so nothing runs on its own).
    Group(
        GROUP_SPEEDTEST,
        (EP_SPEEDTEST_STATUS,),
        menu=MENU_SYSTEM,
        on_demand=True,
        writes=("speedtest/actions/start",),
        enabled=("*:avgDownloadSpeed", "*:avgUploadSpeed", "*:isp", "*:state"),
        meta=(
            # The router reports bytes per second (API docs; 462 MB in < 45 s).
            FieldMeta("avg*Speed", "Mbit/s", "data_rate", scale=8e-6),
            FieldMeta("downloaded", "MB", "data_size", scale=1e-6),
            FieldMeta("uploaded", "MB", "data_size", scale=1e-6),
        ),
    ),
    Group(
        "data_limit",
        ("data_limit/status",),
        hardware="mobile",
        enabled=("*",),
    ),
    Group(
        "tailscale",
        ("tailscale/status",),
        menu=MENU_SERVICES,
        package=True,
        enabled=("*.status", "*.message"),
    ),
    Group(
        "wireless",
        ("wireless/devices/status",),
        hardware="wifi",
        enabled=("*.up", "*.channel"),
    ),
    Group(
        GROUP_MODEM_FIRMWARE,
        # Not firmware/modem/progress/status: it only holds the result of the
        # last FOTA download ("failed: No update found!" for months), which
        # says nothing about the update offered now.
        (EP_MODEM_FW, EP_MODEM_FW_UPDATES),
        menu=MENU_FIRMWARE,
        min_interval=6 * 3600,
        hardware="mobile",
        # Version and update notice: update entity (display only).
        curated=True,
        covered=frozenset({"version", "update_exists"}),
    ),
    Group(
        "services",
        ("services/status",),
        menu=MENU_STATUS,
        enabled=("*.status",),
        running=("services/status:*.status",),
    ),
    # --- added with the full API dump (RutOS 7.26, API v1.18) ---
    Group(
        "system_usage",
        ("system/device/usage/status", "integrity/status"),
        menu=MENU_SYSTEM,
        enabled=(
            "*:memory.ram_percentage",
            "*:memory.flash_percentage",
            "*:load.min1",
            "*:load.min5",
            "*:load.min15",
        ),
        meta=(
            FieldMeta("*_percentage", "%"),
            FieldMeta("ram_*", "MB", "data_size"),
            FieldMeta("flash_*", "MB", "data_size"),
            FieldMeta("min*"),
            FieldMeta("loadavg"),
            FieldMeta("uptime_seconds", "s", "duration", "total_increasing"),
        ),
    ),
    Group(
        "ports",
        ("ports_settings/status",),
        enabled=("*.state", "*.speed"),
        meta=(FieldMeta("speed", "Mbit/s", "data_rate"),),
    ),
    Group(
        "network_devices",
        ("network/devices/status",),
        enabled=("*.statistics.rx_bytes", "*.statistics.tx_bytes"),
        meta=(
            FieldMeta("*_bytes", "MB", "data_size", "total_increasing", scale=1e-6),
            FieldMeta("*_packets", None, None, "total_increasing"),
            FieldMeta("*_errors", None, None, "total_increasing"),
            FieldMeta("*_dropped", None, None, "total_increasing"),
        ),
    ),
    Group(
        "samba",
        ("samba/status",),
        menu=MENU_SERVICES,
        package=True,
        enabled=("*:running",),
    ),
)

GROUPS_BY_KEY = {g.key: g for g in CATALOG}
# Generic values with a better name than the one made from endpoint and path.
VALUE_NAMES = {
    # On the device "Internet": without repeating "Internet connection".
    "internet_connection/status:ipv4_status": "IPv4 status",
    "internet_connection/status:ipv6_status": "IPv6 status",
    "internet_connection/status:dns_status": "DNS status",
    "gps/position/status:latitude": "Latitude",
    "gps/position/status:longitude": "Longitude",
    "gps/position/status:utc_timestamp": "Last fix",
    "gps/global:glonass_sup": "GLONASS",
    "gps/global:galileo_sup": "Galileo",
    "gps/global:beidou_sup": "BeiDou",
    "gps/global:dpo_enabled": "Dynamic power optimization",
}
# Status codes a router value holds, by "endpoint:path" pattern. Tailscale
# passes on its own backend state (ipn.State); Teltonika does not document it.
VALUE_TEXTS: dict[str, dict[str, str]] = {
    "tailscale/status:*status": {
        "0": "No state",
        "1": "In use by another user",
        "2": "Needs login",
        "3": "Needs machine authorization",
        "4": "Stopped",
        "5": "Starting",
        "6": "Running",
    },
}


def value_text(endpoint: str, path: str, value: object) -> str | None:
    """Meaning of a status code, if known."""
    for pattern, texts in VALUE_TEXTS.items():
        if fnmatchcase(f"{endpoint}:{path}", pattern):
            return texts.get(str(value))
    return None
# Groups switched on the "Firmware updates" page.
FIRMWARE_GROUPS = (GROUP_MODEM_FIRMWARE, GROUP_PACKAGES)
GROUP_KEYS = [g.key for g in CATALOG]

# Sub-devices of the router: entities are grouped by topic so each device page
# stays short. Features not listed stay on the router device itself (System).
DEVICE_MOBILE = "mobile"
DEVICE_INTERNET = "internet"
DEVICE_NETWORK = "network"
DEVICE_REMOTE = "remote"
DEVICE_GPS = "gps"
DEVICE_IO = "io"
DEVICE_FIRMWARE = "firmware"
DEVICE_SERVICES = "services"
# Devices in the network (presence), by how they are connected.
DEVICE_WIFI = "wifi_devices"
DEVICE_WIRED = "wired_devices"
DEVICES = (
    DEVICE_FIRMWARE, DEVICE_MOBILE, DEVICE_INTERNET, DEVICE_NETWORK,
    DEVICE_REMOTE, DEVICE_GPS, DEVICE_IO, DEVICE_SERVICES, DEVICE_WIFI, DEVICE_WIRED,
)
GROUP_DEVICE = {
    GROUP_MOBILE: DEVICE_MOBILE,
    GROUP_SIM_CARDS: DEVICE_MOBILE,
    GROUP_SIM_SWITCH: DEVICE_MOBILE,
    "data_limit": DEVICE_MOBILE,
    GROUP_DATA_USAGE: DEVICE_MOBILE,
    GROUP_WAN: DEVICE_INTERNET,
    GROUP_WAN_CONTROL: DEVICE_INTERNET,
    "failover": DEVICE_INTERNET,
    "internet_connection": DEVICE_INTERNET,
    GROUP_SPEEDTEST: DEVICE_INTERNET,
    GROUP_CLIENTS: DEVICE_WIFI,
    GROUP_CLIENTS_WIRED: DEVICE_WIRED,
    "wireless": DEVICE_NETWORK,
    "ports": DEVICE_NETWORK,
    "network_devices": DEVICE_NETWORK,
    "samba": DEVICE_NETWORK,
    "tailscale": DEVICE_REMOTE,
    GROUP_GNSS: DEVICE_GPS,
    GROUP_GNSS_SYSTEMS: DEVICE_GPS,
    GROUP_IO: DEVICE_IO,
    GROUP_PACKAGES: DEVICE_FIRMWARE,
    GROUP_MODEM_FIRMWARE: DEVICE_FIRMWARE,
    "services": DEVICE_SERVICES,
}


# Features: each sub-device is a feature the user picks. Features are shown in
# three sections, each a config subentry: System (the router itself, which is
# always there, plus firmware and service status), Connectivity and Home network.
# Value groups without a feature belong to the router itself and are always on.
# "Add feature" runs as a flow of this type; it adds features to the groups.
SUBENTRY_FEATURE = "feature"
CONF_AREA = "area"
# The features of a section.
CONF_AREAS = "areas"
# Each section is a subentry of its own type (the type gives the line under
# its name on the integration page).
SECTION_SYSTEM = "system"
SECTION_CONNECTIVITY = "connectivity"
SECTION_HOME = "home_network"
# Deleting the System subentry removes the router from Home Assistant.
SUBENTRY_SYSTEM = SECTION_SYSTEM
SUBENTRY_TYPES = (SECTION_SYSTEM, SECTION_CONNECTIVITY, SECTION_HOME, SUBENTRY_FEATURE)
SECTIONS = {
    SECTION_SYSTEM: (DEVICE_FIRMWARE, DEVICE_SERVICES),
    SECTION_CONNECTIVITY: (DEVICE_MOBILE, DEVICE_INTERNET, DEVICE_REMOTE, DEVICE_GPS),
    SECTION_HOME: (DEVICE_NETWORK, DEVICE_WIFI, DEVICE_WIRED, DEVICE_IO),
}
# Features that track other people's devices: only with consent.
PERSONAL_AREAS = (DEVICE_WIFI, DEVICE_WIRED)


def area_section(area: str) -> str:
    """Section of a feature."""
    return next(s for s, areas in SECTIONS.items() if area in areas)


def area_groups(area: str) -> tuple[str, ...]:
    """Value groups of a feature."""
    return tuple(g for g in GROUP_KEYS if GROUP_DEVICE.get(g) == area)


def groups_for(areas: set[str]) -> set[str]:
    """Value groups to read: the router's own and those of the added features."""
    return {g for g in GROUP_KEYS if g not in GROUP_DEVICE or GROUP_DEVICE[g] in areas}


def subentry_areas(data: Mapping[str, Any]) -> list[str]:
    """Features of one subentry, in page order (a section may have none)."""
    areas = data[CONF_AREAS] if CONF_AREAS in data else [data[CONF_AREA]]
    return [a for a in DEVICES if a in areas]


def section_data(section: str, areas: Iterable[str]) -> dict[str, Any]:
    """Data of a section's subentry."""
    return {CONF_AREA: section, CONF_AREAS: subentry_areas({CONF_AREAS: list(areas)})}


def section_subentries(entry: Any) -> list[Any]:
    """The subentries holding features."""
    return [s for s in entry.subentries.values() if s.subentry_type in SUBENTRY_TYPES]


def system_subentry(entry: Any) -> Any | None:
    """The System subentry (holds the router device)."""
    return next(
        (s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_SYSTEM), None
    )


def section_subentry(entry: Any, section: str) -> Any | None:
    """The subentry of a section, if added."""
    return next(
        (
            s
            for s in section_subentries(entry)
            if s.data.get(CONF_AREA) == section
            or set(subentry_areas(s.data)) & set(SECTIONS[section])
        ),
        None,
    )


def selected_areas(entry: Any) -> set[str]:
    """Features added to a config entry."""
    return {area for s in section_subentries(entry) for area in subentry_areas(s.data)}


def available_areas(status: Mapping[str, str]) -> list[str]:
    """Features this router can deliver (firmware updates always)."""
    return [
        area
        for area in DEVICES
        if area == DEVICE_FIRMWARE
        or any(status.get(g) in SELECTABLE for g in area_groups(area))
    ]


def entity_group(key: str) -> str | None:
    """Feature of an entity, from the key part of its unique id."""
    if key.startswith("g_"):
        # Generic sensor: g_<group>_<endpoint>:<path>
        rest = key[2:]
        # Longest key first: "clients_wired" must not match "clients".
        groups = sorted(GROUP_KEYS, key=len, reverse=True)
        return next((g for g in groups if rest.startswith(f"{g}_")), None)
    if key.startswith("pkg_"):
        return GROUP_PACKAGES
    if key.startswith("client_") or key == "wifi_clients":
        return GROUP_CLIENTS
    if key.startswith("modem_firmware_"):
        return GROUP_MODEM_FIRMWARE
    if key.startswith("modem_"):
        return GROUP_MOBILE
    if key.startswith("default_sim_"):
        return GROUP_SIM_CARDS
    if key.startswith("sim_switching_"):
        return GROUP_SIM_SWITCH
    if key == "gps" or key.startswith("gps_"):
        return GROUP_GNSS
    if key.startswith("wanctl_"):
        return GROUP_WAN_CONTROL
    if key == "speedtest_start":
        return GROUP_SPEEDTEST
    if key.startswith("wan_"):
        return GROUP_WAN
    if key.startswith("data_"):
        return GROUP_DATA_USAGE
    if key.startswith("io_"):
        return GROUP_IO
    return None


def entity_device(key: str) -> str | None:
    """Sub-device of an entity (None: the router device itself)."""
    if key == "firmware" or key.startswith("fota_"):
        return DEVICE_FIRMWARE
    group = entity_group(key)
    return GROUP_DEVICE.get(group) if group else None
# One read interval for everything, set in the options (seconds).
CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_SCAN_SECONDS = 60
MIN_SCAN_SECONDS = 30
SCAN_OPTIONS = (30, 60, 120, 300, 600, 900)
# The router firmware check runs less often.
FIRMWARE_CHECK_SECONDS = 6 * 3600


def scan_seconds(options: Mapping[str, Any]) -> int:
    """Seconds between two reads of the router."""
    try:
        seconds = int(options.get(CONF_SCAN_INTERVAL) or DEFAULT_SCAN_SECONDS)
    except (TypeError, ValueError):
        seconds = DEFAULT_SCAN_SECONDS
    return max(seconds, MIN_SCAN_SECONDS)


def group_seconds(options: Mapping[str, Any], group: Group) -> int:
    """Seconds between two reads of a group."""
    return max(scan_seconds(options), group.min_interval)


# Router-side writes of the firmware page's entities.
FIRMWARE_WRITES = ("firmware/actions/fota_download", "firmware/actions/upgrade", "fota/config")
FIRMWARE_READS = ("fota/config", "firmware/device/updates/status")


# List items are keyed by the first of these fields, so entity ids stay
# stable when the router reorders a list.
_ITEM_KEYS = (
    "id", "service", "name", "interface", "sim", "section_name", "modem_id", "port", "section"
)
# Fields never turned into entities (keys, bookkeeping).
# config_file: whole config texts; active_sessions: who is connected (personal).
_SKIP_FIELDS = {".type", ".name", "section_name", "path", "url", "config_file", "active_sessions"}


def flatten(data: object) -> dict[str, object]:
    """Single values of an API response, by stable path.

    Lists of objects are keyed by an id-like field (``services.DMVPN.status``
    instead of ``0.status``). Credentials are left out (see ``redact``);
    personal data stays local and may become sensors.
    """
    out: dict[str, object] = {}

    def item_key(item: object, index: int) -> str:
        if isinstance(item, dict):
            for key in _ITEM_KEYS:
                value = item.get(key)
                if isinstance(value, (str, int)) and str(value) and not is_sensitive(key):
                    return str(value).replace(".", "_")
        return str(index)

    def walk(node: object, path: str, skip: str | None = None) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if not isinstance(key, str) or key == skip or key in _SKIP_FIELDS:
                    continue
                if is_credential(key):
                    continue
                walk(value, f"{path}.{key}" if path else key)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                key = item_key(value, index)
                id_field = next(
                    (k for k in _ITEM_KEYS if isinstance(value, dict) and k in value),
                    None,
                )
                walk(value, f"{path}.{key}" if path else key, skip=id_field)
        elif node is not None and node != "":
            out[path] = node

    walk(data, "")
    return out
