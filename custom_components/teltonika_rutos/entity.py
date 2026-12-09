"""Base entities for Teltonika RutOS."""

from __future__ import annotations

from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .catalog import DEVICE_FIRMWARE, entity_device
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


def device_info(coordinator: RutosCoordinator, topic: str | None) -> DeviceInfo:
    """The router, or one of its topic sub-devices (named in strings.json,
    device.<topic>), reached through the router."""
    if topic is None:
        return router_device_info(coordinator)
    entry = coordinator.config_entry
    base = entry.unique_id or entry.entry_id
    info = DeviceInfo(
        identifiers={(DOMAIN, topic_device_id(base, topic))},
        manufacturer=MANUFACTURER,
        model=coordinator.data.device.model,
        translation_key=topic,
        translation_placeholders={"router": entry.title},
    )
    router_id = entry.runtime_data.router_device_id
    if router_id:
        info["via_device_id"] = router_id
    return info


class RutosEntity(CoordinatorEntity[RutosCoordinator]):
    """Entity of the router, on the sub-device of its topic."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RutosCoordinator, key: str) -> None:
        super().__init__(coordinator)
        base = coordinator.config_entry.unique_id or coordinator.config_entry.entry_id
        self._attr_unique_id = f"{base}_{key}"
        self._attr_device_info = device_info(coordinator, entity_device(key))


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
