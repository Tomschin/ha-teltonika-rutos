"""Teltonika RutOS integration for Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.translation import async_get_translations

from .api import RutosApi, RutosAuthError, RutosError
from .catalog import (
    CATALOG,
    CONF_AREA,
    DEVICE_MOBILE,
    GROUP_CLIENTS_WIRED,
    GROUP_GNSS,
    GROUP_PACKAGES,
    GROUPS_BY_KEY,
    SECTION_SYSTEM,
    STATUS_NO_DATA,
    STATUS_NO_PERMISSION,
    STATUS_NOT_INSTALLED,
    STATUS_OK,
    SUBENTRY_SYSTEM,
    scan_seconds,
    section_data,
    subentry_areas,
    system_subentry,
)
from .const import (
    CONF_HOME_FOLLOWS_GPS,
    CONF_SCHEME,
    DOMAIN,
    LOGGER,
)
from .coordinator import FirmwareCoordinator, RutosCoordinator
from .entity import router_device_info, topic_device_id
from .home import async_setup_home_follow
from .rights import page
from .scan import TopologyScanner

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.DEVICE_TRACKER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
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
    # Subentry holding the router device: deleting it removes the router.
    system_subentry_id: str | None = None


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

    coordinator = RutosCoordinator(hass, entry, api, scan_seconds(entry.options))
    firmware = FirmwareCoordinator(hass, entry, api)
    entry.runtime_data = RutosRuntimeData(api, coordinator, firmware)

    await coordinator.async_load_cached_status()
    # Reading every selected group takes ~20 s on a RUTC50. If the last run's
    # answers fit, start with them and poll right after setup instead.
    fast = coordinator.status_from_cache and await coordinator.async_start_from_cache()
    if not fast:
        await coordinator.async_config_entry_first_refresh()
    # The rest runs after setup, one after the other (the router gets slow
    # with many parallel requests): first poll, group probe, firmware check.
    entry.async_create_background_task(
        hass, _async_after_start(hass, entry, fast), "teltonika_rutos start"
    )

    # Register the router device up front so modem sub-devices can reference
    # it by registry id (DeviceInfo.via_device is deprecated, removed in 2027.8).
    system = system_subentry(entry)
    if system is None:
        # Entries from before the sections: System is created here.
        tr = await async_get_translations(hass, hass.config.language, "selector", {DOMAIN})
        system = ConfigSubentry(
            data=MappingProxyType(section_data(SECTION_SYSTEM, [])),
            subentry_type=SUBENTRY_SYSTEM,
            title=tr.get(f"component.{DOMAIN}.selector.words.options.{SECTION_SYSTEM}", "System"),
            unique_id=SECTION_SYSTEM,
        )
        hass.config_entries.async_add_subentry(entry, system)
    entry.runtime_data.system_subentry_id = system.subentry_id
    info = router_device_info(coordinator)
    router = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        config_subentry_id=system.subentry_id,
        # DeviceInfo is a dataclass in newer Home Assistant, a dict before.
        **(info.as_dict() if hasattr(info, "as_dict") else info),
    )
    entry.runtime_data.router_device_id = router.id

    if GROUP_CLIENTS_WIRED in {g.key for g in coordinator.active_groups()}:
        entry.async_create_background_task(
            hass,
            TopologyScanner(hass, entry, coordinator).async_run(),
            "teltonika_rutos network scan",
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, f"wired_scan_no_permission_{entry.entry_id}")

    if entry.options.get(CONF_HOME_FOLLOWS_GPS) and GROUP_GNSS in {
        g.key for g in coordinator.active_groups()
    }:
        async_setup_home_follow(hass, entry, coordinator)
    else:
        ir.async_delete_issue(hass, DOMAIN, f"home_zone_override_{entry.entry_id}")

    names = await _group_names(hass)
    _update_permission_issue(hass, entry, coordinator, names)
    _update_packages_issue(hass, entry, coordinator, names)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_on_options))
    return True


async def _group_names(hass: HomeAssistant) -> dict[str, str]:
    """Group names in the user's language, for texts in the Repairs panel."""
    tr = await async_get_translations(hass, hass.config.language, "selector", {DOMAIN})
    prefix = f"component.{DOMAIN}.selector.groups.options."
    return {key[len(prefix) :]: name for key, name in tr.items() if key.startswith(prefix)}


