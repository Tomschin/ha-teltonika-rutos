"""Wired presence: start the router's LAN scan every few minutes.

The scan (``topology/actions/start_scan``) runs on the router for about half a
minute; its result appears in ``topology/scan/status``, which the coordinator
reads as value group ``clients_wired``. Starting it needs a write right
(Status > Network > Topology) on top of the read rights.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from homeassistant.helpers import issue_registry as ir

from .api import RutosAuthError, RutosError, RutosPermissionError
from .catalog import EP_TOPOLOGY_SCAN, GROUP_CLIENTS_WIRED, GROUPS_BY_KEY
from .const import DOMAIN, EP_TOPOLOGY, EP_TOPOLOGY_START_SCAN, LOGGER
from .parse import newest_scan, scan_targets

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import RutosConfigEntry
    from .coordinator import RutosCoordinator

# First guess of the scan duration; afterwards the router's own start/stop
# times of the last scan are used, so a slow scan is waited for next time and
# a quick one is read early again right after.
INITIAL_DURATION = 35
MARGIN = 3
# After the expected end: read again this often, up to MAX_WAIT in total.
RETRY = 5
MAX_WAIT = 180


class TopologyScanner:
    """Background loop of one config entry; stops itself without the write right."""

    def __init__(
        self, hass: HomeAssistant, entry: RutosConfigEntry, coordinator: RutosCoordinator
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self.duration: float = INITIAL_DURATION

    @property
    def _issue_id(self) -> str:
        return f"wired_scan_no_permission_{self._entry.entry_id}"

    async def async_run(self) -> None:
        """Scan, wait the group interval, repeat (until the entry is unloaded)."""
        group = GROUPS_BY_KEY[GROUP_CLIENTS_WIRED]
        while True:
            started = time.monotonic()
            try:
                await self._scan()
            except RutosPermissionError as err:
                LOGGER.debug("Network scan refused: %s", err)
                self._report_missing_right()
                return
            except RutosAuthError as err:
                # Login problems are the coordinator's business (reauth).
                LOGGER.debug("Network scan: %s", err)
            except RutosError as err:
                LOGGER.debug("Network scan failed: %s", err)
            interval = self._coordinator.group_interval(group)
            await asyncio.sleep(max(interval - (time.monotonic() - started), 10))

    async def _scan(self) -> None:
        api = self._coordinator.api
        targets = scan_targets(await api.get(EP_TOPOLOGY))
        if not targets:
            LOGGER.debug("Network scan: no LAN bridge with an address found")
            return
        before = newest_scan(await api.get(EP_TOPOLOGY_SCAN))
        before_start = before.get("start") if before else None
        await api.post(EP_TOPOLOGY_START_SCAN, {"data": {"device": targets}})
        ir.async_delete_issue(self._hass, DOMAIN, self._issue_id)

        deadline = time.monotonic() + MAX_WAIT
        await asyncio.sleep(self.duration + MARGIN)
        while True:
            data = await api.get(EP_TOPOLOGY_SCAN)
            scan = newest_scan(data)
            if scan and scan.get("start") != before_start and scan.get("stop"):
                break
            if time.monotonic() >= deadline:
                LOGGER.debug("Network scan not finished after %s s", MAX_WAIT)
                return
            await asyncio.sleep(RETRY)

        try:
            took = float(scan["stop"]) - float(scan["start"])
        except (TypeError, ValueError):
            took = None
        if took is not None and 0 < took < MAX_WAIT:
            self.duration = took
        LOGGER.debug("Network scan finished (%s s)", took)
        await self._coordinator.async_set_scan_result(data)

    def _report_missing_right(self) -> None:
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            self._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="wired_scan_no_permission",
            translation_placeholders={"router": self._entry.title},
        )
