"""Config flow for Teltonika RutOS."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import RutosApi, RutosAuthError, RutosConnectionError, RutosError
from .const import (
    CONF_FIRMWARE_CHANNEL,
    CONF_GROUPS,
    CONF_SCHEME,
    DEFAULT_FIRMWARE_CHANNEL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_USERNAME,
    DOMAIN,
    EP_SYSTEM_DEVICE,
    FIRMWARE_CHANNELS,
    GROUPS,
    LOGGER,
    MIN_SCAN_INTERVAL,
)
from .parse import parse_device

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST, default="192.168.1.1"): str,
        vol.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Optional(CONF_VERIFY_SSL, default=False): bool,
    }
)


async def _validate(hass: HomeAssistant, data: Mapping[str, Any]) -> dict[str, Any]:
    """Log in, read identity. Returns extra data for the entry."""
    api = RutosApi(
        async_get_clientsession(hass, verify_ssl=data.get(CONF_VERIFY_SSL, False)),
        data[CONF_HOST],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        verify_ssl=data.get(CONF_VERIFY_SSL, False),
    )
    scheme = await api.async_detect_scheme()
    info = parse_device(await api.get(EP_SYSTEM_DEVICE))
    await api.async_logout()
    unique = info.serial or (format_mac(info.mac) if info.mac else None) or data[CONF_HOST]
    title = info.name or info.model or data[CONF_HOST]
    return {"scheme": scheme, "unique_id": str(unique), "title": title}


class RutosConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for host and credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                result = await _validate(self.hass, user_input)
            except RutosAuthError:
                errors["base"] = "invalid_auth"
            except RutosConnectionError:
                errors["base"] = "cannot_connect"
            except RutosError:
                LOGGER.exception("Unexpected RutOS response")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(result["unique_id"])
                self._abort_if_unique_id_configured(updates={CONF_HOST: user_input[CONF_HOST]})
                return self.async_create_entry(
                    title=result["title"],
                    data={**user_input, CONF_SCHEME: result["scheme"]},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input or {}),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Credentials stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new credentials."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            try:
                result = await _validate(self.hass, data)
            except RutosAuthError:
                errors["base"] = "invalid_auth"
            except RutosConnectionError:
                errors["base"] = "cannot_connect"
            except RutosError:
                LOGGER.exception("Unexpected RutOS response")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    entry, data={**data, CONF_SCHEME: result["scheme"]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            description_placeholders={"host": entry.data[CONF_HOST]},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change host / credentials of an existing entry."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                result = await _validate(self.hass, user_input)
            except RutosAuthError:
                errors["base"] = "invalid_auth"
            except RutosConnectionError:
                errors["base"] = "cannot_connect"
            except RutosError:
                LOGGER.exception("Unexpected RutOS response")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(result["unique_id"])
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry, data={**user_input, CONF_SCHEME: result["scheme"]}
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, user_input or dict(entry.data)
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return RutosOptionsFlow()


SECTION_VALUES = "values"
SECTION_POLLING = "router_polling"
SECTION_FIRMWARE = "firmware_updates"


class RutosOptionsFlow(OptionsFlow):
    """Value groups, router polling interval and firmware channel, in sections."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage options."""
        if user_input is not None:
            # Sections only group the form; options stay flat.
            options: dict[str, Any] = {}
            for value in user_input.values():
                if isinstance(value, dict):
                    options.update(value)
            return self.async_create_entry(data=options)

        current = self.config_entry.options
        # Offer only groups this router can deliver (detected on setup).
        available = list(GROUPS)
        runtime = getattr(self.config_entry, "runtime_data", None)
        if runtime is not None:
            available = runtime.coordinator.available_groups()
        selected = [g for g in current.get(CONF_GROUPS, GROUPS) if g in available]
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(SECTION_VALUES): section(
                        vol.Schema(
                            {
                                vol.Optional(CONF_GROUPS, default=selected): SelectSelector(
                                    SelectSelectorConfig(
                                        options=available,
                                        multiple=True,
                                        mode=SelectSelectorMode.LIST,
                                        translation_key=CONF_GROUPS,
                                    )
                                ),
                            }
                        ),
                        {"collapsed": False},
                    ),
                    vol.Required(SECTION_POLLING): section(
                        vol.Schema(
                            {
                                vol.Required(
                                    CONF_SCAN_INTERVAL,
                                    default=current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                                ): vol.All(
                                    vol.Coerce(int),
                                    vol.Range(min=MIN_SCAN_INTERVAL, max=3600),
                                ),
                            }
                        ),
                        {"collapsed": False},
                    ),
                    vol.Required(SECTION_FIRMWARE): section(
                        vol.Schema(
                            {
                                vol.Required(
                                    CONF_FIRMWARE_CHANNEL,
                                    default=current.get(
                                        CONF_FIRMWARE_CHANNEL, DEFAULT_FIRMWARE_CHANNEL
                                    ),
                                ): SelectSelector(
                                    SelectSelectorConfig(
                                        options=FIRMWARE_CHANNELS,
                                        mode=SelectSelectorMode.LIST,
                                        translation_key=CONF_FIRMWARE_CHANNEL,
                                    )
                                ),
                            }
                        ),
                        {"collapsed": False},
                    ),
                }
            ),
        )
