"""Option: move Home Assistant's home location with the router's GPS position.

For routers in vehicles (vans, boats): the home zone follows the router, so
"home" means "at the vehicle". Off by default.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util.location import distance

from .const import DOMAIN, LOGGER

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import RutosConfigEntry
    from .coordinator import RutosCoordinator

# Move only for a real change of place, not for GPS jitter: while driving
# only for a clear move; when parked also to correct a rough first fix (a good
# fix is accurate to a few metres).
MIN_DISTANCE = 100  # metres
MIN_DISTANCE_PARKED = 20  # metres
# While driving: at most this often (each move is written to disk).
MIN_INTERVAL_MOVING = 600  # seconds
# Below this speed the vehicle counts as parked: move right away.
PARKED_SPEED = 5  # km/h


def async_setup_home_follow(
    hass: HomeAssistant, entry: RutosConfigEntry, coordinator: RutosCoordinator
) -> None:
    """Listen to the coordinator and move the home location when needed."""
    last_move = 0.0
    issue_id = f"home_zone_override_{entry.entry_id}"

    @callback
    def check() -> None:
        nonlocal last_move
        gps = coordinator.data.gps if coordinator.data else None
        if gps is None or not gps.valid:
            return
        moved = distance(
            hass.config.latitude, hass.config.longitude, gps.latitude, gps.longitude
        )
        parked = gps.speed is None or gps.speed < PARKED_SPEED
        if moved is None or moved < (MIN_DISTANCE_PARKED if parked else MIN_DISTANCE):
            return
        now = time.monotonic()
        if not parked and now - last_move < MIN_INTERVAL_MOVING:
            return
        last_move = now
        LOGGER.debug("Moving the home location by %.0f m", moved)
        data = {"latitude": gps.latitude, "longitude": gps.longitude}
        if gps.altitude is not None:
            # The service wants whole metres.
            data["elevation"] = round(gps.altitude)
        hass.async_create_task(_async_move(hass, entry, data, issue_id))

    entry.async_on_unload(coordinator.async_add_listener(check))
    check()


async def _async_move(
    hass: HomeAssistant, entry: RutosConfigEntry, data: dict, issue_id: str
) -> None:
    await hass.services.async_call("homeassistant", "set_location", data, blocking=True)
    # A zone named "Home" from the zone editor or YAML replaces zone.home;
    # it does not follow the home location.
    zone = hass.states.get("zone.home")
    off = None
    if zone is not None:
        off = distance(
            data["latitude"],
            data["longitude"],
            zone.attributes.get("latitude"),
            zone.attributes.get("longitude"),
        )
    if off is not None and off > MIN_DISTANCE:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="home_zone_override",
            translation_placeholders={"router": entry.title},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
