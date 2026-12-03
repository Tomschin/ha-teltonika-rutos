"""Diagnostics: raw API payloads, so users can attach them to bug reports."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import RutosConfigEntry
from .api import RutosError
from .const import DIAGNOSTIC_ENDPOINTS
from .redact import redact


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: RutosConfigEntry
) -> dict[str, Any]:
    """Return raw endpoint responses (redacted)."""
    runtime = entry.runtime_data
    raw: dict[str, Any] = {}
    for path in DIAGNOSTIC_ENDPOINTS:
        try:
            raw[path] = await runtime.api.get(path)
        except RutosError as err:
            raw[path] = {"error": type(err).__name__, "detail": str(err)}
    return {
        "entry": redact(dict(entry.data)),
        "options": dict(entry.options),
        "unsupported_endpoints": sorted(
            runtime.coordinator.unsupported | runtime.firmware.unsupported
        ),
        "hardware": runtime.coordinator.hardware,
        "group_status": runtime.coordinator.group_status,
        "firmware": {
            "installed": runtime.firmware.data.installed if runtime.firmware.data else None,
            "latest": runtime.firmware.data.latest if runtime.firmware.data else None,
        },
        "raw": redact(raw),
        "value_groups_raw": redact(
            runtime.coordinator.data.raw if runtime.coordinator.data else {}
        ),
    }
