"""Data update coordinators for Teltonika RutOS."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    RutosApi,
    RutosAuthError,
    RutosConnectionError,
    RutosError,
    RutosNotSupported,
    RutosPermissionError,
)
from .const import (
    CONF_FIRMWARE_CHANNEL,
    DEFAULT_FIRMWARE_CHANNEL,
    EP_DATA_USAGE_MONTH,
    EP_FW_DEVICE,
    EP_FW_UPDATES,
    EP_GPS_POSITION,
    EP_INTERFACES,
    EP_MODEMS,
    EP_SYSTEM_DEVICE,
    FIRMWARE_CHECK_INTERVAL,
    LOGGER,
)
from .parse import (
    DataUsage,
    DeviceInfo,
    GpsFix,
    Modem,
    WanState,
    dig,
    find_key,
    parse_available_firmware,
    parse_device,
    parse_gps,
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


class RutosCoordinator(_BaseCoordinator[RutosState]):
    """Fast poll: system, modems, GPS, WAN."""

    def __init__(
        self, hass: HomeAssistant, entry: RutosConfigEntry, api: RutosApi, interval: int
    ) -> None:
        super().__init__(hass, entry, api, "teltonika_rutos", timedelta(seconds=interval))

    async def _async_update_data(self) -> RutosState:
        try:
            system = await self.api.get(EP_SYSTEM_DEVICE)
            modems = await self._optional(EP_MODEMS)
            gps = await self._optional(EP_GPS_POSITION)
            interfaces = await self._optional(EP_INTERFACES)
            usage = await self._optional(EP_DATA_USAGE_MONTH)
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
