"""Base entities for Teltonika RutOS."""

from __future__ import annotations

from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import RutosCoordinator
from .parse import Modem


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


class RutosEntity(CoordinatorEntity[RutosCoordinator]):
    """Entity attached to the router device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RutosCoordinator, key: str) -> None:
        super().__init__(coordinator)
        base = coordinator.config_entry.unique_id or coordinator.config_entry.entry_id
        self._attr_unique_id = f"{base}_{key}"
        self._attr_device_info = router_device_info(coordinator)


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
