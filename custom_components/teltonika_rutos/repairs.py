"""Repairs: consent before devices in the network are tracked.

Switching on *Wi-Fi devices* or *Wired devices* on the device page does not
start tracking at once: it opens a Repairs issue whose dialog explains what is
tracked and asks for consent. Only then is the feature switched on.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.helpers.selector import BooleanSelector

from .catalog import with_group
from .const import DOMAIN
from .settings import ISSUE_TRACK_CLIENTS

CONF_CONFIRM = "confirm"


class TrackClientsFlow(RepairsFlow):
    """Tick the consent box, then the feature is switched on."""

    def __init__(self, entry_id: str, key: str) -> None:
        self._entry_id = entry_id
        self._key = key

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        if user_input is not None:
            entry = self.hass.config_entries.async_get_entry(self._entry_id)
            if entry is not None and user_input.get(CONF_CONFIRM):
                self.hass.config_entries.async_update_entry(
                    entry, options=with_group(entry.options, self._key, True)
                )
            return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({vol.Required(CONF_CONFIRM, default=False): BooleanSelector()}),
        )


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Fix flow of a Repairs issue of this integration."""
    if issue_id.startswith(ISSUE_TRACK_CLIENTS) and data:
        return TrackClientsFlow(str(data["entry_id"]), str(data["key"]))
    raise ValueError(f"No fix flow for {DOMAIN} issue {issue_id}")
