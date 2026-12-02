"""Diagnostics: raw API payloads, so users can attach them to bug reports."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import RutosConfigEntry
from .api import RutosError
from .const import DIAGNOSTIC_ENDPOINTS

TO_REDACT = {
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_HOST,
    "token",
    "serial",
    "sn",
    "mac",
    "mac_eth",
    "mac_wifi",
    "imei",
    "imsi",
    "iccid",
    "latitude",
    "longitude",
    "lat",
    "lon",
    "address",
    "ipaddr",
    "ip",
    "wan_ip",
    "gateway",
    "dns",
    "cellid",
    "cell_id",
    "ci",
    "lac",
    "tac",
    "phone",
    "number",
    "apn",
    "macEth",
    "macaddr",
    "sim1_boot_iccid",
    "sim2_boot_iccid",
    "sim3_boot_iccid",
    "ipaddrs",
    "ip6addrs",
    "ip6prefix",
    "dnsaddrs",
    "dns-server",
    "local-address",
}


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
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "unsupported_endpoints": sorted(
            runtime.coordinator.unsupported | runtime.firmware.unsupported
        ),
        "firmware": {
            "installed": runtime.firmware.data.installed if runtime.firmware.data else None,
            "latest": runtime.firmware.data.latest if runtime.firmware.data else None,
        },
        "raw": async_redact_data(raw, TO_REDACT),
    }
