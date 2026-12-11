"""Diagnostics: raw API payloads, so users can attach them to bug reports."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import RutosConfigEntry
from .api import RutosError
from .catalog import CATALOG, selected_areas
from .const import DIAGNOSTIC_ENDPOINTS
from .redact import redact


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: RutosConfigEntry
) -> dict[str, Any]:
    """Return raw endpoint responses (redacted)."""
    runtime = entry.runtime_data
    value_groups_raw = dict(runtime.coordinator.data.raw) if runtime.coordinator.data else {}
    # Data about other devices/people is left out completely, only its size stays.
    for group in CATALOG:
        if group.personal:
            for endpoint in group.endpoints:
                if endpoint in value_groups_raw:
                    data = value_groups_raw[endpoint]
                    size = len(data) if isinstance(data, (list, dict)) else 1
                    value_groups_raw[endpoint] = f"**REDACTED** ({size} entries)"
    raw: dict[str, Any] = {}
    for path in DIAGNOSTIC_ENDPOINTS:
        try:
            raw[path] = await runtime.api.get(path)
        except RutosError as err:
            raw[path] = {"error": type(err).__name__, "detail": str(err)}
    return {
        "entry": redact(dict(entry.data)),
        "options": dict(entry.options),
        "features": sorted(selected_areas(entry)),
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
        "value_groups_raw": redact(value_groups_raw),
    }
