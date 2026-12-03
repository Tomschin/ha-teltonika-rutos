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
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import RutosApi, RutosAuthError, RutosError
from .const import (
    CONF_SCHEME,
    DEFAULT_SCAN_INTERVAL,
    GROUP_DATA_USAGE,
    GROUP_GNSS,
    GROUP_IO,
    GROUP_MOBILE,
    GROUP_WAN,
    GROUPS,
)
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

    _remove_switched_off_entities(hass, entry, coordinator.enabled_groups())

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_on_options))
    return True


def _entity_group(key: str) -> str | None:
    """Value group of an entity, from the key part of its unique id."""
    if key.startswith("modem_"):
        return GROUP_MOBILE
    if key == "gps" or key.startswith("gps_"):
        return GROUP_GNSS
    # last_boot falls back to the loopback uptime from interfaces/status.
    if key.startswith("wan_") or key == "last_boot":
        return GROUP_WAN
    if key.startswith("data_"):
        return GROUP_DATA_USAGE
    if key.startswith("io_"):
        return GROUP_IO
    return None


@callback
def _remove_switched_off_entities(
    hass: HomeAssistant, entry: RutosConfigEntry, enabled: set[str]
) -> None:
    """Drop entities (and emptied modem sub-devices) of groups switched off in the options."""
    off = set(GROUPS) - enabled
    if not off:
        return
    ent_reg = er.async_get(hass)
    prefix = f"{entry.unique_id or entry.entry_id}_"
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if not ent.unique_id.startswith(prefix):
            continue
        if _entity_group(ent.unique_id.removeprefix(prefix)) in off:
            ent_reg.async_remove(ent.entity_id)
    if GROUP_MOBILE in off:
        dev_reg = dr.async_get(hass)
        modem_prefix = f"{prefix}modem_"
        for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
            if any(i[1].startswith(modem_prefix) for i in device.identifiers):
                dev_reg.async_remove_device(device.id)


async def _async_reload_on_options(hass: HomeAssistant, entry: RutosConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: RutosConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.api.async_logout()
    return unloaded
