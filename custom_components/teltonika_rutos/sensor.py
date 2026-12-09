"""Sensors for Teltonika RutOS."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    DEGREE,
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfInformation,
    UnitOfLength,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import RutosConfigEntry
from .catalog import VALUE_NAMES, Group, value_text
from .const import (
    CONF_ENDPOINT,
    CONF_PATH,
    CONF_UNIT,
    CONF_VALUE_TYPE,
    DOMAIN,
    SUBENTRY_CUSTOM_VALUE,
    VALUE_TYPE_NUMBER,
)
from .coordinator import RutosCoordinator, RutosState
from .entity import RutosEntity, RutosModemEntity, new_generic_values
from .parse import resolve_path, to_float

PARALLEL_UPDATES = 0


# --------------------------------------------------------------------------- #
# Router-level sensors                                                        #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, kw_only=True)
class RutosSensorDescription(SensorEntityDescription):
    """Router sensor: ``value_fn`` returns None when unsupported."""

    value_fn: Callable[[RutosState], Any]
    attr_fn: Callable[[RutosState], dict[str, Any] | None] = lambda _: None


def _boot_time(state: RutosState) -> datetime | None:
    if state.device.uptime is None:
        return None
    boot = dt_util.utcnow() - timedelta(seconds=state.device.uptime)
    # Round to the minute so the state does not flap on every poll.
    return boot.replace(second=0, microsecond=0)


ROUTER_SENSORS: tuple[RutosSensorDescription, ...] = (
    RutosSensorDescription(
        key="wifi_clients",
        translation_key="wifi_clients",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.wifi_clients,
    ),
    RutosSensorDescription(
        key="last_poll",
        translation_key="last_poll",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.fetched,
    ),
    RutosSensorDescription(
        key="last_boot",
        translation_key="last_boot",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_boot_time,
    ),
    RutosSensorDescription(
        key="wan_ip",
        translation_key="wan_ip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.wan.ip if s.wan else None,
    ),
    RutosSensorDescription(
        key="wan_ipv6",
        translation_key="wan_ipv6",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.wan.ipv6 if s.wan else None,
        attr_fn=lambda s: {"prefix": s.wan.ipv6_prefix} if s.wan and s.wan.ipv6_prefix else None,
    ),
    RutosSensorDescription(
        key="wan_interface",
        translation_key="wan_interface",
        value_fn=lambda s: s.wan.interface if s.wan else None,
        attr_fn=lambda s: {"interfaces": s.wan.interfaces} if s.wan and s.wan.interfaces else None,
    ),
    RutosSensorDescription(
        key="wan_type",
        translation_key="wan_type",
        device_class=SensorDeviceClass.ENUM,
        options=["mobile", "wired", "wifi"],
        value_fn=lambda s: s.wan.wan_type if s.wan else None,
    ),
    RutosSensorDescription(
        key="data_today",
        translation_key="data_today",
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=2,
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: s.usage_today.total if s.usage_today else None,
        attr_fn=lambda s: {"received": s.usage_today.rx, "sent": s.usage_today.tx}
        if s.usage_today
        else None,
    ),
    RutosSensorDescription(
        key="data_month",
        translation_key="data_month",
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=2,
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: s.usage_month.total if s.usage_month else None,
        attr_fn=lambda s: {"received": s.usage_month.rx, "sent": s.usage_month.tx}
        if s.usage_month
        else None,
    ),
    RutosSensorDescription(
        key="gps_altitude",
        translation_key="gps_altitude",
        native_unit_of_measurement=UnitOfLength.METERS,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        # Rounded to 10 m: GPS altitude jitters and would write a state each poll.
        value_fn=lambda s: (
            round(s.gps.altitude, -1) if s.gps and s.gps.valid and s.gps.altitude is not None else None
        ),
    ),
    RutosSensorDescription(
        key="gps_speed",
        translation_key="gps_speed",
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
        device_class=SensorDeviceClass.SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        # Whole km/h: no new state for jitter while parked.
        value_fn=lambda s: (
            round(s.gps.speed) if s.gps and s.gps.valid and s.gps.speed is not None else None
        ),
    ),
    RutosSensorDescription(
        key="gps_course",
        translation_key="gps_course",
        native_unit_of_measurement=DEGREE,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.gps.course if s.gps and s.gps.valid else None,
    ),
    RutosSensorDescription(
        key="gps_satellites",
        translation_key="gps_satellites",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.gps.satellites if s.gps else None,
    ),
)


class RutosRouterSensor(RutosEntity, SensorEntity):
    """A router-level sensor."""

    entity_description: RutosSensorDescription

    def __init__(self, coordinator: RutosCoordinator, desc: RutosSensorDescription) -> None:
        super().__init__(coordinator, desc.key)
        self.entity_description = desc

    @property
    def native_value(self) -> Any:
        """Current value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Extra attributes."""
        return self.entity_description.attr_fn(self.coordinator.data)


# --------------------------------------------------------------------------- #
# Modem sensors                                                               #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, kw_only=True)
class ModemSensorDescription(SensorEntityDescription):
    """Modem sensor; ``key`` is the normalised field name in ``parse.MODEM_FIELDS``."""

    numeric: bool = False


MODEM_SENSORS: tuple[ModemSensorDescription, ...] = (
    ModemSensorDescription(key="operator", translation_key="operator"),
    ModemSensorDescription(key="connection_type", translation_key="connection_type"),
    ModemSensorDescription(key="band", translation_key="band"),
    ModemSensorDescription(
        key="rssi",
        translation_key="rssi",
        numeric=True,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ModemSensorDescription(
        key="rsrp",
        translation_key="rsrp",
        numeric=True,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ModemSensorDescription(
        key="rsrq",
        translation_key="rsrq",
        numeric=True,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ModemSensorDescription(
        key="sinr",
        translation_key="sinr",
        numeric=True,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ModemSensorDescription(
        key="signal_quality",
        translation_key="signal_quality",
        numeric=True,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ModemSensorDescription(
        key="network_state",
        translation_key="network_state",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ModemSensorDescription(
        key="temperature",
        translation_key="modem_temperature",
        numeric=True,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ModemSensorDescription(
        key="modem_state",
        translation_key="modem_state",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ModemSensorDescription(
        key="sim_state",
        translation_key="sim_state",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ModemSensorDescription(
        key="active_sim",
        translation_key="active_sim",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ModemSensorDescription(
        key="cell_id",
        translation_key="cell_id",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    ModemSensorDescription(
        key="iccid",
        translation_key="iccid",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    ModemSensorDescription(
        key="imei",
        translation_key="imei",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
)


class RutosModemSensor(RutosModemEntity, SensorEntity):
    """A modem sensor."""

    entity_description: ModemSensorDescription

    def __init__(
        self, coordinator: RutosCoordinator, modem_id: str, desc: ModemSensorDescription
    ) -> None:
        super().__init__(coordinator, modem_id, desc.key)
        self.entity_description = desc

    @property
    def native_value(self) -> Any:
        """Current value."""
        if (modem := self.modem) is None:
            return None
        value = modem.get(self.entity_description.key)
        if self.entity_description.numeric:
            return to_float(value)
        return None if value is None else str(value)


# --------------------------------------------------------------------------- #
# Custom values                                                               #
# --------------------------------------------------------------------------- #


class RutosCustomSensor(RutosEntity, SensorEntity):
    """A value the user picked by endpoint + path (config subentry)."""

    def __init__(
        self, coordinator: RutosCoordinator, subentry_id: str, title: str, data: dict
    ) -> None:
        super().__init__(coordinator, f"custom_{subentry_id}")
        self._attr_name = title
        self._endpoint: str = data[CONF_ENDPOINT]
        self._path: str = data[CONF_PATH]
        self._numeric = data.get(CONF_VALUE_TYPE) == VALUE_TYPE_NUMBER
        if self._numeric:
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = data.get(CONF_UNIT) or None

    @property
    def native_value(self) -> Any:
        """Value at the configured path, None while the router omits it."""
        value, _ = resolve_path(self.coordinator.data.raw.get(self._endpoint), self._path)
        if value is None:
            return None
        if self._numeric:
            return to_float(value)
        return str(value)[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Where the value comes from."""
        return {"endpoint": self._endpoint, "path": self._path}


