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

from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from .parse import MODEM_FIELDS
from .redact import is_sensitive, looks_like_address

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


@dataclass(frozen=True, slots=True)
class Group:
    """One value group = one or more read endpoints."""

    key: str
    endpoints: tuple[str, ...]
    # Seconds between two reads; None = the general poll interval.
    # Users can override it per group in the options (interval_<key>).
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
    # Generic values enabled by default, as fnmatch patterns on "endpoint:path".
    enabled: tuple[str, ...] = ()
    meta: tuple[FieldMeta, ...] = field(default=())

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

    def field_meta(self, path: str) -> FieldMeta | None:
        """Unit etc. for a generic value."""
        last = path.rsplit(".", 1)[-1]
        return next((m for m in self.meta if fnmatchcase(last, m.pattern)), None)


GROUP_MOBILE = "mobile"
GROUP_GNSS = "gnss"
GROUP_WAN = "wan"
GROUP_DATA_USAGE = "data_usage"
GROUP_IO = "io"
GROUP_PACKAGES = "packages"
GROUP_CLIENTS = "clients"
GROUP_CLIENTS_WIRED = "clients_wired"
GROUP_WAN_CONTROL = "wan_control"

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
    ),
    Group(
        GROUP_GNSS,
        ("gps/position/status",),
        hardware="gnss",
        curated=True,
        covered=frozenset(
            {"fix_status", "altitude", "speed", "angle", "satellites", "accuracy", "timestamp"}
        ),
    ),
    Group(GROUP_WAN, ("interfaces/status",), curated=True),
    # Time series (one row per day) - no single values to show.
    Group(GROUP_DATA_USAGE, ("data_usage/month/status",), curated=True, extras=False),
    Group(
        GROUP_IO,
        ("io/status",),
        hardware="io",
        curated=True,
        covered=frozenset({"value", "hr_state", "io_name", "direction", "custom_name"}),
    ),
    Group(GROUP_PACKAGES, (EP_PACKAGES,), interval=6 * 3600, curated=True, extras=False),
    # Devices in the network (presence): Wi-Fi clients, names from DHCP leases.
    Group(
        GROUP_CLIENTS,
        (EP_WIFI_INTERFACES, EP_DHCP_LEASES),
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
    ),
    Group(
        "failover",
        ("failover/status",),
        enabled=("*.online", "*.status"),
    ),
    Group(
        "sim_cards",
        ("sim_cards/status",),
        interval=300,
        hardware="mobile",
        enabled=("*.primary",),
    ),
    Group(
        "sim_switch",
        ("sim_switch/status",),
        interval=300,
        hardware="mobile",
    ),
    Group(
        "impulse_counter",
        ("impulse_counter/global", "impulse_counter/status"),
        hardware="io",
        enabled=("impulse_counter/status:*", "impulse_counter/global:enabled"),
    ),
    Group(
        "io_scheduler",
        ("io/scheduler/global",),
        interval=300,
        hardware="io",
        default=False,
        enabled=("*:enabled",),
    ),
    Group(
        "speedtest",
        ("speedtest/status",),
        interval=900,
        default=False,
        enabled=("*:avgDownloadSpeed", "*:avgUploadSpeed", "*:isp", "*:state"),
        meta=(
            FieldMeta("avg*Speed", "Mbit/s", "data_rate", scale=1e-6),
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
        interval=300,
        package=True,
        enabled=("*.status", "*.message"),
    ),
    Group("starlink", ("starlink/status",), package=True, enabled=("*",)),
    Group(
        "vpn",
        ("openvpn/status", "ipsec/status"),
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
        "modem_firmware",
        ("firmware/modem/status", "firmware/modem/updates/status"),
        interval=6 * 3600,
        hardware="mobile",
        default=False,
        enabled=("*.version", "*.update_exists"),
    ),
    Group(
        "services",
        ("services/status",),
        interval=3600,
        default=False,
        enabled=("*.status",),
    ),
    Group(
        "profiles",
        ("profiles/status",),
        interval=3600,
        default=False,
        enabled=("*",),
    ),
)

GROUPS_BY_KEY = {g.key: g for g in CATALOG}
GROUP_KEYS = [g.key for g in CATALOG]
DEFAULT_GROUPS = [g.key for g in CATALOG if g.default]
# Groups that existed before the catalog (0.1.0); used to tell which groups a
# user saw when saving the options with an older version.
LEGACY_GROUPS = [GROUP_MOBILE, GROUP_GNSS, GROUP_WAN, GROUP_DATA_USAGE, GROUP_IO]

# List items are keyed by the first of these fields, so entity ids stay
# stable when the router reorders a list.
_ITEM_KEYS = ("id", "service", "name", "interface", "sim", "section_name")
# Fields never turned into entities (keys, bookkeeping).
_SKIP_FIELDS = {".type", ".name", "section_name", "path", "url"}


def flatten(data: object) -> dict[str, object]:
    """Single values of an API response, by stable path.

    Lists of objects are keyed by an id-like field (``services.DMVPN.status``
    instead of ``0.status``). Personal data is left out (see ``redact``).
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
                if is_sensitive(key):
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
        elif node is not None and node != "" and not looks_like_address(node):
            out[path] = node

    walk(data, "")
    return out
