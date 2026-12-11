"""Base entities for Teltonika RutOS."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    ChildDeviceInfo,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .catalog import DEVICE_FIRMWARE, Group, entity_device, entity_group
from .const import DOMAIN, EP_FOTA_CONFIG, MANUFACTURER
from .coordinator import FirmwareCoordinator, RutosCoordinator
from .parse import FotaConfig, Modem


def router_device_info(coordinator: RutosCoordinator) -> DeviceInfo:
    """Device registry entry of the router itself."""
    entry = coordinator.config_entry
    dev = coordinator.data.device
    info = DeviceInfo(
        identifiers={(DOMAIN, entry.unique_id or entry.entry_id)},
        manufacturer=MANUFACTURER,
        model=dev.model,
        name=entry.title,
        sw_version=dev.firmware,
        hw_version=dev.hw_version,
        serial_number=dev.serial,
        configuration_url=f"{coordinator.api.scheme}://{entry.data['host']}",
    )
    if dev.mac:
        info["connections"] = {(CONNECTION_NETWORK_MAC, format_mac(dev.mac))}
    return info


def topic_device_id(base: str, topic: str) -> str:
    """Identifier of a topic sub-device (Mobile, Internet, ...)."""
    return f"{base}_topic_{topic}"


def topic_device(hass: HomeAssistant, coordinator: RutosCoordinator, topic: str) -> str | None:
    """Device registry id of a topic sub-device, if it exists yet."""
    entry = coordinator.config_entry
    wanted = (DOMAIN, topic_device_id(entry.unique_id or entry.entry_id, topic))
    registry = dr.async_get(hass)
    for device in (
        *dr.async_child_entries_for_config_entry(registry, entry.entry_id),
        *dr.async_entries_for_config_entry(registry, entry.entry_id),
    ):
        if wanted in device.identifiers:
            return device.id
    return None


def device_info(
    coordinator: RutosCoordinator, topic: str | None
) -> DeviceInfo | ChildDeviceInfo:
    """The router, or one of its topics (Mobile, Internet, ...): a child device
    of the router, shown below it as a tree (names in strings.json, device.<topic>)."""
    entry = coordinator.config_entry
    router_id = entry.runtime_data.router_device_id
    if topic is None or not router_id:
        return router_device_info(coordinator)
    base = entry.unique_id or entry.entry_id
    return ChildDeviceInfo(
        identifiers={(DOMAIN, topic_device_id(base, topic))},
        parent_device_id=router_id,
        translation_key=topic,
    )


def suggest_entity_id(entity: Entity, coordinator: RutosCoordinator) -> None:
    """Entity id of a new entity: <router device name>_<entity name>, e.g.
    switch.muc_rut_output, whatever child device it is on. (Home Assistant
    would build it from the child device: switch.i_o_output.) Entities that
    are already registered keep their id."""
    if entity.entity_id is not None or entity.unique_id is None:
        return
    domain = entity.platform.domain
    if er.async_get(entity.hass).async_get_entity_id(domain, DOMAIN, entity.unique_id):
        return
    router_id = coordinator.config_entry.runtime_data.router_device_id
    router = dr.async_get(entity.hass).async_get(router_id) if router_id else None
    name = entity.name
    if router is None or not isinstance(name, str) or not name:
        return
    # Settings named without their feature ("Read speed" on a device with one
    # feature) still get it in the id: select.muc_rut_read_speed_wired_devices.
    if suffix := getattr(entity, "_id_suffix", None):
        name = f"{name} {suffix}"
    entity.entity_id = f"{domain}.{slugify(f'{router.name_by_user or router.name} {name}')}"


class RutosEntity(CoordinatorEntity[RutosCoordinator]):
    """Entity of the router, on the sub-device of its topic."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RutosCoordinator, key: str) -> None:
        super().__init__(coordinator)
        base = coordinator.config_entry.unique_id or coordinator.config_entry.entry_id
        self._attr_unique_id = f"{base}_{key}"
        self._attr_device_info = device_info(coordinator, entity_device(key))
        self._group = entity_group(key)

    async def async_prepare_to_add_to_hass(self) -> None:
        await super().async_prepare_to_add_to_hass()
        suggest_entity_id(self, self.coordinator)
        self._enable_if_default()

    def _enable_if_default(self) -> None:
        """A value that is now on by default but was registered disabled by
        an older version (e.g. via "Sensors for all values"): switch it on.
        Entities the user disabled stay disabled."""
        if not self.entity_registry_enabled_default or self.unique_id is None:
            return
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(self.platform.domain, DOMAIN, self.unique_id)
        entry = registry.async_get(entity_id) if entity_id else None
        if entry and entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(entry.entity_id, disabled_by=None)

    async def async_update(self) -> None:
        """Action homeassistant.update_entity: read this entity's feature from
        the router right now; its next regular read is one interval later."""
        if self._group:
            await self.coordinator.async_reread_group(self._group)
        else:
            await super().async_update()


