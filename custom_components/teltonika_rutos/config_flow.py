"""Config flow for Teltonika RutOS."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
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
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.helpers.translation import async_get_translations

from .api import (
    RutosApi,
    RutosAuthError,
    RutosConnectionError,
    RutosError,
)
from .catalog import (
    CONF_TIER_PREFIX,
    DEFAULT_TIER_SECONDS,
        MENU_FIRMWARE,
    TIER_OPTIONS,
    TIER_ROUTER,
    TIERS,
    firmware_tier,
    group_tier,
    tier_seconds,
)
from .const import (
    CONF_INTERVAL_PREFIX,
    CONF_SCHEME,
    DEFAULT_USERNAME,
    DOMAIN,
    EP_SYSTEM_DEVICE,
    LOGGER,
)
from .parse import parse_default_gateway, parse_device

# Address of a Teltonika router out of the box.
FALLBACK_HOST = "192.168.1.1"

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST, default=FALLBACK_HOST): str,
        vol.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Optional(CONF_VERIFY_SSL, default=False): bool,
    }
)


def _default_gateway() -> str | None:
    """Home Assistant's default gateway: usually the router."""
    try:
        routes = Path("/proc/net/route").read_text(encoding="ascii")
    except OSError:
        return None
    return parse_default_gateway(routes)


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
        if user_input is None:
            gateway = await self.hass.async_add_executor_job(_default_gateway)
            suggested = {CONF_HOST: gateway or FALLBACK_HOST}
        else:
            suggested = user_input
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, suggested),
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


SECTION_INTERVALS = "read_intervals"


def _duration(seconds: int, tr: Mapping[str, str]) -> str:
    """Readable duration: 30 s, 5 min, 6 h, 7 days."""
    prefix = f"component.{DOMAIN}.selector.duration_unit.options"
    for size, unit in ((86400, "days"), (3600, "h"), (60, "min")):
        if seconds >= size and seconds % size == 0:
            count = seconds // size
            if unit == "days":
                unit = "day" if count == 1 else "days"
            return f"{count} {tr.get(f'{prefix}.{unit}', unit)}"
    return f"{seconds} {tr.get(f'{prefix}.s', 's')}"


class RutosOptionsFlow(OptionsFlow):
    """One page: how long each read speed is."""

    def __init__(self) -> None:
        self._tr: dict[str, str] = {}

    def _text(self, path: str, default: str) -> str:
        return self._tr.get(f"component.{DOMAIN}.{path}", default)

    async def _load(self) -> None:
        """Translations (once per dialog)."""
        for category in ("selector", "options"):
            self._tr.update(
                await async_get_translations(
                    self.hass, self.hass.config.language, category, {DOMAIN}
                )
            )

    def _feature_name(self, key: str) -> str:
        """Name from the feature list, without the part in brackets."""
        return self._text(f"selector.groups.options.{key}", key).split(" (")[0]

    def _users(self) -> dict[str, str]:
        """Per read speed: the features (switched on) that use it."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        coordinator = runtime.coordinator if runtime else None
        options = self.config_entry.options
        used: dict[int, list[str]] = {n: [] for n in TIERS}
        if (fw := firmware_tier(options)) is not None:
            used[fw].append(self._text("selector.groups.options.firmware", "Firmware updates"))
        used[TIER_ROUTER].append(self._text("options.step.init.data.router_itself", "router"))
        for group in coordinator.active_groups() if coordinator else []:
            if group.on_demand or group.menu == MENU_FIRMWARE:
                continue
            used[group_tier(options, group)].append(self._feature_name(group.key))
        nobody = self._text("options.step.init.data.not_used", "not used")
        return {f"used_{n}": ", ".join(names) or nobody for n, names in used.items()}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The read intervals; each speed at least as long as the one before."""
        if not self._tr:
            await self._load()
        errors: dict[str, str] = {}
        current = self.config_entry.options
        if user_input is not None:
            previous = 0
            for n in TIERS:
                name = f"{CONF_TIER_PREFIX}{n}"
                seconds = int(user_input[name])
                if seconds < previous:
                    errors[name] = "tier_order"
                previous = max(previous, seconds)
            if not errors:
                options = {
                    k: v
                    for k, v in current.items()
                    # Older versions: general interval and per-feature seconds.
                    if k != CONF_SCAN_INTERVAL and not k.startswith(CONF_INTERVAL_PREFIX)
                }
                for n in TIERS:
                    name = f"{CONF_TIER_PREFIX}{n}"
                    if int(user_input[name]) == DEFAULT_TIER_SECONDS[n]:
                        options.pop(name, None)
                    else:
                        options[name] = int(user_input[name])
                return self.async_create_entry(data=options)
        schema: dict[Any, Any] = {}
        for n in TIERS:
            name = f"{CONF_TIER_PREFIX}{n}"
            seconds = int((user_input or {}).get(name) or tier_seconds(current, n))
            values = sorted({*TIER_OPTIONS[n], seconds})
            schema[vol.Required(name, default=str(seconds))] = SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=str(v), label=_duration(v, self._tr))
                        for v in values
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders=self._users(),
        )
