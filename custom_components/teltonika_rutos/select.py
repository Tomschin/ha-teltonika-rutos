"""Selects for Teltonika RutOS: first internet connection, default SIM, FOTA channel."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RutosConfigEntry
from .catalog import (
    EP_FAILOVER_MEMBERS,
    EP_INTERFACES_CONFIG,
    EP_SIM_CARDS_CONFIG,
    EP_SIM_CARDS_STATUS,
    GROUP_SIM_CARDS,
    GROUP_WAN_CONTROL,
)
from .const import DOMAIN, FIRMWARE_CHANNELS
from .control import async_put
from .coordinator import FirmwareCoordinator, RutosCoordinator
from .entity import RutosEntity, RutosFotaEntity, by_area
from .parse import primary_link, reorder_metrics, sim_label, to_float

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


class RutosDefaultSimSelect(RutosEntity, SelectEntity):
    """Default SIM of a modem (Network > Mobile > General, "Set as default SIM")."""

    _attr_translation_key = "default_sim"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:sim"

    def __init__(self, coordinator: RutosCoordinator, modem: str) -> None:
        super().__init__(coordinator, f"default_sim_{modem}")
        self._modem = modem

    def _sims(self) -> list[dict[str, Any]]:
        data = self.coordinator.data.raw.get(EP_SIM_CARDS_STATUS)
        return [
            s
            for s in data or []
            if isinstance(s, dict) and str(s.get("modem")) == self._modem and s.get("section_name")
        ]

    @property
    def available(self) -> bool:
        return super().available and bool(self._sims())

    @property
    def options(self) -> list[str]:
        return [sim_label(s) for s in self._sims()]

    @property
    def current_option(self) -> str | None:
        return next(
            (sim_label(s) for s in self._sims() if str(s.get("primary")) == "1"), None
        )

    async def async_select_option(self, option: str) -> None:
        sim = next((s for s in self._sims() if sim_label(s) == option), None)
        if sim is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="action_failed",
                translation_placeholders={"error": option},
            )
        await async_put(
            self.coordinator,
            f"{EP_SIM_CARDS_CONFIG}/{sim['section_name']}",
            {"primary": "1"},
        )
        await self.coordinator.async_reread_group(GROUP_SIM_CARDS)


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
    """Set up the selects of the selected features."""
    async_add_entities = by_area(entry, async_add_entities)
    coordinator = entry.runtime_data.coordinator
    async_add_entities([RutosFotaChannelSelect(entry.runtime_data.firmware, coordinator)])
    active = {g.key for g in coordinator.active_groups()}
    if GROUP_WAN_CONTROL in active:
        async_add_entities([RutosPrimaryWanSelect(coordinator)])
    if GROUP_SIM_CARDS in active:
        sims = coordinator.data.raw.get(EP_SIM_CARDS_STATUS)
        modems = {
            str(s["modem"]) for s in sims or [] if isinstance(s, dict) and s.get("modem")
        }
        async_add_entities(RutosDefaultSimSelect(coordinator, m) for m in sorted(modems))
