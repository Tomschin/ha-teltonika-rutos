"""Switches for Teltonika RutOS: internet connections, SIM switching, FOTA."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import slugify

from . import RutosConfigEntry
from .catalog import (
    CONF_FIRMWARE_ROUTER,
    DEVICE_FIRMWARE,
    EP_INTERFACES_CONFIG,
    EP_IO_CHANGE_STATE,
    EP_SIM_SWITCH_CONFIG,
    FIRMWARE_GROUPS,
    GROUP_GNSS,
    GROUP_IO,
    GROUP_SIM_SWITCH,
    GROUP_WAN_CONTROL,
    SELECTABLE,
    Group,
    enabled_groups,
    option_section,
    with_flag,
    with_group,
)
from .const import CONF_ALL_VALUES_PREFIX, CONF_HOME_FOLLOWS_GPS, DOMAIN
from .control import async_put
from .coordinator import FirmwareCoordinator, RutosCoordinator
from .entity import RutosEntity, RutosFotaEntity
from .parse import IoPin, WanLink, sim_label
from .settings import (
    RutosSettingEntity,
    alone_on_device,
    async_feature_names,
    setting_groups,
)

PARALLEL_UPDATES = 1

ICONS = {"mobile": "mdi:sim", "wifi": "mdi:wifi-arrow-up-down", "wired": "mdi:ethernet"}


class RutosWanSwitch(RutosEntity, SwitchEntity):
    """One internet connection (interface ``enabled``)."""

    _attr_translation_key = "wan_link"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: RutosCoordinator, link: WanLink) -> None:
        super().__init__(coordinator, f"wanctl_{link.id}")
        self._link_id = link.id
        self._attr_translation_placeholders = {"name": link.label}
        self._attr_icon = ICONS.get(link.kind)

    @property
    def link(self) -> WanLink | None:
        links = self.coordinator.data.wan_links or []
        return next((link for link in links if link.id == self._link_id), None)

    @property
    def available(self) -> bool:
        return super().available and self.link is not None

    @property
    def is_on(self) -> bool | None:
        return self.link.enabled if self.link else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        link = self.link
        if link is None:
            return None
        links = self.coordinator.data.wan_links or []
        return {"interface": link.id, "priority": links.index(link) + 1}

    async def _set(self, on: bool) -> None:
        await async_put(
            self.coordinator,
            f"{EP_INTERFACES_CONFIG}/{self._link_id}",
            {"enabled": "1" if on else "0"},
        )
        await self.coordinator.async_reread_group(GROUP_WAN_CONTROL)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)


class RutosSimSwitchingSwitch(RutosEntity, SwitchEntity):
    """Automatic SIM switching for one SIM (Network > Mobile > SIM switch)."""

    _attr_translation_key = "sim_switching"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:sim-alert"

    def __init__(self, coordinator: RutosCoordinator, section: dict[str, Any]) -> None:
        self._section_id = str(section["id"])
        super().__init__(coordinator, f"sim_switching_{self._section_id}")
        self._attr_translation_placeholders = {"name": sim_label(section)}

    @property
    def section(self) -> dict[str, Any] | None:
        data = self.coordinator.data.raw.get(EP_SIM_SWITCH_CONFIG)
        return next(
            (
                s
                for s in data or []
                if isinstance(s, dict) and str(s.get("id")) == self._section_id
            ),
            None,
        )

    @property
    def available(self) -> bool:
        return super().available and self.section is not None

    @property
    def is_on(self) -> bool | None:
        section = self.section
        return str(section.get("enabled")) == "1" if section else None

    async def _set(self, on: bool) -> None:
        await async_put(
            self.coordinator,
            f"{EP_SIM_SWITCH_CONFIG}/{self._section_id}",
            {"enabled": "1" if on else "0"},
        )
        await self.coordinator.async_reread_group(GROUP_SIM_SWITCH)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)


class RutosFotaSwitch(RutosFotaEntity, SwitchEntity):
    """FOTA on/off in the router (e.g. off on a slow connection)."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, firmware: FirmwareCoordinator, router: RutosCoordinator) -> None:
        super().__init__(firmware, router, "enabled")

    @property
    def is_on(self) -> bool | None:
        return self.fota.enabled if self.fota else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_write("enabled", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_write("enabled", False)


class RutosIoSwitch(RutosEntity, SwitchEntity):
    """One digital output (Services > Input/Output), named as in the router."""

    def __init__(self, coordinator: RutosCoordinator, pin_id: str) -> None:
        super().__init__(coordinator, f"io_{pin_id}")
        self.pin_id = pin_id

    @property
    def pin(self) -> IoPin | None:
        return self.coordinator.data.io.get(self.pin_id)

    @property
    def name(self) -> str:
        """Output name as set in the router (custom name, else "Output")."""
        return self.pin.name if self.pin else self.pin_id

    @property
    def available(self) -> bool:
        return super().available and self.pin is not None

    @property
    def is_on(self) -> bool | None:
        return self.pin.state if self.pin else None

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        pin = self.pin
        if pin is None:
            return {}
        return {"pin": pin.id, "router_state": pin.state_text}

    async def _set(self, on: bool) -> None:
        await async_put(
            self.coordinator,
            EP_IO_CHANGE_STATE.format(pin=self.pin_id),
            {"value": "1" if on else "0"},
            denied_key="action_permission_denied",
            method="POST",
        )
        await self.coordinator.async_reread_group(GROUP_IO)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)


