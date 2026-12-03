"""Data update coordinators for Teltonika RutOS."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    RutosApi,
    RutosAuthError,
    RutosConnectionError,
    RutosError,
    RutosNotSupported,
    RutosPermissionError,
)
from .const import (
    CONF_ENDPOINT,
    CONF_FIRMWARE_CHANNEL,
    CONF_GROUPS,
    CONF_GROUPS_OFFERED,
    DEFAULT_FIRMWARE_CHANNEL,
    EP_DATA_USAGE_MONTH,
    EP_FW_DEVICE,
    EP_FW_UPDATES,
    EP_GPS_POSITION,
    EP_INTERFACES,
    EP_IO,
    EP_MODEMS,
    EP_SYSTEM_DEVICE,
    FIRMWARE_CHECK_INTERVAL,
    GROUP_DATA_USAGE,
    GROUP_GNSS,
    GROUP_IO,
    GROUP_MOBILE,
    GROUP_WAN,
    GROUPS,
    GROUPS_BEFORE_IO,
    LOGGER,
    MAX_STALE_POLLS,
    SUBENTRY_CUSTOM_VALUE,
)
from .parse import (
    DataUsage,
    DeviceInfo,
    GpsFix,
    IoPin,
    Modem,
    WanState,
    dig,
    find_key,
    parse_available_firmware,
    parse_device,
    parse_gps,
    parse_hardware,
    parse_io,
    parse_modems,
    parse_uptime,
    parse_usage_month,
    parse_wan,
)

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
    # When these values were read from the router (UTC).
    fetched: datetime | None = None
    # Raw responses of endpoints used by custom values, keyed by endpoint.
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class FirmwareState:
    """Installed vs. available firmware."""

    installed: str | None = None
    latest: str | None = None
    channel: str = DEFAULT_FIRMWARE_CHANNEL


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


_GROUP_ENDPOINT = {
    GROUP_MOBILE: EP_MODEMS,
    GROUP_GNSS: EP_GPS_POSITION,
    GROUP_WAN: EP_INTERFACES,
    GROUP_DATA_USAGE: EP_DATA_USAGE_MONTH,
    GROUP_IO: EP_IO,
}


class RutosCoordinator(_BaseCoordinator[RutosState]):
    """Fast poll: system, modems, GPS, WAN."""

    def __init__(
        self, hass: HomeAssistant, entry: RutosConfigEntry, api: RutosApi, interval: int
    ) -> None:
        super().__init__(hass, entry, api, "teltonika_rutos", timedelta(seconds=interval))
        self._failed_polls = 0
        # Hardware the router reports (None = unknown), filled on first poll.
        self.hardware: dict[str, bool | None] = {}

    def available_groups(self) -> list[str]:
        """Value groups this router can deliver (for the options form)."""
        groups = []
        for group in GROUPS:
            if self.hardware.get(group) is False:
                continue
            if _GROUP_ENDPOINT[group] in self.unsupported:
                continue
            groups.append(group)
        return groups

    def enabled_groups(self) -> set[str]:
        """Groups selected in the options; all by default."""
        options = self.config_entry.options
        selected = options.get(CONF_GROUPS)
        if selected is None:
            return set(GROUPS)
        offered = options.get(CONF_GROUPS_OFFERED, GROUPS_BEFORE_IO)
        # Groups added in a later version are on until the user decides.
        return set(selected) | (set(GROUPS) - set(offered))

    def custom_endpoints(self) -> set[str]:
        """Endpoints read for custom values (config subentries)."""
        return {
            sub.data[CONF_ENDPOINT]
            for sub in self.config_entry.subentries.values()
            if sub.subentry_type == SUBENTRY_CUSTOM_VALUE
        }

    async def _group(self, group: str) -> Any:
        """GET the endpoint of a group, unless switched off or absent."""
        if group not in self.enabled_groups() or self.hardware.get(group) is False:
            return None
        return await self._optional(_GROUP_ENDPOINT[group])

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

    async def _fetch(self) -> RutosState:
        try:
            system = await self.api.get(EP_SYSTEM_DEVICE)
            if not self.hardware:
                self.hardware = parse_hardware(system)
                LOGGER.debug("Detected hardware: %s", self.hardware)
            modems = await self._group(GROUP_MOBILE)
            gps = await self._group(GROUP_GNSS)
            interfaces = await self._group(GROUP_WAN)
            usage = await self._group(GROUP_DATA_USAGE)
            io = await self._group(GROUP_IO)
            fetched = {
                EP_SYSTEM_DEVICE: system,
                EP_MODEMS: modems,
                EP_GPS_POSITION: gps,
                EP_INTERFACES: interfaces,
                EP_DATA_USAGE_MONTH: usage,
                EP_IO: io,
            }
            raw: dict[str, Any] = {}
            for endpoint in self.custom_endpoints():
                if fetched.get(endpoint) is None:
                    fetched[endpoint] = await self._optional(endpoint)
                raw[endpoint] = fetched[endpoint]
        except RutosAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except RutosError as err:
            raise UpdateFailed(str(err)) from err

        device = parse_device(system)
        if device.uptime is None:
            device.uptime = parse_uptime(interfaces)
        today_month = parse_usage_month(usage)
        return RutosState(
            device=device,
            modems=parse_modems(modems) if modems is not None else {},
            gps=parse_gps(gps),
            wan=parse_wan(interfaces),
            usage_today=today_month[0] if today_month else None,
            usage_month=today_month[1] if today_month else None,
            io=parse_io(io),
            fetched=dt_util.utcnow(),
            raw=raw,
        )


class FirmwareCoordinator(_BaseCoordinator[FirmwareState]):
    """Slow poll (every 6 h): asks the router what Teltonika's FOTA server offers.

    Whether the router queries the server live or answers from its own cached
    FOTA check (System > Firmware > FOTA Settings) is not known yet.
    """

    def __init__(self, hass: HomeAssistant, entry: RutosConfigEntry, api: RutosApi) -> None:
        super().__init__(hass, entry, api, "teltonika_rutos_firmware", FIRMWARE_CHECK_INTERVAL)

    async def _async_update_data(self) -> FirmwareState:
        try:
            current = await self._optional(EP_FW_DEVICE)
            updates = await self._optional(EP_FW_UPDATES)
        except RutosAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except RutosError as err:
            raise UpdateFailed(str(err)) from err

        installed = None
        if current is not None:
            installed = dig(current, "version", "fw_version", "device.version") or find_key(
                current, "version", "fw_version"
            )
        if not installed and self.config_entry.runtime_data.coordinator.data:
            installed = self.config_entry.runtime_data.coordinator.data.device.firmware

        channel = self.config_entry.options.get(CONF_FIRMWARE_CHANNEL, DEFAULT_FIRMWARE_CHANNEL)
        latest = parse_available_firmware(updates, channel)
        return FirmwareState(
            installed=str(installed) if installed else None,
            latest=latest or (str(installed) if installed else None),
            channel=channel,
        )
