"""Speed test: start a test on the router, read the result when it is done.

``speedtest/actions/start`` takes a server (``{"data": {"url": ...}}``) from
the router's own list (``speedtest/options``). The test runs on the router for
about half a minute; ``speedtest/status`` shows its state and, when finished,
the result, which the coordinator reads as feature ``speedtest``.

Starting needs a write right (System > Maintenance > Speed Test). A test
downloads and uploads hundreds of MB over the router's active internet
connection, so it only runs when someone asks for it.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError

from .api import RutosError, RutosNoData, RutosPermissionError
from .catalog import EP_SPEEDTEST_STATUS, GROUP_SPEEDTEST
from .const import DOMAIN, LOGGER
from .parse import SPEEDTEST_DONE_STATES, speedtest_servers, speedtest_state

if TYPE_CHECKING:
    from .coordinator import RutosCoordinator

EP_SPEEDTEST_OPTIONS = "speedtest/options"
EP_SPEEDTEST_REFRESH = "speedtest/actions/refresh"
EP_SPEEDTEST_START = "speedtest/actions/start"

# Read the state this often while a test runs, for at most MAX_WAIT seconds.
POLL = 3
MAX_WAIT = 300
# Servers tried when the router refuses one (HTTP 422).
MAX_TRIES = 4


def _error(key: str, err: Exception | None = None) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={"error": str(err)} if err else None,
    )


class SpeedTester:
    """Runs one speed test at a time for a config entry."""

    def __init__(self, coordinator: RutosCoordinator) -> None:
        self._coordinator = coordinator
        self.running = False

    async def async_start(self) -> None:
        """Start a test; returns once the router accepted it.

        Waiting for the result runs in the background.
        """
        if self.running:
            raise _error("speedtest_running")
        api = self._coordinator.api
        try:
            before = await api.get(EP_SPEEDTEST_STATUS)
            if speedtest_state(before) not in SPEEDTEST_DONE_STATES:
                raise _error("speedtest_running")
            servers = await self._servers(before)
            if not servers:
                raise _error("speedtest_no_server")
            await self._post_start(servers)
        except RutosPermissionError as err:
            LOGGER.debug("Speed test refused: %s", err)
            raise _error("speedtest_permission_denied") from err
        except RutosError as err:
            raise _error("action_failed", err) from err

        self.running = True
        self._coordinator.async_update_listeners()
        self._coordinator.config_entry.async_create_background_task(
            self._coordinator.hass, self._async_wait(before), "teltonika_rutos speed test"
        )

    async def _servers(self, before: Any) -> list[str]:
        api = self._coordinator.api
        last = before.get("serverURL") if isinstance(before, dict) else None
        try:
            options = await api.get(EP_SPEEDTEST_OPTIONS)
            if not options:
                # Empty list on a fresh router: let it fetch the server list.
                await api.post(EP_SPEEDTEST_REFRESH)
                options = await api.get(EP_SPEEDTEST_OPTIONS)
        except RutosPermissionError:
            raise
        except RutosError as err:
            LOGGER.debug("Speed test server list not available: %s", err)
            options = None
        return speedtest_servers(options, last)

    async def _post_start(self, servers: list[str]) -> None:
        api = self._coordinator.api
        last_err: RutosError | None = None
        for url in servers[:MAX_TRIES]:
            try:
                await api.post(EP_SPEEDTEST_START, {"data": {"url": url}})
            except RutosNoData as err:
                # 422: the router does not accept this server; try the next one.
                LOGGER.debug("Speed test server %s refused: %s", url, err)
                last_err = err
                continue
            LOGGER.debug("Speed test started with server %s", url)
            return
        raise last_err or RutosError("no speed test server accepted")

    async def _async_wait(self, before: Any) -> None:
        """Poll until the test is over, then read the result."""
        api = self._coordinator.api
        before_start = before.get("startTime") if isinstance(before, dict) else None
        deadline = time.monotonic() + MAX_WAIT
        seen: list[str] = []
        try:
            while time.monotonic() < deadline:
                await asyncio.sleep(POLL)
                try:
                    status = await api.get(EP_SPEEDTEST_STATUS)
                except RutosError as err:
                    LOGGER.debug("Speed test status not readable: %s", err)
                    continue
                state = speedtest_state(status)
                if not seen or seen[-1] != state:
                    seen.append(state)
                new = isinstance(status, dict) and status.get("startTime") != before_start
                ran = any(s not in SPEEDTEST_DONE_STATES for s in seen)
                if state in SPEEDTEST_DONE_STATES and (new or ran):
                    break
            else:
                LOGGER.warning("Speed test did not finish within %s s", MAX_WAIT)
            LOGGER.debug("Speed test states: %s", " -> ".join(seen) or "-")
        finally:
            # Also when the entry is unloaded meanwhile (then nothing is read).
            self.running = False
        await self._coordinator.async_reread_group(GROUP_SPEEDTEST)
