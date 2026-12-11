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

from collections.abc import Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any

from .const import CONF_GROUPS, CONF_GROUPS_OFFERED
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
    # Default seconds between two reads; None = the router's speed. Picks the
    # nearest read speed (see default_tier); users can choose another speed.
    interval: int | None = None
    # Switched on for new installations.
    default: bool = True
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
    # Data about other devices/people (presence): explicit consent in the
    # options, never shown in the diagnostics download.
    personal: bool = False
    # Read once at start and then only when asked (e.g. after a speed test);
    # the options offer just On/Off instead of a read speed.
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
    # Offer "Sensors for all values" (only where the router has more values
    # than the default sensors show).
    all_values: bool = True
    # Further yes/no values of this group ("endpoint:path" patterns) besides
    # the field names every group knows (BOOL_FIELDS).
    bools: tuple[str, ...] = ()

    @property
    def generic(self) -> bool:
        """Does this group get generic sensors?"""
        return not self.curated or self.extras

    @property
    def offers_all_values(self) -> bool:
        """Is "Sensors for all values" offered for this group?"""
        return self.generic and self.all_values

    def is_covered(self, path: str) -> bool:
        """Value already shown by a hand-made entity?"""
        return path.rsplit(".", 1)[-1] in self.covered

    def is_enabled_field(self, endpoint: str, path: str) -> bool:
        """Should the generic sensor for this value be enabled by default?"""
        name = f"{endpoint}:{path}"
        return any(fnmatchcase(name, pattern) for pattern in self.enabled)

    def is_bool(self, endpoint: str, path: str, value: object) -> bool:
        """Yes/no value? Then it becomes a binary sensor, not a text sensor."""
        if isinstance(value, bool):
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
        all_values=False,
    ),
    Group(
        GROUP_GNSS_SYSTEMS,
        ("gps/global",),
        menu=MENU_SERVICES,
        hardware="gnss",
        interval=3600,
        enabled=("*_sup",),
        all_values=False,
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
        interval=6 * 3600,
        curated=True,
        extras=False,
    ),
    # Devices in the network (presence): Wi-Fi clients, names from DHCP leases.
    Group(
        GROUP_CLIENTS,
        (EP_WIFI_INTERFACES, EP_DHCP_LEASES),
        menu=MENU_STATUS,
        hardware="wifi",
        default=False,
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
        interval=300,
        default=False,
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
        interval=300,
        default=False,
        curated=True,
        extras=False,
    ),
    # --- generic sensors ---
    Group(
        "internet_connection",
        ("internet_connection/status",),
        enabled=("*",),
        all_values=False,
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
        interval=300,
        hardware="mobile",
        enabled=("*.primary",),
        writes=(EP_SIM_CARDS_CONFIG,),
    ),
    # Automatic SIM switching per SIM: switches (settings), rule counters.
    Group(
        GROUP_SIM_SWITCH,
        ("sim_switch/status", EP_SIM_SWITCH_CONFIG),
        interval=300,
        hardware="mobile",
        writes=(EP_SIM_SWITCH_CONFIG,),
    ),
    Group(
        "impulse_counter",
        ("impulse_counter/global", "impulse_counter/status"),
        menu=MENU_SERVICES,
        hardware="io",
        enabled=("impulse_counter/status:*", "impulse_counter/global:enabled"),
    ),
    Group(
        "io_scheduler",
        ("io/scheduler/global",),
        menu=MENU_SERVICES,
        interval=300,
        hardware="io",
        default=False,
        enabled=("*:enabled",),
    ),
    # Last result, read at start and after a test started from Home Assistant
    # (a test downloads hundreds of MB, so nothing runs on its own).
    Group(
        GROUP_SPEEDTEST,
        (EP_SPEEDTEST_STATUS,),
        menu=MENU_SYSTEM,
        on_demand=True,
        writes=("speedtest/actions/start",),
        default=False,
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
        interval=300,
        hardware="mobile",
        default=False,
    ),
    Group(
        "tailscale",
        ("tailscale/status",),
        menu=MENU_SERVICES,
        interval=300,
        package=True,
        enabled=("*.status", "*.message"),
    ),
    Group("starlink", ("starlink/status",), menu=MENU_STATUS, package=True, enabled=("*",)),
    Group(
        "vpn",
        ("openvpn/status", "ipsec/status"),
        menu=MENU_SERVICES,
        interval=300,
        enabled=("*.status", "*.state"),
    ),
    Group(
        "wireless",
        ("wireless/devices/status",),
        interval=300,
        hardware="wifi",
        default=False,
        enabled=("*.up", "*.channel"),
    ),
    Group(
        GROUP_MODEM_FIRMWARE,
        # Not firmware/modem/progress/status: it only holds the result of the
        # last FOTA download ("failed: No update found!" for months), which
        # says nothing about the update offered now.
        (EP_MODEM_FW, EP_MODEM_FW_UPDATES),
        menu=MENU_FIRMWARE,
        interval=6 * 3600,
        hardware="mobile",
        default=False,
        # Version and update notice: update entity (display only).
        curated=True,
        covered=frozenset({"version", "update_exists"}),
        all_values=False,
    ),
    Group(
        "services",
        ("services/status",),
        menu=MENU_STATUS,
        interval=3600,
        default=False,
        enabled=("*.status",),
    ),
    Group(
        "profiles",
        ("profiles/status",),
        menu=MENU_SYSTEM,
        interval=3600,
        default=False,
        enabled=("*",),
        all_values=False,
    ),
    # --- added with the full API dump (RutOS 7.26, API v1.18) ---
    Group(
        "system_usage",
        ("system/device/usage/status", "integrity/status"),
        menu=MENU_SYSTEM,
        interval=60,
        default=False,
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
        interval=60,
        default=False,
        enabled=("*.state", "*.speed"),
        meta=(FieldMeta("speed", "Mbit/s", "data_rate"),),
    ),
    Group(
        "network_devices",
        ("network/devices/status",),
        interval=60,
        default=False,
        enabled=("*.statistics.rx_bytes", "*.statistics.tx_bytes"),
        meta=(
            FieldMeta("*_bytes", "MB", "data_size", "total_increasing", scale=1e-6),
            FieldMeta("*_packets", None, None, "total_increasing"),
            FieldMeta("*_errors", None, None, "total_increasing"),
            FieldMeta("*_dropped", None, None, "total_increasing"),
        ),
    ),
    Group(
        "dot1x",
        ("dot1x/ports/status",),
        interval=300,
        default=False,
    ),
    Group(
        "sms_storage",
        ("messages/storage/status",),
        menu=MENU_SERVICES,
        interval=900,
        hardware="mobile",
        default=False,
        enabled=("*.used", "*.total"),
    ),
    Group(
        "ddns",
        ("ddns/status",),
        menu=MENU_SERVICES,
        interval=300,
        default=False,
        enabled=("*.is_up", "*.datelast"),
    ),
    Group(
        "samba",
        ("samba/status",),
        menu=MENU_SERVICES,
        interval=300,
        package=True,
        default=False,
        enabled=("*:running",),
        all_values=False,
    ),
    Group(
        "hotspot",
        ("hotspot/status",),
        menu=MENU_SERVICES,
        interval=300,
        package=True,
        default=False,
        enabled=("*",),
        all_values=False,
    ),
    Group(
        "rms",
        ("rms/status",),
        menu=MENU_SERVICES,
        interval=300,
        default=False,
        enabled=("*",),
        all_values=False,
    ),
)

