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
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RutosConfigEntry
from .catalog import VALUE_NAMES, Group
from .const import DOMAIN
from .coordinator import FirmwareCoordinator, RutosCoordinator, RutosState
from .entity import (
    RutosEntity,
    RutosFotaEntity,
    RutosModemEntity,
    by_area,
    new_generic_values,
)
from .parse import IoPin, to_bool
from .sensor import generic_name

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


class RutosIoBinary(RutosEntity, BinarySensorEntity):
    """State of one input (outputs are switches)."""

    def __init__(self, coordinator: RutosCoordinator, pin_id: str) -> None:
        super().__init__(coordinator, f"io_{pin_id}")
        self.pin_id = pin_id

    @property
    def pin(self) -> IoPin | None:
        """Current data of this pin."""
        return self.coordinator.data.io.get(self.pin_id)

    @property
    def name(self) -> str:
        """Pin name as set on the router (custom name, else Input/Output)."""
        return self.pin.name if self.pin else self.pin_id

    @property
    def available(self) -> bool:
        """Pin still reported?"""
        return super().available and self.pin is not None

    @property
    def is_on(self) -> bool | None:
        """High level / enabled."""
        return self.pin.state if self.pin else None

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        """Pin id, direction and the router's own state text."""
        pin = self.pin
        if pin is None:
            return {}
        return {"pin": pin.id, "direction": pin.direction, "router_state": pin.state_text}


class RutosGenericBinary(RutosEntity, BinarySensorEntity):
    """A yes/no value of a generic value group (enabled, running, up, ...)."""

    def __init__(
        self, coordinator: RutosCoordinator, group: Group, endpoint: str, path: str
    ) -> None:
        super().__init__(coordinator, f"g_{group.key}_{endpoint}:{path}")
        self._endpoint = endpoint
        self._path = path
        self._attr_name = VALUE_NAMES.get(f"{endpoint}:{path}") or generic_name(endpoint, path)
        self._attr_entity_registry_enabled_default = group.is_enabled_field(endpoint, path)
        self._running = group.is_running_field(endpoint, path)
        if self._running:
            # "DDNS" on the device Service status, on while it runs.
            self._attr_name = path.rsplit(".", 1)[0]
            self._attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool | None:
        value = self.coordinator.data.flat.get(self._endpoint, {}).get(self._path)
        if value is None:
            return None
        if self._running:
            return str(value).strip().lower() == "running"
        return to_bool(value)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        attrs = {"endpoint": self._endpoint, "path": self._path}
        if self._running:
            # The router's own text, also if it is neither Running nor Disabled.
            value = self.coordinator.data.flat.get(self._endpoint, {}).get(self._path)
            if value is not None:
                attrs["status"] = str(value)
        return attrs


class RutosFotaNotify(RutosFotaEntity, BinarySensorEntity):
    """Router's own firmware update notifications on (display only)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, firmware: FirmwareCoordinator, router: RutosCoordinator) -> None:
        super().__init__(firmware, router, "notify")

    @property
    def is_on(self) -> bool | None:
        return self.fota.notify if self.fota else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up binary sensors."""
    async_add_entities = by_area(entry, async_add_entities)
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
    entities.extend(
        RutosIoBinary(coordinator, pin_id)
        for pin_id, pin in data.io.items()
        if pin.direction != "out"
    )
    # Up to 0.1.1b30 outputs were binary sensors; now they are switches.
    registry = er.async_get(hass)
    base = entry.unique_id or entry.entry_id
    for pin_id, pin in data.io.items():
        if pin.direction == "out" and (
            old := registry.async_get_entity_id("binary_sensor", DOMAIN, f"{base}_io_{pin_id}")
        ):
            registry.async_remove(old)
    entities.append(RutosFotaNotify(entry.runtime_data.firmware, coordinator))
    async_add_entities(entities)

    # Yes/no values of generic groups; up to 0.1.1b34 they were text sensors
    # (same unique id), which are removed.
    known: set[tuple[str, str, str]] = set()

    @callback
    def add_generic() -> None:
        new = []
        for group, endpoint, path in new_generic_values(coordinator, known, binary=True):
            old = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{base}_g_{group.key}_{endpoint}:{path}"
            )
            if old:
                registry.async_remove(old)
            new.append(RutosGenericBinary(coordinator, group, endpoint, path))
        if new:
            async_add_entities(new)

    add_generic()
    entry.async_on_unload(coordinator.async_add_listener(add_generic))