class RutosModemEntity(RutosEntity):
    """Entity of one cellular modem.

    Routers with a single modem keep all modem entities on the router device.
    Multi-modem routers (e.g. RUTX50 with two modems, RUTM) get one sub-device
    per modem so entity names stay short and unambiguous.
    """

    def __init__(self, coordinator: RutosCoordinator, modem_id: str, key: str) -> None:
        super().__init__(coordinator, f"modem_{modem_id}_{key}")
        self.modem_id = modem_id
        if len(coordinator.data.modems) > 1:
            entry = coordinator.config_entry
            base = entry.unique_id or entry.entry_id
            modem = coordinator.data.modems[modem_id]
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, f"{base}_modem_{modem_id}")},
                manufacturer=MANUFACTURER,
                model=modem.get("model"),
                sw_version=modem.get("firmware"),
                name=f"{entry.title} Modem {modem_id}",
            )
            router_id = entry.runtime_data.router_device_id
            if router_id:
                self._attr_device_info["via_device_id"] = router_id

    @property
    def modem(self) -> Modem | None:
        """Current data of this modem."""
        return self.coordinator.data.modems.get(self.modem_id)

    @property
    def available(self) -> bool:
        """Modem still reported?"""
        return super().available and self.modem is not None


class RutosFotaEntity(CoordinatorEntity[FirmwareCoordinator]):
    """One of the router's FOTA settings (System > Firmware > FOTA Settings),
    read with the firmware check; on the Firmware sub-device."""

    _attr_has_entity_name = True

    def __init__(
        self, firmware: FirmwareCoordinator, router: RutosCoordinator, key: str
    ) -> None:
        super().__init__(firmware)
        base = firmware.config_entry.unique_id or firmware.config_entry.entry_id
        self._attr_unique_id = f"{base}_fota_{key}"
        self._attr_translation_key = f"fota_{key}"
        self._attr_device_info = device_info(router, DEVICE_FIRMWARE)
        self._router = router

    async def async_prepare_to_add_to_hass(self) -> None:
        await super().async_prepare_to_add_to_hass()
        suggest_entity_id(self, self._router)

    @property
    def fota(self) -> FotaConfig | None:
        return self.coordinator.data.fota if self.coordinator.data else None

    @property
    def available(self) -> bool:
        return super().available and self.fota is not None

    async def _async_write(self, field: str, value: bool) -> None:
        """Change one setting on the router (needs write access to System >
        Firmware), then read the settings again."""
        from .control import async_put

        fota = self.fota
        section = fota.section if fota else "general"
        await async_put(
            self.coordinator,
            f"{EP_FOTA_CONFIG}/{section}",
            {field: "1" if value else "0"},
            denied_key="firmware_permission_denied",
        )
        await self.coordinator.async_request_refresh()


def new_generic_values(
    coordinator: RutosCoordinator,
    known: set[tuple[str, str, str]],
    binary: bool,
) -> list[tuple[Group, str, str]]:
    """Values of generic groups not yet known: yes/no values for the binary
    sensor platform (binary=True), the others for the sensor platform."""
    found: list[tuple[Group, str, str]] = []
    for group in coordinator.active_groups():
        if not group.generic:
            continue
        for endpoint in group.endpoints:
            for path, value in coordinator.data.flat.get(endpoint, {}).items():
                key = (group.key, endpoint, path)
                if key in known or not coordinator.wants_value(group, endpoint, path):
                    continue
                if group.is_bool(endpoint, path, value) != binary:
                    continue
                known.add(key)
                found.append((group, endpoint, path))
    return found
