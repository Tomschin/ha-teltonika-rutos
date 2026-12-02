"""GPS device tracker for Teltonika RutOS."""

from __future__ import annotations

from typing import Any

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RutosConfigEntry
from .coordinator import RutosCoordinator
from .entity import RutosEntity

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


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the tracker if the device has GPS."""
    coordinator = entry.runtime_data.coordinator
    if coordinator.data.gps is not None:
        async_add_entities([RutosGpsTracker(coordinator)])