def generic_name(endpoint: str, path: str) -> str:
    """Readable name: ``speedtest/status`` + ``avgDownloadSpeed`` ->
    "Speedtest avg download speed"."""
    words: list[str] = []
    parts = [endpoint.split("/")[0], *path.split(".")]
    for part in parts:
        part = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", part).replace("_", " ").replace("-", " ")
        for word in part.split():
            word = word if word.isupper() and len(word) > 1 else word.lower()
            if not words or words[-1].lower() != word.lower():
                words.append(word)
    text = " ".join(words)
    return text[:1].upper() + text[1:]


class RutosGenericSensor(RutosEntity, SensorEntity):
    """One value of a generic value group (see catalog.py)."""

    def __init__(
        self, coordinator: RutosCoordinator, group: Group, endpoint: str, path: str
    ) -> None:
        super().__init__(coordinator, f"g_{group.key}_{endpoint}:{path}")
        self._endpoint = endpoint
        self._path = path
        self._attr_name = VALUE_NAMES.get(f"{endpoint}:{path}") or generic_name(endpoint, path)
        self._attr_entity_registry_enabled_default = group.is_enabled_field(endpoint, path)
        self._meta = group.field_meta(path)
        if self._meta:
            self._attr_native_unit_of_measurement = self._meta.unit
            if self._meta.device_class:
                self._attr_device_class = SensorDeviceClass(self._meta.device_class)
            if self._meta.state_class:
                self._attr_state_class = SensorStateClass(self._meta.state_class)
            self._attr_suggested_display_precision = self._meta.precision

    @property
    def native_value(self) -> Any:
        """Current value; None while the router omits it."""
        value = self.coordinator.data.flat.get(self._endpoint, {}).get(self._path)
        if value is None:
            return None
        if self._meta and self._meta.device_class == "timestamp":
            seconds = to_float(value)
            return None if not seconds else dt_util.utc_from_timestamp(seconds)
        if self._meta:
            number = to_float(value)
            return None if number is None else number * self._meta.scale
        if isinstance(value, bool):
            return str(value).lower()
        if text := value_text(self._endpoint, self._path, value):
            return text
        return str(value)[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Where the value comes from (handy for custom values / issues),
        and the raw code where it was translated."""
        attrs: dict[str, Any] = {"endpoint": self._endpoint, "path": self._path}
        value = self.coordinator.data.flat.get(self._endpoint, {}).get(self._path)
        if value is not None and value_text(self._endpoint, self._path, value):
            attrs["code"] = str(value)
        return attrs


# --------------------------------------------------------------------------- #
# Setup                                                                       #
# --------------------------------------------------------------------------- #


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create only the sensors this device actually reports."""
    coordinator = entry.runtime_data.coordinator
    data = coordinator.data
    entities: list[SensorEntity] = [
        RutosRouterSensor(coordinator, desc)
        for desc in ROUTER_SENSORS
        if desc.value_fn(data) is not None
        # GPS sensors: create when the receiver exists, even without a fix yet.
        or (desc.key.startswith("gps_") and data.gps is not None)
    ]
    for modem_id, modem in data.modems.items():
        entities.extend(
            RutosModemSensor(coordinator, modem_id, desc)
            for desc in MODEM_SENSORS
            if modem.get(desc.key) is not None
        )
    # Generic values: the ones there now, and later ones as they appear (a
    # speed test result only exists after the first test, a VPN status only
    # once a tunnel is configured, ...).
    known: set[tuple[str, str, str]] = set()

    registry = er.async_get(hass)
    base = entry.unique_id or entry.entry_id

    def new_generic() -> list[SensorEntity]:
        # Yes/no values are binary sensors (binary_sensor.py). A value that was
        # one in an older version (e.g. the RMS status in 0.1.1b35-b37) loses
        # its binary sensor.
        found: list[SensorEntity] = []
        for group, endpoint, path in new_generic_values(coordinator, known, binary=False):
            old = registry.async_get_entity_id(
                "binary_sensor", DOMAIN, f"{base}_g_{group.key}_{endpoint}:{path}"
            )
            if old:
                registry.async_remove(old)
            found.append(RutosGenericSensor(coordinator, group, endpoint, path))
        return found

    entities.extend(new_generic())

    @callback
    def _add_new_values() -> None:
        if found := new_generic():
            async_add_entities(found)

    entry.async_on_unload(coordinator.async_add_listener(_add_new_values))
    # Custom values (config subentries) stay in the main entry on purpose: they
    # share the router device, and a device belongs to one subentry - adding
    # them under their subentry would move the router device back and forth
    # and Home Assistant would delete the other entities on it. Custom values
    # whose subentry is gone are removed on reload (see __init__).
    entities.extend(
        RutosCustomSensor(coordinator, subentry_id, subentry.title, dict(subentry.data))
        for subentry_id, subentry in entry.subentries.items()
        if subentry.subentry_type == SUBENTRY_CUSTOM_VALUE
    )
    async_add_entities(entities)
