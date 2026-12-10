"""Teltonika RutOS integration for Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.translation import async_get_translations

from .api import RutosApi, RutosAuthError, RutosError
from .catalog import (
    CATALOG,
    GROUP_CLIENTS_WIRED,
    GROUP_GNSS,
    GROUP_MOBILE,
    GROUP_PACKAGES,
    GROUPS_BY_KEY,
    SELECTABLE,
    STATUS_NO_DATA,
    STATUS_NO_PERMISSION,
    STATUS_NOT_INSTALLED,
    STATUS_OK,
    TIER_ROUTER,
    entity_group,
    setting_group,
    tier_seconds,
)
from .catalog import (
    GROUP_KEYS as GROUPS,
)
from .const import (
    CONF_HOME_FOLLOWS_GPS,
    CONF_SCHEME,
    DOMAIN,
    LOGGER,
)
from .coordinator import FirmwareCoordinator, RutosCoordinator
from .entity import router_device_info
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

    interval = tier_seconds(entry.options, TIER_ROUTER)
    coordinator = RutosCoordinator(hass, entry, api, interval)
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
    # All entities of the router, custom values included, belong to the main
    # entry (no subentry); this also brings the device back if an older
    # version had moved it into a custom value's subentry.
    router = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        config_subentry_id=None,
        **router_device_info(coordinator),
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

    _remove_switched_off_entities(hass, entry, coordinator)
    names = await _group_names(hass)
    _update_permission_issue(hass, entry, coordinator, names)
    _update_packages_issue(hass, entry, coordinator, names)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _remove_empty_topic_devices(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_reload_on_options))
    return True


@callback
def _remove_empty_topic_devices(hass: HomeAssistant, entry: RutosConfigEntry) -> None:
    """Drop devices of this router left without entities: topic sub-devices
    (Mobile, Internet, ...) and devices in the network that older versions
    created for their trackers (now on "Wi-Fi devices" / "Wired devices")."""
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    router_id = entry.runtime_data.router_device_id
    devices = [
        *dr.async_entries_for_config_entry(dev_reg, entry.entry_id),
        *dr.async_child_entries_for_config_entry(dev_reg, entry.entry_id),
    ]
    for device in devices:
        # Never a device another integration shares (older registries).
        shared = set(getattr(device, "config_entries", ())) - {entry.entry_id}
        if device.id != router_id and not shared and not (
            er.async_entries_for_device(ent_reg, device.id, include_disabled_entities=True)
        ):
            dev_reg.async_remove_device(device.id)


def _generic_value(key: str, group: str) -> tuple[str, str] | None:
    """(endpoint, path) of a generic sensor key ``g_<group>_<endpoint>:<path>``."""
    rest = key.removeprefix(f"g_{group}_")
    if rest == key or ":" not in rest:
        return None
    endpoint, path = rest.split(":", 1)
    return endpoint, path


@callback
def _remove_switched_off_entities(
    hass: HomeAssistant, entry: RutosConfigEntry, coordinator: RutosCoordinator
) -> None:
    """Drop entities of groups switched off in the options, extra values whose
    group has "all values" off, and emptied modem sub-devices."""
    off = set(GROUPS) - coordinator.enabled_groups()
    ent_reg = er.async_get(hass)
    prefix = f"{entry.unique_id or entry.entry_id}_"
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if not ent.unique_id.startswith(prefix):
            continue
        key = ent.unique_id.removeprefix(prefix)
        if key.startswith("custom_"):
            # Custom value whose subentry was deleted.
            if key.removeprefix("custom_") not in entry.subentries:
                ent_reg.async_remove(ent.entity_id)
            continue
        if (setting := setting_group(key)) and (
            coordinator.group_status.get(setting) not in SELECTABLE
        ):
            # Setting of a feature the router can no longer deliver.
            ent_reg.async_remove(ent.entity_id)
            continue
        group = entity_group(key)
        if key.startswith("g_") and group is None:
            # Generic sensor of a feature that no longer exists.
            ent_reg.async_remove(ent.entity_id)
            continue
        # Device trackers belong to both presence groups.
        if key.startswith("client_") and GROUP_CLIENTS_WIRED not in off:
            continue
        if group in off:
            ent_reg.async_remove(ent.entity_id)
            continue
        value = _generic_value(key, group) if group else None
        if value and not coordinator.wants_value(GROUPS_BY_KEY[group], *value):
            ent_reg.async_remove(ent.entity_id)
    if GROUP_MOBILE in off:
        dev_reg = dr.async_get(hass)
        modem_prefix = f"{prefix}modem_"
        for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
            if any(i[1].startswith(modem_prefix) for i in device.identifiers):
                dev_reg.async_remove_device(device.id)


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
    """Repairs entry when a group the user selected cannot be read."""
    issue_id = f"group_unavailable_{entry.entry_id}"
    selected = coordinator.enabled_groups()
    blocked = {
        status: sorted(g for g in selected if coordinator.group_status.get(g) == status)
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


async def async_remove_entry(hass: HomeAssistant, entry: RutosConfigEntry) -> None:
    """Delete the stored group status and last answers."""
    for name in ("groups", "values"):
        await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.{name}").async_remove()


async def _async_reload_on_options(hass: HomeAssistant, entry: RutosConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: RutosConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.api.async_logout()
    return unloaded
