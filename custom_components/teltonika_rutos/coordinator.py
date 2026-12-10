"""Data update coordinators for Teltonika RutOS."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    RutosApi,
    RutosAuthError,
    RutosConnectionError,
    RutosError,
    RutosNoData,
    RutosNotSupported,
    RutosPermissionError,
)
from .catalog import (
    CATALOG,
    CONF_FIRMWARE_ROUTER,
    DEFAULT_FIRMWARE_TIER,
    EP_FAILOVER_MEMBERS,
    EP_FAILOVER_POLICIES,
    EP_FAILOVER_RULES,
    EP_INTERFACES_CONFIG,
    EP_TOPOLOGY_SCAN,
    FIRMWARE_GROUPS,
    GROUP_CLIENTS,
    GROUP_CLIENTS_WIRED,
    GROUP_DATA_USAGE,
    GROUP_GNSS,
    GROUP_IO,
    GROUP_MOBILE,
    GROUP_WAN,
    GROUP_WAN_CONTROL,
    GROUPS_BY_KEY,
    SELECTABLE,
    STATUS_ERROR,
    STATUS_NO_DATA,
    STATUS_NO_HARDWARE,
    STATUS_NO_PERMISSION,
    STATUS_NOT_INSTALLED,
    STATUS_OK,
    Group,
    enabled_groups,
    firmware_tier,
    flatten,
    group_tier,
    tier_seconds,
)
from .const import (
    CONF_ALL_VALUES_PREFIX,
    CONF_ENDPOINT,
    CONF_FIRMWARE_CHANNEL,
    DEFAULT_FIRMWARE_CHANNEL,
    DOMAIN,
    EP_FOTA_CONFIG,
    EP_FW_DEVICE,
    EP_FW_UPDATES,
    EP_SYSTEM_DEVICE,
    FIRMWARE_RETRY_INTERVAL,
    LOGGER,
    MAX_STALE_POLLS,
    SUBENTRY_CUSTOM_VALUE,
)
from .parse import (
    Client,
    DataUsage,
    DeviceInfo,
    FotaConfig,
    GpsFix,
    IoPin,
    Modem,
    WanLink,
    WanState,
    dig,
    failover_members,
    find_key,
    newest_scan,
    parse_available_firmware,
    parse_clients,
    parse_device,
    parse_fota,
    parse_gps,
    parse_hardware,
    parse_io,
    parse_modems,
    parse_uptime,
    parse_usage_month,
    parse_wan,
    parse_wan_links,
    slim_interfaces_config,
)

# Seconds between writes of the last answers to disk.
VALUES_SAVE_DELAY = 300

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import RutosConfigEntry


@dataclass(slots=True)
class RutosState:
    """Snapshot of everything polled from the router."""

    device: DeviceInfo
    modems: dict[str, Modem] = field(default_factory=dict)
    gps: GpsFix | None = None
    wan: WanState | None = None
    usage_today: DataUsage | None = None
    usage_month: DataUsage | None = None
    io: dict[str, IoPin] = field(default_factory=dict)
    # Devices in the network by MAC (opt-in group "clients"); None = not read.
    clients: dict[str, Client] | None = None
    # Devices on the router's Wi-Fi right now (None = not read).
    wifi_clients: int | None = None
    # Is the last LAN scan recent enough to say who is on the cable?
    # None = wired presence not selected.
    wired_fresh: bool | None = None
    # Internet connections from the settings, best first (None = not read).
    wan_links: list[WanLink] | None = None
    # Failover members of the active policy (raw member configs).
    failover_members: list[dict[str, Any]] = field(default_factory=list)
    # When these values were read from the router (UTC).
    fetched: datetime | None = None
    # Latest raw response per endpoint (value groups and custom values).
    raw: dict[str, Any] = field(default_factory=dict)
    # Generic groups: flattened values per endpoint (see catalog.flatten).
    flat: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(slots=True)
class FirmwareState:
    """Installed vs. available firmware."""

    installed: str | None = None
    latest: str | None = None
    channel: str = DEFAULT_FIRMWARE_CHANNEL
    # Router's FOTA settings; None if not readable.
    fota: FotaConfig | None = None


class _BaseCoordinator[T](DataUpdateCoordinator[T]):
    """Shared helpers: optional endpoints are probed once and then skipped."""

    config_entry: RutosConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: RutosConfigEntry,
        api: RutosApi,
        name: str,
        interval: timedelta,
    ) -> None:
        super().__init__(
            hass, LOGGER, config_entry=entry, name=name, update_interval=interval
        )
        self.api = api
        self.unsupported: set[str] = set()

    async def _optional(self, path: str) -> Any:
        """GET an endpoint that may legitimately not exist on this model."""
        if path in self.unsupported:
            return None
        try:
            return await self.api.get(path)
        except (RutosNotSupported, RutosPermissionError) as err:
            LOGGER.info(
                "Endpoint %s not available (%s); related entities are skipped. "
                "If your device has this feature, check the RutOS user's permissions",
                path,
                err,
            )
            self.unsupported.add(path)
        except RutosConnectionError:
            raise
        except RutosError as err:
            LOGGER.debug("Endpoint %s failed this cycle: %s", path, err)
        return None


class RutosCoordinator(_BaseCoordinator[RutosState]):
    """Polls the router: system info always, value groups as selected.

    On the first poll every catalog group is probed once; the router's answer
    sets the group status (data / no permission / package missing / no data).
    Each group is read at most every ``Group.interval`` seconds; responses are
    kept between reads.
    """

    def __init__(
        self, hass: HomeAssistant, entry: RutosConfigEntry, api: RutosApi, interval: int
    ) -> None:
        super().__init__(hass, entry, api, "teltonika_rutos", timedelta(seconds=interval))
        self._base_interval = timedelta(seconds=interval)
        self._failed_polls = 0
        # Hardware the router reports (None = unknown), filled on first poll.
        self.hardware: dict[str, bool | None] = {}
        # Group key -> STATUS_*, filled on first poll.
        self.group_status: dict[str, str] = {}
        # Latest response per endpoint, and when each group was last read.
        self._responses: dict[str, Any] = {}
        self._last_read: dict[str, float] = {}
        # Group status of the last start: setup uses it instead of probing
        # every group again; the probe then runs in the background.
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.groups"
        )
        self.status_from_cache = False
        # Last answers of the router, for a fast start (see async_start_from_cache).
        self._values_store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.values"
        )
        # MACs ever seen on the cable: their trackers turn "unknown" instead
        # of "away" while there is no recent scan.
        self.wired_macs: set[str] = set()
        # MACs ever seen on the router's Wi-Fi. The LAN scan also lists Wi-Fi
        # devices (as "wired"), so these never count as wired devices.
        self.wifi_macs: set[str] = set()
        # (start of the newest finished scan, monotonic time it was finished)
        self._scan_seen: tuple[Any, float] | None = None

    def _store_data(self) -> dict[str, Any]:
        return {
            "group_status": self.group_status,
            "wired": sorted(self.wired_macs),
            "wifi": sorted(self.wifi_macs),
        }

    async def _async_save(self) -> None:
        await self._store.async_save(self._store_data())

    def _personal_endpoints(self) -> set[str]:
        return {ep for g in CATALOG if g.personal for ep in g.endpoints}

    def _save_values(self, system: Any, raw: dict[str, Any], fetched: datetime | None) -> None:
        """Keep the last answers for a fast next start (not data about other
        people's devices: that is read fresh)."""
        personal = self._personal_endpoints()
        payload = {
            "active": sorted(g.key for g in self.active_groups()),
            "system": system,
            "raw": {ep: data for ep, data in raw.items() if ep not in personal},
            "fetched": fetched.isoformat() if fetched else None,
        }
        self._values_store.async_delay_save(lambda: payload, VALUES_SAVE_DELAY)

    async def async_start_from_cache(self) -> bool:
        """Set up with the answers of the last run, if they fit the current
        selection; the first real poll then runs in the background."""
        cached = await self._values_store.async_load()
        if not isinstance(cached, dict) or not self.group_status:
            return False
        if cached.get("active") != sorted(g.key for g in self.active_groups()):
            return False
        system, raw = cached.get("system"), cached.get("raw")
        if not isinstance(system, dict) or not isinstance(raw, dict):
            return False
        self.hardware = parse_hardware(system)
        fetched = dt_util.parse_datetime(cached.get("fetched") or "")
        state = self._build_state(system, raw, fetched)
        # Personal groups were not stored: unknown until the first poll.
        state.clients = None
        state.wifi_clients = None
        state.wired_fresh = None
        self.async_set_updated_data(state)
        return True

    async def async_set_scan_result(self, data: Any) -> None:
        """New result of a LAN scan started by scan.TopologyScanner."""
        self._responses[EP_TOPOLOGY_SCAN] = data
        self._last_read[GROUP_CLIENTS_WIRED] = time.monotonic()
        await self.async_request_refresh()

    def _wired_scan(self, data: Any) -> dict[str, Any] | None:
        """Newest finished scan, if it is recent; else None."""
        if not isinstance(data, list):
            return None
        finished = [s for s in data if isinstance(s, dict) and s.get("stop")]
        scan = newest_scan(finished)
        if scan is None:
            return None
        now = time.monotonic()
        if self._scan_seen is None or self._scan_seen[0] != scan.get("start"):
            # Age by the router's clock only for a scan from before our start
            # (never negative, in case the clocks differ).
            try:
                age = max(time.time() - float(scan["stop"]), 0.0)
            except (TypeError, ValueError):
                age = 0.0
            if self._scan_seen is not None:
                age = 0.0
            self._scan_seen = (scan.get("start"), now - age)
        # Two missed scans (plus the scan time) make it stale.
        limit = 2 * self.group_interval(GROUPS_BY_KEY[GROUP_CLIENTS_WIRED]) + 120
        return scan if now - self._scan_seen[1] <= limit else None

    async def async_load_cached_status(self) -> None:
        """Group status as found on the last start (if any)."""
        cached = await self._store.async_load()
        if isinstance(cached, dict) and isinstance(cached.get("wired"), list):
            self.wired_macs = {str(m) for m in cached["wired"]}
        if isinstance(cached, dict) and isinstance(cached.get("wifi"), list):
            self.wifi_macs = {str(m) for m in cached["wifi"]}
        # Up to 0.1.1b38 Wi-Fi devices seen by the LAN scan were stored as wired.
        self.wired_macs -= self.wifi_macs
        status = cached.get("group_status") if isinstance(cached, dict) else None
        if isinstance(status, dict) and set(status) == {g.key for g in CATALOG}:
            self.group_status = status
            self.status_from_cache = True

    async def async_rediscover(self) -> bool:
        """Probe all groups again; True if the router's answers changed."""
        found = await self._probe_groups()
        # A passing error (timeout etc.) is no reason to reload.
        changed = any(
            found.get(key) != status
            and STATUS_ERROR not in (found.get(key), status)
            for key, status in self.group_status.items()
        )
        self.group_status = found
        self.status_from_cache = False
        await self._async_save()
        return changed

    def available_groups(self) -> list[str]:
        """Groups this router has (any status except missing hardware)."""
        return [
            g.key
            for g in CATALOG
            if self.group_status.get(g.key, STATUS_OK) != STATUS_NO_HARDWARE
        ]

    def enabled_groups(self) -> set[str]:
        """Groups selected in the options (catalog defaults if never saved)."""
        return enabled_groups(self.config_entry.options)

    async def async_reread_group(self, key: str) -> None:
        """Read a group again right now (after changing a router setting)."""
        self._last_read.pop(key, None)
        await self.async_refresh()

    def group_interval(self, group: Group) -> int:
        """Seconds between reads of a group (its read speed)."""
        options = self.config_entry.options
        return tier_seconds(options, group_tier(options, group))

    def all_values(self, group: Group) -> bool:
        """Create sensors for every value of this group (option, default off)?"""
        return bool(self.config_entry.options.get(f"{CONF_ALL_VALUES_PREFIX}{group.key}"))

    def wants_value(self, group: Group, endpoint: str, path: str) -> bool:
        """Is there a sensor for this value of a generic group?"""
        if group.curated and group.is_covered(path):
            return False
        return group.is_enabled_field(endpoint, path) or self.all_values(group)

    def active_groups(self) -> list[Group]:
        """Selected groups the router can deliver."""
        enabled = self.enabled_groups()
        # Update check off: no modem firmware or packages either.
        if firmware_tier(self.config_entry.options) is None:
            enabled -= set(FIRMWARE_GROUPS)
        return [
            g
            for g in CATALOG
            if g.key in enabled and self.group_status.get(g.key) in SELECTABLE
        ]

    def custom_endpoints(self) -> set[str]:
        """Endpoints read for custom values (config subentries)."""
        return {
            sub.data[CONF_ENDPOINT]
            for sub in self.config_entry.subentries.values()
            if sub.subentry_type == SUBENTRY_CUSTOM_VALUE
        }

    async def _async_update_data(self) -> RutosState:
        try:
            state = await self._fetch()
        except UpdateFailed as err:
            self._failed_polls += 1
            if self.data is not None and self._failed_polls < MAX_STALE_POLLS:
                LOGGER.warning(
                    "Router poll failed (%s/%s), keeping last values: %s",
                    self._failed_polls,
                    MAX_STALE_POLLS,
                    err,
                )
                return self.data
            raise
        if self._failed_polls:
            LOGGER.info("Router poll recovered after %s failure(s)", self._failed_polls)
        self._failed_polls = 0
        return state

    async def _read(self, endpoint: str) -> tuple[str, Any]:
        """GET one endpoint; returns (status, data)."""
        try:
            data = await self.api.get(endpoint)
        except RutosPermissionError:
            return STATUS_NO_PERMISSION, None
        except RutosNotSupported:
            return STATUS_NOT_INSTALLED, None
        except RutosNoData:
            return STATUS_NO_DATA, None
        except (RutosConnectionError, RutosAuthError):
            raise
        except RutosError as err:
            LOGGER.debug("Endpoint %s failed: %s", endpoint, err)
            return STATUS_ERROR, None
        if endpoint == EP_INTERFACES_CONFIG:
            # Keep only what the WAN switches need (no APN logins).
            data = slim_interfaces_config(data)
        return STATUS_OK, data

    async def _probe_groups(self) -> dict[str, str]:
        """Probe every catalog group once (a few requests in parallel)."""
        sem = asyncio.Semaphore(6)
        now = time.monotonic()
        found: dict[str, str] = {}

        async def probe(group: Group) -> None:
            if group.hardware and self.hardware.get(group.hardware) is False:
                found[group.key] = STATUS_NO_HARDWARE
                return
            async with sem:
                status, data = await self._read(group.endpoints[0])
            found[group.key] = status
            if status == STATUS_OK:
                self._responses[group.endpoints[0]] = data
                if len(group.endpoints) == 1:
                    self._last_read[group.key] = now

        # A connection error aborts the whole probe; it is repeated next poll.
        await asyncio.gather(*(probe(g) for g in CATALOG))
        LOGGER.debug("Value groups: %s", found)
        return found

    async def _fetch(self) -> RutosState:
        try:
            system = await self.api.get(EP_SYSTEM_DEVICE)
            if not self.hardware:
                self.hardware = parse_hardware(system)
                LOGGER.debug("Detected hardware: %s", self.hardware)
            if not self.group_status:
                self.group_status = await self._probe_groups()
                await self._async_save()

            now = time.monotonic()
            active = self.active_groups()
            # Tick as often as the fastest selected group needs.
            self.update_interval = timedelta(
                seconds=min(
                    [self._base_interval.total_seconds()]
                    + [self.group_interval(g) for g in active if not g.on_demand]
                )
            )
            due = [
                group
                for group in active
                # On-demand groups: once, then only via async_reread_group.
                if (last := self._last_read.get(group.key)) is None
                # Small tolerance so a 60 s group is not skipped on a 59.9 s tick.
                or (not group.on_demand and now - last >= self.group_interval(group) - 5)
            ]
            sem = asyncio.Semaphore(4)

            lost: set[str] = set()

            async def read(group: Group, endpoint: str) -> None:
                async with sem:
                    status, data = await self._read(endpoint)
                if status == STATUS_OK:
                    self._responses[endpoint] = data
                elif status == STATUS_NO_DATA:
                    self._responses.pop(endpoint, None)
                elif status == STATUS_NO_PERMISSION:
                    # Right taken away on the router: stop reading the group;
                    # the reload below shows it in the options and in Repairs.
                    self._responses.pop(endpoint, None)
                    lost.add(group.key)

            await asyncio.gather(*(read(g, ep) for g in due for ep in g.endpoints))
            if lost:
                LOGGER.warning("No permission any more for %s; reloading", sorted(lost))
                for key in lost:
                    self.group_status[key] = STATUS_NO_PERMISSION
                await self._async_save()
                self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
            for group in due:
                self._last_read[group.key] = now

            # Only responses of selected groups; others may be stale.
            raw: dict[str, Any] = {
                endpoint: self._responses[endpoint]
                for group in self.active_groups()
                for endpoint in group.endpoints
                if endpoint in self._responses
            }
            for endpoint in self.custom_endpoints():
                if endpoint not in raw:
                    raw[endpoint] = await self._optional(endpoint)
        except RutosAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except RutosError as err:
            raise UpdateFailed(str(err)) from err

        state = self._build_state(system, raw, dt_util.utcnow())
        self._save_values(system, raw, state.fetched)
        return state

    def _build_state(
        self, system: Any, raw: dict[str, Any], fetched: datetime | None
    ) -> RutosState:
        """Turn the router's answers into the snapshot the entities read."""
        active = {g.key for g in self.active_groups()}

        def group_data(key: str) -> Any:
            if key not in active:
                return None
            return raw.get(GROUPS_BY_KEY[key].endpoints[0])

        modems = group_data(GROUP_MOBILE)
        interfaces = group_data(GROUP_WAN)
        usage = group_data(GROUP_DATA_USAGE)
        device = parse_device(system)
        if device.uptime is None:
            device.uptime = parse_uptime(interfaces)
        today_month = parse_usage_month(usage)

        clients = None
        wired_fresh = None
        if GROUP_CLIENTS in active or GROUP_CLIENTS_WIRED in active:
            wireless, leases = (
                (raw.get(ep) for ep in GROUPS_BY_KEY[GROUP_CLIENTS].endpoints)
                if GROUP_CLIENTS in active
                else (None, None)
            )
            scan = None
            if GROUP_CLIENTS_WIRED in active:
                scan = self._wired_scan(raw.get(EP_TOPOLOGY_SCAN))
                wired_fresh = scan is not None
            clients = parse_clients(wireless, leases, scan)
            wifi = {mac for mac, c in clients.items() if c.wifi}
            wired = {mac for mac, c in clients.items() if c.wired and not c.wifi}
            wired -= self.wifi_macs | wifi
            if not wifi <= self.wifi_macs or not wired <= self.wired_macs or (
                self.wired_macs & wifi
            ):
                self.wifi_macs |= wifi
                self.wired_macs = (self.wired_macs | wired) - self.wifi_macs
                self._store.async_delay_save(self._store_data, 5)
        return RutosState(
            device=device,
            modems=parse_modems(modems) if modems is not None else {},
            gps=parse_gps(group_data(GROUP_GNSS)),
            wan=parse_wan(interfaces),
            usage_today=today_month[0] if today_month else None,
            usage_month=today_month[1] if today_month else None,
            io=parse_io(group_data(GROUP_IO)),
            clients=clients,
            wifi_clients=(
                sum(c.wifi for c in clients.values())
                if clients is not None and GROUP_CLIENTS in active
                else None
            ),
            wired_fresh=wired_fresh,
            wan_links=(
                parse_wan_links(raw.get(EP_INTERFACES_CONFIG))
                if GROUP_WAN_CONTROL in active and EP_INTERFACES_CONFIG in raw
                else None
            ),
            failover_members=(
                failover_members(
                    raw.get(EP_FAILOVER_RULES),
                    raw.get(EP_FAILOVER_POLICIES),
                    raw.get(EP_FAILOVER_MEMBERS),
                )
                if GROUP_WAN_CONTROL in active
                else []
            ),
            fetched=fetched,
            raw=raw,
            flat={
                endpoint: flatten(raw[endpoint])
                for g in self.active_groups()
                if g.generic
                for endpoint in g.endpoints
                if endpoint in raw
            },
        )


class FirmwareCoordinator(_BaseCoordinator[FirmwareState]):
    """Reads the router's FOTA settings and asks it what Teltonika's FOTA
    server offers (speed "Check" in the options, Normal by default).

    The FOTA settings are always read (switch and select depend on them);
    with Check off, or FOTA off in the router, no update is looked for.
    """

    def __init__(self, hass: HomeAssistant, entry: RutosConfigEntry, api: RutosApi) -> None:
        tier = firmware_tier(entry.options)
        # Check off (or router firmware unticked): still read the FOTA
        # settings at the default speed.
        self.check_updates = tier is not None and bool(
            entry.options.get(CONF_FIRMWARE_ROUTER, True)
        )
        self._check_interval = timedelta(
            seconds=tier_seconds(entry.options, tier or DEFAULT_FIRMWARE_TIER)
        )
        super().__init__(hass, entry, api, "teltonika_rutos_firmware", self._check_interval)

    async def _async_update_data(self) -> FirmwareState:
        try:
            fota = parse_fota(await self._optional(EP_FOTA_CONFIG))
            wanted = self.check_updates and not (fota and fota.enabled is False)
            current = await self._optional(EP_FW_DEVICE) if wanted else None
            updates = await self._optional(EP_FW_UPDATES) if wanted else None
        except RutosAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except RutosError as err:
            # Try again soon, not only at the next regular check.
            self.update_interval = min(FIRMWARE_RETRY_INTERVAL, self._check_interval)
            raise UpdateFailed(str(err)) from err
        self.update_interval = self._check_interval

        installed = None
        if current is not None:
            installed = dig(current, "version", "fw_version", "device.version") or find_key(
                current, "version", "fw_version"
            )
        if not installed and self.config_entry.runtime_data.coordinator.data:
            installed = self.config_entry.runtime_data.coordinator.data.device.firmware

        # The router's preference decides; the old option only if unreadable.
        if fota and fota.latest is not None:
            channel = "latest" if fota.latest else DEFAULT_FIRMWARE_CHANNEL
        else:
            channel = self.config_entry.options.get(
                CONF_FIRMWARE_CHANNEL, DEFAULT_FIRMWARE_CHANNEL
            )
        latest = parse_available_firmware(updates, channel) if updates is not None else None
        return FirmwareState(
            installed=str(installed) if installed else None,
            # Not looked for: unknown, so nothing looks "up to date".
            latest=(latest or (str(installed) if installed else None)) if wanted else None,
            channel=channel,
            fota=fota,
        )
