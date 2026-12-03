"""Teltonika RutOS integration for Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import RutosApi, RutosAuthError, RutosError
from .const import CONF_SCHEME, DEFAULT_SCAN_INTERVAL
from .coordinator import FirmwareCoordinator, RutosCoordinator
from .entity import router_device_info

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.DEVICE_TRACKER,
    Platform.SENSOR,
    Platform.UPDATE,
]


@dataclass(slots=True)
class RutosRuntimeData:
    """Objects shared by all platforms of one config entry."""

    api: RutosApi
    coordinator: RutosCoordinator
    firmware: FirmwareCoordinator
    # Registry id of the router device; parent of modem sub-devices.
    router_device_id: str | None = None


type RutosConfigEntry = ConfigEntry[RutosRuntimeData]


async def async_setup_entry(hass: HomeAssistant, entry: RutosConfigEntry) -> bool:
    """Set up a RutOS device from a config entry."""
    verify_ssl = entry.data.get(CONF_VERIFY_SSL, False)
    api = RutosApi(
        async_get_clientsession(hass, verify_ssl=verify_ssl),
        entry.data[CONF_HOST],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        scheme=entry.data.get(CONF_SCHEME, "https"),
        verify_ssl=verify_ssl,
    )
    try:
        await api.async_login()
    except RutosAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except RutosError as err:
        raise ConfigEntryNotReady(str(err)) from err

    interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    coordinator = RutosCoordinator(hass, entry, api, interval)
    firmware = FirmwareCoordinator(hass, entry, api)
    entry.runtime_data = RutosRuntimeData(api, coordinator, firmware)

    await coordinator.async_config_entry_first_refresh()
    # Firmware check talks to Teltonika's FOTA server via the router; a failure
    # there must not block setup.
    await firmware.async_refresh()

    # Register the router device up front so modem sub-devices can reference
    # it by registry id (DeviceInfo.via_device is deprecated, removed in 2027.8).
    router = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **router_device_info(coordinator)
    )
    entry.runtime_data.router_device_id = router.id

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_on_options))
    return True


async def _async_reload_on_options(hass: HomeAssistant, entry: RutosConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: RutosConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.api.async_logout()
    return unloaded