@callback
def _update_permission_issue(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    coordinator: RutosCoordinator,
    names: dict[str, str],
) -> None:
    """Repairs entry when a value of an added feature cannot be read."""
    issue_id = f"group_unavailable_{entry.entry_id}"
    selected = coordinator.enabled_groups()
    blocked = {
        status: sorted(
            g
            for g in selected
            if coordinator.group_status.get(g) == status
            # A feature may include optional packages: missing ones are fine.
            and not (status == STATUS_NOT_INSTALLED and GROUPS_BY_KEY[g].package)
        )
        for status in (STATUS_NO_PERMISSION, STATUS_NOT_INSTALLED)
    }
    if not any(blocked.values()):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="group_unavailable",
        translation_placeholders={
            "router": entry.title,
            "no_permission": "".join(
                f"\n- {names.get(g, g)}: "
                f"{', '.join(dict.fromkeys(page(ep) for ep in GROUPS_BY_KEY[g].endpoints))}"
                for g in blocked[STATUS_NO_PERMISSION]
            )
            or " -",
            "not_installed": ", ".join(names.get(g, g) for g in blocked[STATUS_NOT_INSTALLED])
            or "-",
        },
    )


@callback
def _update_packages_issue(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    coordinator: RutosCoordinator,
    names: dict[str, str],
) -> None:
    """Repairs entry when packages are installed but their updates cannot be watched."""
    issue_id = f"packages_unwatched_{entry.entry_id}"
    installed = sorted(
        g.key
        for g in CATALOG
        if g.package
        and coordinator.group_status.get(g.key) in (STATUS_OK, STATUS_NO_DATA)
    )
    if not installed or coordinator.group_status.get(GROUP_PACKAGES) != STATUS_NO_PERMISSION:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="packages_unwatched",
        translation_placeholders={
            "router": entry.title,
            "packages": ", ".join(names.get(g, g) for g in installed),
        },
    )


async def _async_after_start(hass: HomeAssistant, entry: RutosConfigEntry, fast: bool) -> None:
    """Background work after setup, in sequence."""
    runtime = entry.runtime_data
    if fast:
        await runtime.coordinator.async_refresh()
    if runtime.coordinator.status_from_cache:
        await _async_rediscover(hass, entry)
    # Firmware check talks to Teltonika's FOTA server via the router (slow on
    # mobile links).
    if runtime.firmware.check_updates:
        await runtime.firmware.async_refresh()


async def _async_rediscover(hass: HomeAssistant, entry: RutosConfigEntry) -> None:
    """Check the groups again after a fast start; reload if the router changed
    (rights granted or taken, package installed or removed)."""
    try:
        changed = await entry.runtime_data.coordinator.async_rediscover()
    except RutosError as err:
        LOGGER.debug("Group probe after start failed: %s", err)
        return
    if changed:
        LOGGER.info("Router permissions or packages changed; reloading")
        hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: RutosConfigEntry, device: dr.DeviceEntry
) -> bool:
    """"Remove device" on a feature device removes that feature."""
    subentry_id = getattr(device, "config_subentry_id", None)
    if device.id == entry.runtime_data.router_device_id or subentry_id not in entry.subentries:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="router_not_removable"
        )
    base = entry.unique_id or entry.entry_id
    subentry = entry.subentries[subentry_id]
    areas = subentry_areas(subentry.data)
    gone = [a for a in areas if (DOMAIN, topic_device_id(base, a)) in device.identifiers]
    if not gone and DEVICE_MOBILE in areas:
        # A modem of a router with two modems.
        gone = [DEVICE_MOBILE]
    rest = [a for a in areas if a not in gone]
    section = subentry.data.get(CONF_AREA)

    @callback
    def remove_feature() -> None:
        current = entry.subentries.get(subentry_id)
        if current is None or not gone:
            return
        if rest or current.subentry_type == SUBENTRY_SYSTEM:
            hass.config_entries.async_update_subentry(
                entry, current, data=section_data(section, rest)
            )
        else:
            hass.config_entries.async_remove_subentry(entry, subentry_id)

    # After Home Assistant has removed the device.
    hass.loop.call_soon(remove_feature)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: RutosConfigEntry) -> None:
    """Delete the stored group status and last answers."""
    for name in ("groups", "values"):
        await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.{name}").async_remove()


async def _async_reload_on_options(hass: HomeAssistant, entry: RutosConfigEntry) -> None:
    if entry.runtime_data.system_subentry_id not in entry.subentries:
        # System was deleted: that removes the router from Home Assistant.
        LOGGER.info("System deleted; removing %s", entry.title)
        hass.async_create_task(hass.config_entries.async_remove(entry.entry_id))
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: RutosConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.api.async_logout()
    return unloaded
