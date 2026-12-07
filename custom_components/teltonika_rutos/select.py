"""Selects for Teltonika RutOS: which internet connection is used first."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RutosConfigEntry
from .catalog import EP_FAILOVER_MEMBERS, EP_INTERFACES_CONFIG, GROUP_WAN_CONTROL
from .const import DOMAIN, FIRMWARE_CHANNELS
from .control import async_put
from .coordinator import FirmwareCoordinator, RutosCoordinator
from .entity import RutosEntity, RutosFotaEntity
from .parse import primary_link, reorder_metrics, to_float

PARALLEL_UPDATES = 1


class RutosPrimaryWanSelect(RutosEntity, SelectEntity):
    """Connection used first; the others follow in their current order.

    Sets the interface metrics (used while failover is off) and the metrics of
    the active failover policy's members (used while failover is on).
    """

    _attr_translation_key = "primary_wan"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:swap-vertical"

    def __init__(self, coordinator: RutosCoordinator) -> None:
        super().__init__(coordinator, "wanctl_primary")

    @property
    def available(self) -> bool:
        return super().available and bool(self.coordinator.data.wan_links)

    @property
    def options(self) -> list[str]:
        return [link.label for link in self.coordinator.data.wan_links or []]

    @property
    def current_option(self) -> str | None:
        link = primary_link(self.coordinator.data.wan_links or [])
        return link.label if link else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        links = self.coordinator.data.wan_links or []
        return {"order": [link.label for link in links if link.enabled]}

    async def async_select_option(self, option: str) -> None:
        links = self.coordinator.data.wan_links or []
        link = next((link for link in links if link.label == option), None)
        if link is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="action_failed",
                translation_placeholders={"error": option},
            )
        if changes := reorder_metrics([(x.id, x.metric) for x in links], link.id):
            await async_put(
                self.coordinator,
                EP_INTERFACES_CONFIG,
                [{"id": ident, "metric": str(metric)} for ident, metric in changes.items()],
            )
        # Failover members name the interface by its name, not its id.
        names = {x.name: x.id for x in links}
        members = [
            (str(m["id"]), int(to_float(m.get("metric")) or 0), names[m["interface"]])
            for m in self.coordinator.data.failover_members
            if m.get("interface") in names
        ]
        first = next((m[0] for m in members if m[2] == link.id), None)
        if first:
            # One member at a time: a bulk write also re-applies members whose
            # interface no longer exists, and the router rejects the whole call.
            changes = reorder_metrics([(m[0], m[1]) for m in members], first)
            for ident, metric in changes.items():
                await async_put(
                    self.coordinator,
                    f"{EP_FAILOVER_MEMBERS}/{ident}",
                    {"metric": str(metric)},
                )
        await self.coordinator.async_reread_group(GROUP_WAN_CONTROL)


class RutosFotaChannelSelect(RutosFotaEntity, SelectEntity):
    """Which firmware the router's FOTA offers: stable or latest."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = FIRMWARE_CHANNELS

    def __init__(self, firmware: FirmwareCoordinator, router: RutosCoordinator) -> None:
        super().__init__(firmware, router, "channel")

    @property
    def current_option(self) -> str | None:
        fota = self.fota
        if fota is None or fota.latest is None:
            return None
        return "latest" if fota.latest else "stable"

    async def async_select_option(self, option: str) -> None:
        await self._async_write("latest", option == "latest")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the select while WAN control is selected."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities([RutosFotaChannelSelect(entry.runtime_data.firmware, coordinator)])
    if GROUP_WAN_CONTROL in {g.key for g in coordinator.active_groups()}:
        async_add_entities([RutosPrimaryWanSelect(coordinator)])