GROUPS_BY_KEY = {g.key: g for g in CATALOG}
# Order of the features in each menu: as in the router's menu (fixed, so a
# feature does not move when it is switched on or off).
FEATURE_ORDER = (
    # Status
    "clients", "clients_wired", "services", "data_usage", "starlink",
    # Network
    "mobile", "sim_cards", "sim_switch", "data_limit", "wan", "wan_control",
    "wireless", "failover", "network_devices", "ports", "dot1x", "internet_connection",
    # Services
    "rms", "vpn", "tailscale", "sms_storage", "io", "io_scheduler", "impulse_counter",
    "samba", "gnss", "gnss_systems", "hotspot", "ddns",
    # System
    "system_usage", "profiles", "speedtest",
)
# Generic values with a better name than the one made from endpoint and path.
VALUE_NAMES = {
    "gps/position/status:latitude": "Latitude",
    "gps/position/status:longitude": "Longitude",
    "gps/position/status:utc_timestamp": "Last fix",
    "gps/global:glonass_sup": "GLONASS",
    "gps/global:galileo_sup": "Galileo",
    "gps/global:beidou_sup": "BeiDou",
    "gps/global:dpo_enabled": "Dynamic power optimization",
    "rms/status:status": "RMS connection type",
}
# Status codes a router value holds, by "endpoint:path" pattern. Tailscale
# passes on its own backend state (ipn.State); Teltonika does not document it.
VALUE_TEXTS: dict[str, dict[str, str]] = {
    # Same codes as the setting "Connection type" (rms/config enable).
    "rms/status:status": {"0": "Disabled", "1": "Enabled", "2": "Standby"},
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
    "sms_storage": DEVICE_MOBILE,
    GROUP_WAN: DEVICE_INTERNET,
    GROUP_WAN_CONTROL: DEVICE_INTERNET,
    "failover": DEVICE_INTERNET,
    "internet_connection": DEVICE_INTERNET,
    GROUP_SPEEDTEST: DEVICE_INTERNET,
    "starlink": DEVICE_INTERNET,
    "ddns": DEVICE_INTERNET,
    GROUP_CLIENTS: DEVICE_NETWORK,
    GROUP_CLIENTS_WIRED: DEVICE_NETWORK,
    "wireless": DEVICE_NETWORK,
    "ports": DEVICE_NETWORK,
    "network_devices": DEVICE_NETWORK,
    "dot1x": DEVICE_NETWORK,
    "hotspot": DEVICE_NETWORK,
    "samba": DEVICE_NETWORK,
    "vpn": DEVICE_REMOTE,
    "tailscale": DEVICE_REMOTE,
    "rms": DEVICE_REMOTE,
    GROUP_GNSS: DEVICE_GPS,
    GROUP_GNSS_SYSTEMS: DEVICE_GPS,
    GROUP_IO: DEVICE_IO,
    "io_scheduler": DEVICE_IO,
    "impulse_counter": DEVICE_IO,
    GROUP_PACKAGES: DEVICE_FIRMWARE,
    GROUP_MODEM_FIRMWARE: DEVICE_FIRMWARE,
    "services": DEVICE_SERVICES,
}


