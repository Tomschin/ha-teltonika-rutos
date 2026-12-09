"""Writes to router settings (WAN switches, failover order)."""

from __future__ import annotations

from typing import Any

from homeassistant.exceptions import HomeAssistantError

from .api import RutosConnectionError, RutosError, RutosPermissionError
from .const import DOMAIN, LOGGER
from .coordinator import FirmwareCoordinator, RutosCoordinator


async def async_put(
    coordinator: RutosCoordinator | FirmwareCoordinator,
    path: str,
    data: Any,
    denied_key: str = "network_permission_denied",
    method: str = "PUT",
) -> None:
    """PUT (or POST) ``{"data": data}``; raise a translated error the UI can show."""
    try:
        await coordinator.api.request(method, path, json={"data": data})
    except RutosConnectionError as err:
        # The router may reload its network right after the change.
        LOGGER.debug("Connection lost after writing %s: %s", path, err)
    except RutosPermissionError as err:
        LOGGER.debug("Permission denied for %s: %s", path, err)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=denied_key,
        ) from err
    except RutosError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="action_failed",
            translation_placeholders={"error": str(err)},
        ) from err