class RutosHomeFollowSwitch(RutosEntity, SwitchEntity):
    """Option "Move Home Assistant's home location with the router", also on
    the GPS device page. Switching reloads the integration (like the options)."""

    _attr_translation_key = "home_follows_gps"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: RutosCoordinator) -> None:
        super().__init__(coordinator, "gps_home_follows")

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.config_entry.options.get(CONF_HOME_FOLLOWS_GPS))

    def _set(self, on: bool) -> None:
        entry = self.coordinator.config_entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_HOME_FOLLOWS_GPS: on}
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._set(False)


class RutosFeatureSwitch(RutosSettingEntity, SwitchEntity):
    """Feature on/off. Off removes its entities; its read speed is kept."""

    def __init__(self, coordinator: RutosCoordinator, group: Group, name: str) -> None:
        super().__init__(coordinator, f"set_{group.key}_on", option_section(group.key), name)
        self._feature = group
        self._name = name
        self._attr_translation_key = "feature"

    @property
    def is_on(self) -> bool:
        return self._feature.key in enabled_groups(self._options)

    async def async_turn_on(self, **kwargs: Any) -> None:
        if self._feature.personal:
            # Devices of other people: only after consent (Settings -> Repairs).
            self._ask_consent(self._feature, self._name)
            return
        self._save(with_group(self._options, self._feature.key, True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._save(with_group(self._options, self._feature.key, False))


class RutosAllValuesSwitch(RutosSettingEntity, SwitchEntity):
    """Sensors for every value of a feature (new ones start disabled)."""

    def __init__(
        self, coordinator: RutosCoordinator, group: Group, name: str, alone: bool
    ) -> None:
        super().__init__(
            coordinator, f"set_{group.key}_all", option_section(group.key), "" if alone else name
        )
        self._id_suffix = name if alone else None
        self._option = f"{CONF_ALL_VALUES_PREFIX}{group.key}"
        self._attr_translation_key = "all_values" if alone else "all_values_of"

    @property
    def is_on(self) -> bool:
        return bool(self._options.get(self._option))

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._save(with_flag(self._options, self._option, True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._save(with_flag(self._options, self._option, False))


class RutosFirmwareCheckSwitch(RutosSettingEntity, SwitchEntity):
    """What the update check looks for: router firmware, modem firmware,
    packages. Greyed out while FOTA is off in the router (nothing is looked for)."""

    def __init__(
        self, coordinator: RutosCoordinator, firmware: FirmwareCoordinator, what: str
    ) -> None:
        super().__init__(coordinator, f"set_check_{what}", DEVICE_FIRMWARE)
        self._firmware = firmware
        self._what = what
        self._attr_translation_key = f"check_{what}"

    @property
    def available(self) -> bool:
        data = self._firmware.data
        return not (data and data.fota and data.fota.enabled is False)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._firmware.async_add_listener(self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        if self._what == "router":
            return bool(self._options.get(CONF_FIRMWARE_ROUTER, True))
        return self._what in enabled_groups(self._options)

    def _set(self, on: bool) -> None:
        if self._what == "router":
            # Stored also when on: True is the default, so keep it explicit.
            self._save({**self._options, CONF_FIRMWARE_ROUTER: on})
        else:
            self._save(with_group(self._options, self._what, on))

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._set(False)


@callback
def _rename_esim_entities(
    hass: HomeAssistant, entry: RutosConfigEntry, links: list[WanLink]
) -> None:
    """Up to 0.1.1b28 an eSIM was named after its slot ("SIM 3"); now "eSIM 1".
    Entity ids still made from the old name follow."""
    ent_reg = er.async_get(hass)
    base = entry.unique_id or entry.entry_id
    for link in links:
        if not link.sim or not link.label.startswith("eSIM "):
            continue
        entity_id = ent_reg.async_get_entity_id("switch", DOMAIN, f"{base}_wanctl_{link.id}")
        old = f"_sim_{link.sim}"
        if not entity_id or not entity_id.endswith(old):
            continue
        new = entity_id.removesuffix(old) + "_" + slugify(link.label)
        if not ent_reg.async_get(new):
            ent_reg.async_update_entity(entity_id, new_entity_id=new)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one switch per internet connection; add new ones as they appear."""
    coordinator = entry.runtime_data.coordinator
    firmware = entry.runtime_data.firmware
    async_add_entities([RutosFotaSwitch(firmware, coordinator)])
    # Settings on the device pages.
    names = await async_feature_names(hass)
    settings: list[SwitchEntity] = [RutosFirmwareCheckSwitch(coordinator, firmware, "router")]
    settings.extend(
        RutosFirmwareCheckSwitch(coordinator, firmware, key)
        for key in FIRMWARE_GROUPS
        if coordinator.group_status.get(key) in SELECTABLE
    )
    for group in setting_groups(coordinator):
        name = names.get(group.key, group.key)
        settings.append(RutosFeatureSwitch(coordinator, group, name))
        if group.offers_all_values:
            alone = alone_on_device(coordinator, group)
            settings.append(RutosAllValuesSwitch(coordinator, group, name, alone))
    async_add_entities(settings)
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = [
            link
            for link in coordinator.data.wan_links or []
            if link.id not in known
        ]
        known.update(link.id for link in new)
        if new:
            async_add_entities(RutosWanSwitch(coordinator, link) for link in new)

    _rename_esim_entities(hass, entry, coordinator.data.wan_links or [])
    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))
    if GROUP_GNSS in {g.key for g in coordinator.active_groups()} and coordinator.data.gps:
        async_add_entities([RutosHomeFollowSwitch(coordinator)])
    async_add_entities(
        RutosIoSwitch(coordinator, pin_id)
        for pin_id, pin in (coordinator.data.io or {}).items()
        if pin.direction == "out"
    )
    if GROUP_SIM_SWITCH in {g.key for g in coordinator.active_groups()}:
        sections = coordinator.data.raw.get(EP_SIM_SWITCH_CONFIG)
        async_add_entities(
            RutosSimSwitchingSwitch(coordinator, s)
            for s in sections or []
            if isinstance(s, dict) and s.get("id")
        )
