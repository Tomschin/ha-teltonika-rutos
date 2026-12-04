"""Device trackers: router position (GNSS) and devices in its network."""

from __future__ import annotations

from typing import Any

from homeassistant.components.device_tracker import (
    ScannerEntity,
    SourceType,
    TrackerEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import RutosConfigEntry
from .catalog import GROUP_CLIENTS
from .coordinator import RutosCoordinator
from .entity import RutosEntity
from .parse import Client

PARALLEL_UPDATES = 0

# HDOP -> rough metres; RutOS reports "accuracy" as HDOP on most models.
HDOP_TO_METERS = 5


class RutosGpsTracker(RutosEntity, TrackerEntity):
    """Router position from its GNSS receiver."""

    _attr_translation_key = "location"

    def __init__(self, coordinator: RutosCoordinator) -> None:
        super().__init__(coordinator, "gps")

    @property
    def source_type(self) -> SourceType:
        """GPS."""
        return SourceType.GPS

    @property
    def latitude(self) -> float | None:
        """Latitude (None without fix)."""
        gps = self.coordinator.data.gps
        return gps.latitude if gps and gps.valid else None

    @property
    def longitude(self) -> float | None:
        """Longitude (None without fix)."""
        gps = self.coordinator.data.gps
        return gps.longitude if gps and gps.valid else None

    @property
    def location_accuracy(self) -> float:
        """Approximate accuracy in metres."""
        gps = self.coordinator.data.gps
        if gps and gps.accuracy is not None:
            return round(gps.accuracy * HDOP_TO_METERS, 1)
        return 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Raw GNSS details."""
        gps = self.coordinator.data.gps
        if not gps:
            return {}
        return {
            "altitude": gps.altitude,
            "speed": gps.speed,
            "course": gps.course,
            "satellites": gps.satellites,
            "fix_time": gps.timestamp,
        }


CLIENT_KEY = "client_"


class RutosClientTracker(CoordinatorEntity[RutosCoordinator], ScannerEntity):
    """Home/away of one device, by its Wi-Fi association with the router.

    Like other router integrations, new devices start disabled; the user
    enables the ones worth tracking.
    """

    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: RutosCoordinator, mac: str) -> None:
        super().__init__(coordinator)
        self._mac = mac
        base = coordinator.config_entry.unique_id or coordinator.config_entry.entry_id
        self._attr_unique_id = f"{base}_{CLIENT_KEY}{mac.replace(':', '')}"
        self._client_name = f"{coordinator.config_entry.title} {mac}"
        if client := self._current:
            self._client_name = client.hostname or self._client_name

    @property
    def unique_id(self) -> str | None:
        """Per router, so two routers can track the same device."""
        return self._attr_unique_id

    @property
    def entity_registry_enabled_default(self) -> bool:
        """New devices start disabled."""
        return False

    @property
    def _current(self) -> Client | None:
        return (self.coordinator.data.clients or {}).get(self._mac)

    @property
    def name(self) -> str:
        """Host name the device sent (DHCP), else the MAC address."""
        return self._client_name

    @property
    def is_connected(self) -> bool:
        """Associated with the router's Wi-Fi right now?"""
        client = self._current
        return bool(client and client.connected)

    @property
    def mac_address(self) -> str:
        """MAC address of the device."""
        return self._mac

    @property
    def hostname(self) -> str | None:
        """Host name from DHCP."""
        client = self._current
        return client.hostname if client else None

    @property
    def ip_address(self) -> str | None:
        """IPv4 address from DHCP."""
        client = self._current
        return client.ip if client else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Wi-Fi band and signal while connected."""
        client = self._current
        if not client or not client.connected:
            return {}
        return {"band": client.band, "signal_strength": client.signal}

    @callback
    def _handle_coordinator_update(self) -> None:
        if (client := self._current) and client.hostname:
            self._client_name = client.hostname
        super()._handle_coordinator_update()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """GPS tracker if the router has GNSS; one tracker per device in its network."""
    coordinator = entry.runtime_data.coordinator
    if coordinator.data.gps is not None:
        async_add_entities([RutosGpsTracker(coordinator)])

    if GROUP_CLIENTS not in {g.key for g in coordinator.active_groups()}:
        return
    # Devices seen before (also while they are away), then new ones as they come.
    prefix = f"{entry.unique_id or entry.entry_id}_{CLIENT_KEY}"
    known: set[str] = set()
    for ent in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if ent.domain == "device_tracker" and ent.unique_id.startswith(prefix):
            raw = ent.unique_id.removeprefix(prefix)
            if len(raw) == 12:
                known.add(":".join(raw[i : i + 2] for i in range(0, 12, 2)))

    @callback
    def add_new() -> None:
        new = [
            mac
            for mac, client in (coordinator.data.clients or {}).items()
            if client.connected and mac not in known
        ]
        known.update(new)
        if new:
            async_add_entities(RutosClientTracker(coordinator, mac) for mac in new)

    async_add_entities(RutosClientTracker(coordinator, mac) for mac in sorted(known))
    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))
