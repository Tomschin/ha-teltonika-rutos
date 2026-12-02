"""Binary sensors for Teltonika RutOS."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RutosConfigEntry
from .coordinator import RutosCoordinator, RutosState
from .entity import RutosEntity, RutosModemEntity
from .parse import to_bool

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class RutosBinaryDescription(BinarySensorEntityDescription):
    """Router binary sensor."""

    value_fn: Callable[[RutosState], bool | None]


ROUTER_BINARY: tuple[RutosBinaryDescription, ...] = (
    RutosBinaryDescription(
        key="wan_connected",
        translation_key="wan_connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=lambda s: s.wan.connected if s.wan else None,
    ),
    RutosBinaryDescription(
        key="gps_fix",
        translation_key="gps_fix",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.gps.valid if s.gps else None,
    ),
)

MODEM_BINARY: tuple[BinarySensorEntityDescription, ...] = (
    BinarySensorEntityDescription(key="roaming", translation_key="roaming"),
    BinarySensorEntityDescription(
        key="data_connected",
        translation_key="data_connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
    ),
)


class RutosRouterBinary(RutosEntity, BinarySensorEntity):
    """Router binary sensor."""

    entity_description: RutosBinaryDescription

    def __init__(self, coordinator: RutosCoordinator, desc: RutosBinaryDescription) -> None:
        super().__init__(coordinator, desc.key)
        self.entity_description = desc

    @property
    def is_on(self) -> bool | None:
        """State."""
        return self.entity_description.value_fn(self.coordinator.data)


class RutosModemBinary(RutosModemEntity, BinarySensorEntity):
    """Modem binary sensor."""

    def __init__(
        self, coordinator: RutosCoordinator, modem_id: str, desc: BinarySensorEntityDescription
    ) -> None:
        super().__init__(coordinator, modem_id, desc.key)
        self.entity_description = desc

    @property
    def is_on(self) -> bool | None:
        """State."""
        if (modem := self.modem) is None:
            return None
        return to_bool(modem.get(self.entity_description.key))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up binary sensors."""
    coordinator = entry.runtime_data.coordinator
    data = coordinator.data
    entities: list[BinarySensorEntity] = [
        RutosRouterBinary(coordinator, desc)
        for desc in ROUTER_BINARY
        if desc.value_fn(data) is not None
    ]
    for modem_id, modem in data.modems.items():
        entities.extend(
            RutosModemBinary(coordinator, modem_id, desc)
            for desc in MODEM_BINARY
            if to_bool(modem.get(desc.key)) is not None
        )
    async_add_entities(entities)
