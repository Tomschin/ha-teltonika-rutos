"""Device trackers: router position (GNSS) and devices in its network."""

from __future__ import annotations

from typing import Any

from homeassistant.components.device_tracker import (
    ScannerEntity,
    SourceType,
    TrackerEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import RutosConfigEntry
from .catalog import (
    DEVICE_WIFI,
    DEVICE_WIRED,
    GROUP_CLIENTS,
    GROUP_CLIENTS_WIRED,
    selected_areas,
)
from .coordinator import RutosCoordinator
from .entity import RutosEntity, by_area, device_info, subentry_id, topic_device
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
            # Whole metres: less state churn from jitter.
            return round(gps.accuracy * HDOP_TO_METERS)
        return 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Raw GNSS details."""
        gps = self.coordinator.data.gps
        if not gps:
            return {}
        # Rounded, and without the fix time: an attribute that changes on every
        # poll would write a new state (and a database row) each time.
        return {
            "altitude": round(gps.altitude, -1) if gps.altitude is not None else None,
            "speed": round(gps.speed) if gps.speed is not None else None,
            "course": round(gps.course) if gps.course is not None else None,
            "satellites": gps.satellites,
        }


CLIENT_KEY = "client_"


class RutosClientTracker(CoordinatorEntity[RutosCoordinator], ScannerEntity):
    """Home/away of one device: associated with the router's Wi-Fi, or found
    on the cable by the router's LAN scan.

    The user consented when adding the feature, so every device starts
    enabled. It is named after the same device in another integration if there
    is one (e.g. a Shelly), else after its DHCP host name.
    """

    _attr_has_entity_name = True

    @property
    def entity_registry_enabled_default(self) -> bool:
        """Enabled: the user agreed to tracking (ScannerEntity
        would disable devices unknown to Home Assistant)."""
        return True

    def __init__(self, coordinator: RutosCoordinator, mac: str) -> None:
        super().__init__(coordinator)
        self._mac = mac
        base = coordinator.config_entry.unique_id or coordinator.config_entry.entry_id
        self._attr_unique_id = f"{base}_{CLIENT_KEY}{mac.replace(':', '')}"
        self.area = self._current_area()

    @property
    def unique_id(self) -> str | None:
        """Per router, so two routers can track the same device."""
        return self._attr_unique_id

    def _device_name(self) -> str:
        """Best name: the device as another integration knows it, else DHCP."""
        connection = (CONNECTION_NETWORK_MAC, self._mac)
        entry_id = self.coordinator.config_entry.entry_id
        for device in dr.async_get(self.hass).async_get_devices(connections={connection}):
            if getattr(device, "config_entry_id", None) != entry_id and (
                device.name_by_user or device.name
            ):
                return device.name_by_user or device.name
        client = self._current
        return (client.hostname if client else None) or self._mac.upper()

    async def async_prepare_to_add_to_hass(self) -> None:
        """On the device "Wi-Fi devices" or "Wired devices" (how it was
        connected when Home Assistant started), named after the device."""
        self._attr_device_info = device_info(self.coordinator, self.area)
        self._attr_name = self._device_name()
        await super().async_prepare_to_add_to_hass()

    def _current_area(self) -> str:
        """Feature the tracker belongs to: how it is connected, or the other
        presence feature if that one was not added."""
        wanted, other = (
            (DEVICE_WIRED, DEVICE_WIFI) if self._is_wired() else (DEVICE_WIFI, DEVICE_WIRED)
        )
        areas = selected_areas(self.coordinator.config_entry)
        return other if wanted not in areas and other in areas else wanted

    def _is_wired(self) -> bool:
        """On the cable? Devices ever seen on the router's Wi-Fi never are (the
        LAN scan lists them too)."""
        coordinator = self.coordinator
        if self._mac in coordinator.wifi_macs:
            return False
        client = self._current
        if client and client.connected:
            return client.wired and not client.wifi
        return self._mac in coordinator.wired_macs

    @callback
    def _handle_coordinator_update(self) -> None:
        """Move the tracker to the Wi-Fi / Wired device when that changed."""
        topic = self._current_area()
        registry = er.async_get(self.hass)
        entry = registry.async_get(self.entity_id) if self.entity_id else None
        if entry is not None:
            # The feature's device exists once an entity was put on it.
            device_id = topic_device(self.hass, self.coordinator, topic)
            sid = subentry_id(self.coordinator.config_entry, topic)
            if device_id is not None and sid is not None and entry.device_id != device_id:
                registry.async_update_entity(
                    self.entity_id, device_id=device_id, config_subentry_id=sid
                )
        super()._handle_coordinator_update()

    @property
    def _current(self) -> Client | None:
        return (self.coordinator.data.clients or {}).get(self._mac)

    @property
    def is_connected(self) -> bool | None:
        """In the network right now? None (unknown) for a wired device while
        the LAN scan has no recent result."""
        if self.coordinator.data.clients is None:
            # Not read yet (start from the stored values) or read failed.
            return None
        client = self._current
        if client and client.connected:
            return True
        if self._mac in self.coordinator.wired_macs and self.coordinator.data.wired_fresh is False:
            return None
        return False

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
        """How it is connected: Wi-Fi band and signal, or the LAN port."""
        client = self._current
        if not client or not client.connected:
            return {}
        if client.wifi:
            return {
                "connection": "wifi",
                "network": client.network,
                "ssid": client.ssid,
                "band": client.band,
                "signal_strength": client.signal,
            }
        return {"connection": "wired", "network": client.network, "port": client.port}

    @property
    def icon(self) -> str:
        """Wi-Fi or cable, as last seen; crossed out while away."""
        connected = self.is_connected
        if self._is_wired():
            if connected is None:
                return "mdi:lan-pending"
            return "mdi:lan-connect" if connected else "mdi:lan-disconnect"
        return "mdi:wifi" if connected else "mdi:wifi-off"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """GPS tracker if the router has GNSS; one tracker per device in its network."""
    async_add_entities = by_area(entry, async_add_entities)
    coordinator = entry.runtime_data.coordinator
    if coordinator.data.gps is not None:
        async_add_entities([RutosGpsTracker(coordinator)])

    if not {GROUP_CLIENTS, GROUP_CLIENTS_WIRED} & {g.key for g in coordinator.active_groups()}:
        return
    # Devices seen before (also while they are away), then new ones as they come.
    prefix = f"{entry.unique_id or entry.entry_id}_{CLIENT_KEY}"
    known: set[str] = set()
    registry = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
        if ent.domain == "device_tracker" and ent.unique_id.startswith(prefix):
            # Older versions created trackers disabled; the consent in the
            # options is enough. Trackers the user disabled stay disabled.
            if ent.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
                registry.async_update_entity(ent.entity_id, disabled_by=None)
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
