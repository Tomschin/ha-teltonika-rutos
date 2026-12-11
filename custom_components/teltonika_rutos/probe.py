"""Read a router once: which features it can deliver, and what they hold."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from .api import (
    RutosApi,
    RutosAuthError,
    RutosConnectionError,
    RutosError,
    RutosNoData,
    RutosNotSupported,
    RutosPermissionError,
)
from .catalog import (
    CATALOG,
    EP_INTERFACES_CONFIG,
    STATUS_ERROR,
    STATUS_NO_DATA,
    STATUS_NO_HARDWARE,
    STATUS_NO_PERMISSION,
    STATUS_NOT_INSTALLED,
    STATUS_OK,
    Group,
)
from .const import EP_SYSTEM_DEVICE, LOGGER
from .parse import parse_hardware, slim_interfaces_config


async def async_read(api: RutosApi, endpoint: str) -> tuple[str, Any]:
    """GET one endpoint; returns (status, data)."""
    try:
        data = await api.get(endpoint)
    except RutosPermissionError:
        return STATUS_NO_PERMISSION, None
    except RutosNotSupported:
        return STATUS_NOT_INSTALLED, None
    except RutosNoData:
        return STATUS_NO_DATA, None
    except (RutosConnectionError, RutosAuthError):
        raise
    except RutosError as err:
        LOGGER.debug("Endpoint %s failed: %s", endpoint, err)
        return STATUS_ERROR, None
    if endpoint == EP_INTERFACES_CONFIG:
        # Keep only what the WAN switches need (no APN logins).
        data = slim_interfaces_config(data)
    return STATUS_OK, data


@dataclass(slots=True)
class Probe:
    """Answers of one router."""

    system: Any
    # Group key -> STATUS_*
    status: dict[str, str] = field(default_factory=dict)
    # Endpoint -> data
    responses: dict[str, Any] = field(default_factory=dict)


async def async_probe(api: RutosApi) -> Probe:
    """Read every catalog group once (a few requests in parallel)."""
    probe = Probe(await api.get(EP_SYSTEM_DEVICE))
    hardware = parse_hardware(probe.system)
    sem = asyncio.Semaphore(4)

    async def read(group: Group) -> None:
        if group.hardware and hardware.get(group.hardware) is False:
            probe.status[group.key] = STATUS_NO_HARDWARE
            return
        for index, endpoint in enumerate(group.endpoints):
            async with sem:
                status, data = await async_read(api, endpoint)
            if index == 0:
                # The first endpoint decides whether the group is there.
                probe.status[group.key] = status
            if status == STATUS_OK:
                probe.responses[endpoint] = data
            elif index == 0:
                return

    await asyncio.gather(*(read(g) for g in CATALOG))
    return probe
