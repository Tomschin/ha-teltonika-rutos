"""Switches for Teltonika RutOS: internet connections on/off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RutosConfigEntry
from .catalog import EP_INTERFACES_CONFIG, GROUP_WAN_CONTROL
from .control import async_put
from .coordinator import RutosCoordinator
from .entity import RutosEntity
from .parse import WanLink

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


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one switch per internet connection; add new ones as they appear."""
    coordinator = entry.runtime_data.coordinator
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

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))