# Options: features grouped like the devices in Home Assistant. Client
# trackers sit on the Wi-Fi / Wired devices; groups without a topic device
# belong to the router itself.
SECTION_ROUTER = "router"
OPTION_SECTIONS = (SECTION_ROUTER, *(d for d in DEVICES if d != DEVICE_FIRMWARE))
_OPTION_DEVICE = {**GROUP_DEVICE, GROUP_CLIENTS: DEVICE_WIFI, GROUP_CLIENTS_WIRED: DEVICE_WIRED}


def setting_group(key: str) -> str | None:
    """Feature of a device-page setting (set_<group>_on/_all/_speed)."""
    if not key.startswith("set_"):
        return None
    rest = key[4:]
    return next(
        (g for g in sorted(GROUP_KEYS, key=len, reverse=True) if rest.startswith(f"{g}_")),
        None,
    )


def option_section(group: str) -> str:
    """Options page (device) a feature is set on."""
    return _OPTION_DEVICE.get(group, SECTION_ROUTER)


# Where a feature is found in the router's web interface (RutOS 7.x, English
# menu). From Teltonika's API description (x-web menu), corrected where the
# web interface differs.
ROUTER_PATHS = {
    GROUP_MOBILE: "Network → Mobile",
    GROUP_SIM_CARDS: "Network → Mobile → SIM",
    GROUP_SIM_SWITCH: "Network → Mobile → SIM",
    "data_limit": "Network → Mobile → Data Limit",
    GROUP_DATA_USAGE: "Status → Network → Network Usage",
    "sms_storage": "Services → Mobile Utilities → Messages",
    GROUP_WAN: "Network → WAN",
    GROUP_WAN_CONTROL: "Network → WAN, Network → Failover",
    "failover": "Network → Failover",
    "internet_connection": "Network → Internet Status",
    GROUP_SPEEDTEST: "System → Maintenance → Speed Test",
    "starlink": "Status → Starlink",
    "ddns": "Services → Dynamic DNS",
    GROUP_CLIENTS: "Network → Wireless, Status → Network → LAN",
    GROUP_CLIENTS_WIRED: "Status → Network → Topology",
    "wireless": "Network → Wireless",
    "ports": "Network → Ports",
    "network_devices": "Network → Devices",
    "dot1x": "Network → Ports → 802.1X",
    "hotspot": "Services → Hotspot",
    "samba": "Services → SD & USB Tools → Network Shares",
    "vpn": "Services → VPN",
    "tailscale": "Services → VPN → Tailscale",
    "rms": "Services → SD-WAN → RMS",
    GROUP_GNSS: "Services → GNSS",
    GROUP_GNSS_SYSTEMS: "Services → GNSS",
    GROUP_IO: "Services → Input/Output",
    "io_scheduler": "Services → Input/Output → Scheduler",
    "impulse_counter": "Services → Input/Output → Impulse Counter",
    "services": "Status → Services",
    "system_usage": "Status → System",
    "profiles": "System → Administration → Profiles",
}


