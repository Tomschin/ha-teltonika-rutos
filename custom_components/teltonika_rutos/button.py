"""Buttons for Teltonika RutOS."""

from __future__ import annotations

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RutosConfigEntry
from .api import RutosConnectionError, RutosError, RutosPermissionError
from .catalog import GROUP_SPEEDTEST
from .const import (
    DOMAIN,
    EP_MODEM_REBOOT,
    EP_MODEM_RESTART_CONN,
    EP_MODEM_SWITCH_SIM,
    EP_SYSTEM_REBOOT,
    LOGGER,
)
from .coordinator import FirmwareCoordinator, RutosCoordinator
from .entity import RutosEntity, RutosModemEntity, by_area
from .speedtest import SpeedTester

PARALLEL_UPDATES = 1


async def _post(coordinator: RutosCoordinator, path: str, *, expect_disconnect: bool) -> None:
    try:
        await coordinator.api.post(path)
    except RutosConnectionError as err:
        if expect_disconnect:
            return
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="action_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    except RutosPermissionError as err:
        LOGGER.debug("Permission denied for %s: %s", path, err)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="action_permission_denied",
        ) from err
    except RutosError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="action_failed",
            translation_placeholders={"error": str(err)},
        ) from err


class RutosPollButton(RutosEntity, ButtonEntity):
    """Read everything from the router right now, firmware check included."""

    entity_description = ButtonEntityDescription(key="poll_now", translation_key="poll_now")

    def __init__(self, coordinator: RutosCoordinator, firmware: FirmwareCoordinator) -> None:
        super().__init__(coordinator, "poll_now")
        self._firmware = firmware

    @property
    def available(self) -> bool:
        """Also while the router is unreachable: pressing tries again."""
        return True

    async def async_press(self) -> None:
        """Poll."""
        await self.coordinator.async_poll_now()
        if self._firmware.check_updates:
            await self._firmware.async_refresh()


class RutosRebootButton(RutosEntity, ButtonEntity):
    """Reboot the router."""

    entity_description = ButtonEntityDescription(
        key="reboot",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
    )

    def __init__(self, coordinator: RutosCoordinator) -> None:
        super().__init__(coordinator, "reboot")

    async def async_press(self) -> None:
        """Reboot."""
        await _post(self.coordinator, EP_SYSTEM_REBOOT, expect_disconnect=True)


MODEM_BUTTONS: tuple[tuple[ButtonEntityDescription, str], ...] = (
    (
        ButtonEntityDescription(
            key="restart_connection",
            translation_key="restart_connection",
            entity_category=EntityCategory.CONFIG,
        ),
        EP_MODEM_RESTART_CONN,
    ),
    (
        ButtonEntityDescription(
            key="switch_sim",
            translation_key="switch_sim",
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
        ),
        EP_MODEM_SWITCH_SIM,
    ),
    (
        ButtonEntityDescription(
            key="reboot_modem",
            translation_key="reboot_modem",
            device_class=ButtonDeviceClass.RESTART,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
        ),
        EP_MODEM_REBOOT,
    ),
)


class RutosModemButton(RutosModemEntity, ButtonEntity):
    """Modem action."""

    def __init__(
        self,
        coordinator: RutosCoordinator,
        modem_id: str,
        desc: ButtonEntityDescription,
        path: str,
    ) -> None:
        super().__init__(coordinator, modem_id, desc.key)
        self.entity_description = desc
        self._path = path.format(modem_id=modem_id)

    async def async_press(self) -> None:
        """Run the action."""
        await _post(self.coordinator, self._path, expect_disconnect=False)
        await self.coordinator.async_request_refresh()


class RutosSpeedtestButton(RutosEntity, ButtonEntity):
    """Start a speed test on the router; the result sensors update when done."""

    entity_description = ButtonEntityDescription(
        key="speedtest_start",
        translation_key="speedtest_start",
    )

    def __init__(self, coordinator: RutosCoordinator) -> None:
        super().__init__(coordinator, "speedtest_start")
        self._tester = SpeedTester(coordinator)

    @property
    def available(self) -> bool:
        """Not while a test is running."""
        return super().available and not self._tester.running

    async def async_press(self) -> None:
        """Start the test (the result is read in the background)."""
        await self._tester.async_start()
        self.async_write_ha_state()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up buttons."""
    async_add_entities = by_area(entry, async_add_entities)
    coordinator = entry.runtime_data.coordinator
    entities: list[ButtonEntity] = [
        RutosPollButton(coordinator, entry.runtime_data.firmware),
        RutosRebootButton(coordinator),
    ]
    if GROUP_SPEEDTEST in {g.key for g in coordinator.active_groups()}:
        entities.append(RutosSpeedtestButton(coordinator))
    for modem_id in coordinator.data.modems:
        entities.extend(
            RutosModemButton(coordinator, modem_id, desc, path) for desc, path in MODEM_BUTTONS
        )
    async_add_entities(entities)