def entity_group(key: str) -> str | None:
    """Feature of an entity, from the key part of its unique id."""
    if key.startswith("set_"):
        # Settings on the device pages stay while their feature is off.
        return None
    if key.startswith("g_"):
        # Generic sensor: g_<group>_<endpoint>:<path>
        rest = key[2:]
        # Longest key first: "io_scheduler" must not match "io".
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
    # last_boot falls back to the loopback uptime from interfaces/status.
    if key.startswith("wan_") or key == "last_boot":
        return GROUP_WAN
    if key.startswith("data_"):
        return GROUP_DATA_USAGE
    if key.startswith("io_"):
        return GROUP_IO
    return None


def entity_device(key: str) -> str | None:
    """Sub-device of an entity (None: the router device itself)."""
    if key == "last_boot":
        return None  # router uptime, not a WAN value
    if key == "firmware" or key.startswith("fota_"):
        return DEVICE_FIRMWARE
    group = entity_group(key)
    return GROUP_DEVICE.get(group) if group else None
DEFAULT_GROUPS = [g.key for g in CATALOG if g.default]
# Groups that existed before the catalog (0.1.0); used to tell which groups a
# user saw when saving the options with an older version.
LEGACY_GROUPS = [GROUP_MOBILE, GROUP_GNSS, GROUP_WAN, GROUP_DATA_USAGE, GROUP_IO]

# Read speeds: every feature is read at one of six speeds; the options set
# how long each speed is. Speed 2 also reads the router itself.
TIERS = (1, 2, 3, 4, 5, 6)
TIER_ROUTER = 2
DEFAULT_TIER_SECONDS = {1: 30, 2: 60, 3: 300, 4: 900, 5: 3600, 6: 21600}
# Durations offered per speed (seconds); a stored value outside is kept.
TIER_OPTIONS = {
    1: (10, 15, 20, 30, 60),
    2: (30, 60, 120, 300),
    3: (120, 300, 600, 900),
    4: (600, 900, 1200, 1800, 3600),
    5: (1800, 3600, 7200, 14400),
    6: (14400, 21600, 43200, 86400, 172800, 259200, 604800, 1209600, 1814400, 2592000),
}
# Option keys: tier_<n> = seconds of speed n; speed_<group> = speed of a group.
CONF_TIER_PREFIX = "tier_"
CONF_SPEED_PREFIX = "speed_"
# Older options: one general interval (now speed 2).
_LEGACY_SCAN_INTERVAL = "scan_interval"


def default_tier(group: Group) -> int:
    """Speed a group is read at unless the user picks another one."""
    if group.interval is None:
        return TIER_ROUTER
    return min(
        TIERS, key=lambda n: (abs(DEFAULT_TIER_SECONDS[n] - group.interval), n)
    )


def tier_seconds(options: Mapping[str, Any], tier: int) -> int:
    """Seconds between reads at a speed."""
    value = options.get(f"{CONF_TIER_PREFIX}{tier}")
    if value is None and tier == TIER_ROUTER:
        value = options.get(_LEGACY_SCAN_INTERVAL)
    return int(value or DEFAULT_TIER_SECONDS[tier])


def group_tier(options: Mapping[str, Any], group: Group) -> int:
    """Speed chosen for a group (its default if none)."""
    try:
        tier = int(options.get(f"{CONF_SPEED_PREFIX}{group.key}") or 0)
    except (TypeError, ValueError):
        tier = 0
    return tier if tier in TIERS else default_tier(group)


# How often the integration asks the router whether new firmware is offered
# (router, modem, packages); speed_firmware = a speed, or 0 for never.
FIRMWARE_KEY = "firmware"
DEFAULT_FIRMWARE_TIER = 3
# Look for new router firmware (FOTA); off: only the FOTA settings are read.
CONF_FIRMWARE_ROUTER = "firmware_router"
# Router-side writes of the firmware page's entities.
FIRMWARE_WRITES = ("firmware/actions/fota_download", "firmware/actions/upgrade", "fota/config")
FIRMWARE_READS = ("fota/config", "firmware/device/updates/status")


def firmware_tier(options: Mapping[str, Any]) -> int | None:
    """Speed of the firmware check, None if switched off."""
    try:
        tier = int(options.get(f"{CONF_SPEED_PREFIX}{FIRMWARE_KEY}", DEFAULT_FIRMWARE_TIER))
    except (TypeError, ValueError):
        tier = DEFAULT_FIRMWARE_TIER
    if tier == 0:
        return None
    return tier if tier in TIERS else DEFAULT_FIRMWARE_TIER

# --- changing the options (device-page switches and selects) ---------------


def enabled_groups(options: Mapping[str, Any]) -> set[str]:
    """Features switched on (catalog defaults if the options were never saved)."""
    selected = options.get(CONF_GROUPS)
    if selected is None:
        return set(DEFAULT_GROUPS)
    offered = options.get(CONF_GROUPS_OFFERED, LEGACY_GROUPS)
    # Groups added in a later version start with their catalog default.
    return set(selected) | (set(DEFAULT_GROUPS) - set(offered))


def with_group(options: Mapping[str, Any], key: str, on: bool) -> dict[str, Any]:
    """Options with a feature switched on or off. Its read speed is kept, so
    switching it on again brings back the old speed."""
    groups = enabled_groups(options)
    groups = groups | {key} if on else groups - {key}
    return {
        **options,
        CONF_GROUPS: [g for g in GROUP_KEYS if g in groups],
        CONF_GROUPS_OFFERED: list(GROUP_KEYS),
    }


def with_speed(options: Mapping[str, Any], group: Group, tier: int) -> dict[str, Any]:
    """Options with the read speed of a feature (stored only if not its default)."""
    new = dict(options)
    key = f"{CONF_SPEED_PREFIX}{group.key}"
    if tier == default_tier(group) or tier not in TIERS:
        new.pop(key, None)
    else:
        new[key] = tier
    return new


def with_firmware_speed(options: Mapping[str, Any], tier: int | None) -> dict[str, Any]:
    """Options with the speed of the update check (None: off). Modem firmware
    and packages are looked for at the same speed."""
    new = dict(options)
    key = f"{CONF_SPEED_PREFIX}{FIRMWARE_KEY}"
    if tier == DEFAULT_FIRMWARE_TIER:
        new.pop(key, None)
    else:
        new[key] = tier or 0
    if tier:
        for group_key in FIRMWARE_GROUPS:
            new = with_speed(new, GROUPS_BY_KEY[group_key], tier)
    return new


def with_flag(options: Mapping[str, Any], key: str, on: bool) -> dict[str, Any]:
    """Options with a yes/no setting (stored only when on)."""
    new = dict(options)
    if on:
        new[key] = True
    else:
        new.pop(key, None)
    return new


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
