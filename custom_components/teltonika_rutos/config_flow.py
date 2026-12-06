"""Config flow for Teltonika RutOS."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_NAME,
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
    BooleanSelector,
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
    RutosNotSupported,
    RutosPermissionError,
)
from .catalog import (
    CATALOG,
    CONF_SPEED_PREFIX,
    CONF_TIER_PREFIX,
    DEFAULT_TIER_SECONDS,
    GROUP_GNSS,
    GROUPS_BY_KEY,
    SELECTABLE,
    STATUS_OK,
    TIER_CHOICES,
    TIERS,
    default_tier,
    group_tier,
    tier_seconds,
)
from .catalog import (
    GROUP_KEYS as GROUPS,
)
from .const import (
    CONF_ALL_VALUES_PREFIX,
    CONF_ENDPOINT,
    CONF_FIRMWARE_CHANNEL,
    CONF_GROUPS,
    CONF_GROUPS_OFFERED,
    CONF_HOME_FOLLOWS_GPS,
    CONF_INTERVAL_PREFIX,
    CONF_PATH,
    CONF_SCHEME,
    CONF_UNIT,
    CONF_VALUE_TYPE,
    DEFAULT_FIRMWARE_CHANNEL,
    DEFAULT_USERNAME,
    DOMAIN,
    EP_SYSTEM_DEVICE,
    FIRMWARE_CHANNELS,
    LOGGER,
    SUBENTRY_CUSTOM_VALUE,
    VALUE_TYPE_NUMBER,
    VALUE_TYPES,
)
from .parse import (
    is_number,
    normalize_endpoint,
    normalize_path,
    parse_device,
    resolve_path,
)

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

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Custom values can be added from the integration page."""
        return {SUBENTRY_CUSTOM_VALUE: CustomValueFlow}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return RutosOptionsFlow()


CONF_CONFIRM = "confirm"
SECTION_INTERVALS = "read_intervals"
SECTION_FIRMWARE = "firmware_updates"
SECTION_GROUP_PREFIX = "group_"
SPEED_OFF = "off"
# On-demand features (speed test): read once, then only when asked.
SPEED_ON = "on"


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
    """One form: a read speed (or off) per feature, a collapsed section with
    the feature's own settings where it has some, the length of each speed,
    and the firmware channel."""

    def __init__(self) -> None:
        # Options waiting for the consent step (devices in the network).
        self._pending: dict[str, Any] | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """All options on one page."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        status: dict[str, str] = runtime.coordinator.group_status if runtime else {}
        available = runtime.coordinator.available_groups() if runtime else list(GROUPS)
        selectable = [g for g in available if status.get(g, STATUS_OK) in SELECTABLE]
        if user_input is not None:
            options = self._apply(user_input, selectable)
            before = runtime.coordinator.enabled_groups() if runtime else set()
            personal = {g.key for g in CATALOG if g.personal}
            if (set(options.get(CONF_GROUPS, [])) - before) & personal:
                self._pending = options
                return await self.async_step_clients_confirm()
            return self.async_create_entry(data=options)

        current = self.config_entry.options
        enabled = runtime.coordinator.enabled_groups() if runtime else set(GROUPS)
        tr = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        prefix = f"component.{DOMAIN}.selector"

        def speed_label(name: str) -> str:
            return tr.get(f"{prefix}.read_speed.options.{name}", name)

        speeds = [SelectOptionDict(value=SPEED_OFF, label=speed_label(SPEED_OFF))] + [
            SelectOptionDict(
                value=str(n),
                label=f"{speed_label(f'tier_{n}')} ({_duration(tier_seconds(current, n), tr)})",
            )
            for n in TIERS
        ]
        schema: dict[Any, Any] = {}
        for key in available:
            group = GROUPS_BY_KEY[key]
            speed_key = f"{CONF_SPEED_PREFIX}{key}"
            if key in selectable and group.on_demand:
                choices = [
                    SelectOptionDict(value=SPEED_OFF, label=speed_label(SPEED_OFF)),
                    SelectOptionDict(value=SPEED_ON, label=speed_label(SPEED_ON)),
                ]
                value = SPEED_ON if key in enabled else SPEED_OFF
            elif key in selectable:
                choices = speeds
                value = str(group_tier(current, group)) if key in enabled else SPEED_OFF
            else:
                state = status.get(key, STATUS_OK)
                reason = tr.get(f"{prefix}.group_status.options.{state}", state)
                label = f"{speed_label('unavailable')}: {reason}"
                choices = [SelectOptionDict(value=SPEED_OFF, label=label)]
                value = SPEED_OFF
            schema[vol.Required(speed_key, default=value)] = SelectSelector(
                SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)
            )
            if key not in selectable:
                continue
            fields: dict[Any, Any] = {}
            if key == GROUP_GNSS:
                fields[
                    vol.Required(
                        CONF_HOME_FOLLOWS_GPS, default=bool(current.get(CONF_HOME_FOLLOWS_GPS))
                    )
                ] = BooleanSelector()
            if group.generic:
                all_key = f"{CONF_ALL_VALUES_PREFIX}{key}"
                fields[vol.Required(all_key, default=bool(current.get(all_key)))] = (
                    BooleanSelector()
                )
            if fields:
                schema[vol.Required(f"{SECTION_GROUP_PREFIX}{key}")] = section(
                    vol.Schema(fields), {"collapsed": True}
                )

        tier_fields: dict[Any, Any] = {}
        for n in TIERS:
            seconds = tier_seconds(current, n)
            values = sorted({*TIER_CHOICES, seconds})
            tier_fields[vol.Required(f"{CONF_TIER_PREFIX}{n}", default=str(seconds))] = (
                SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=str(v), label=_duration(v, tr))
                            for v in values
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                )
            )
        schema[vol.Required(SECTION_INTERVALS)] = section(
            vol.Schema(tier_fields), {"collapsed": True}
        )
        schema[vol.Required(SECTION_FIRMWARE)] = section(
            vol.Schema(
                {
                    vol.Required(
                        CONF_FIRMWARE_CHANNEL,
                        default=current.get(CONF_FIRMWARE_CHANNEL, DEFAULT_FIRMWARE_CHANNEL),
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=FIRMWARE_CHANNELS,
                            mode=SelectSelectorMode.LIST,
                            translation_key=CONF_FIRMWARE_CHANNEL,
                        )
                    ),
                }
            ),
            {"collapsed": True},
        )
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))

    def _apply(self, user_input: dict[str, Any], selectable: list[str]) -> dict[str, Any]:
        """Flat options from the form; speeds only stored if they differ from
        the default."""
        options: dict[str, Any] = {
            k: v
            for k, v in self.config_entry.options.items()
            # Older versions: general interval and per-feature seconds.
            if k != CONF_SCAN_INTERVAL and not k.startswith(CONF_INTERVAL_PREFIX)
        }
        options.update(user_input.get(SECTION_FIRMWARE) or {})
        for name, value in (user_input.get(SECTION_INTERVALS) or {}).items():
            tier = int(name.removeprefix(CONF_TIER_PREFIX))
            if int(value) == DEFAULT_TIER_SECONDS[tier]:
                options.pop(name, None)
            else:
                options[name] = int(value)
        groups = []
        for key in selectable:
            group = GROUPS_BY_KEY[key]
            speed_key = f"{CONF_SPEED_PREFIX}{key}"
            speed = user_input.get(speed_key, SPEED_OFF)
            if speed == SPEED_OFF:
                options.pop(speed_key, None)
            elif group.on_demand:
                groups.append(key)
                options.pop(speed_key, None)
            else:
                groups.append(key)
                if int(speed) == default_tier(group):
                    options.pop(speed_key, None)
                else:
                    options[speed_key] = int(speed)
            values = user_input.get(f"{SECTION_GROUP_PREFIX}{key}") or {}
            all_key = f"{CONF_ALL_VALUES_PREFIX}{key}"
            if values.get(all_key):
                options[all_key] = True
            else:
                options.pop(all_key, None)
            if key == GROUP_GNSS:
                if values.get(CONF_HOME_FOLLOWS_GPS):
                    options[CONF_HOME_FOLLOWS_GPS] = True
                else:
                    options.pop(CONF_HOME_FOLLOWS_GPS, None)
        options[CONF_GROUPS] = groups
        options[CONF_GROUPS_OFFERED] = list(GROUPS)
        return options

    async def async_step_clients_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explicit consent before tracking other people's devices."""
        assert self._pending is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_CONFIRM):
                return self.async_create_entry(data=self._pending)
            errors["base"] = "confirm_required"
        return self.async_show_form(
            step_id="clients_confirm",
            errors=errors,
            data_schema=vol.Schema(
                {vol.Required(CONF_CONFIRM, default=False): BooleanSelector()}
            ),
        )


CUSTOM_VALUE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): str,
        vol.Required(CONF_ENDPOINT): str,
        vol.Required(CONF_PATH): str,
        vol.Required(CONF_VALUE_TYPE, default=VALUE_TYPE_NUMBER): SelectSelector(
            SelectSelectorConfig(
                options=VALUE_TYPES,
                mode=SelectSelectorMode.LIST,
                translation_key=CONF_VALUE_TYPE,
            )
        ),
        vol.Optional(CONF_UNIT): str,
    }
)


class CustomValueFlow(ConfigSubentryFlow):
    """Add or change a custom value: any read endpoint + path becomes a sensor.

    The value is read once from the router before saving, so typos show up
    here and not as a sensor that never gets a value.
    """

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a custom value."""
        return await self._form("user", user_input, None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a custom value."""
        subentry = self._get_reconfigure_subentry()
        defaults = {CONF_NAME: subentry.title, **subentry.data}
        return await self._form("reconfigure", user_input, defaults)

    async def _form(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        defaults: dict[str, Any] | None,
    ) -> SubentryFlowResult:
        entry = self._get_entry()
        errors: dict[str, str] = {}
        placeholders = {"hint": "-", "value": "-"}
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")

        if user_input is not None:
            endpoint = normalize_endpoint(user_input[CONF_ENDPOINT])
            path = normalize_path(user_input[CONF_PATH])
            if endpoint is None:
                errors[CONF_ENDPOINT] = "invalid_endpoint"
            else:
                try:
                    data = await entry.runtime_data.api.get(endpoint)
                except RutosPermissionError:
                    errors[CONF_ENDPOINT] = "endpoint_permission"
                except RutosNotSupported:
                    errors[CONF_ENDPOINT] = "endpoint_not_found"
                except RutosError:
                    errors["base"] = "cannot_connect"
                else:
                    value, children = resolve_path(data, path)
                    if value is None:
                        errors[CONF_PATH] = "path_not_found"
                        placeholders["hint"] = ", ".join(children[:30]) or "-"
                    elif (
                        user_input[CONF_VALUE_TYPE] == VALUE_TYPE_NUMBER
                        and not is_number(value)
                    ):
                        errors[CONF_VALUE_TYPE] = "not_a_number"
                        placeholders["value"] = str(value)[:60]
            if not errors:
                data = {
                    CONF_ENDPOINT: endpoint,
                    CONF_PATH: path,
                    CONF_VALUE_TYPE: user_input[CONF_VALUE_TYPE],
                    CONF_UNIT: (user_input.get(CONF_UNIT) or "").strip(),
                }
                title = user_input[CONF_NAME].strip()
                if step_id == "reconfigure":
                    return self.async_update_and_abort(
                        entry, self._get_reconfigure_subentry(), title=title, data=data
                    )
                return self.async_create_entry(title=title, data=data)

        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                CUSTOM_VALUE_SCHEMA, user_input or defaults or {}
            ),
            errors=errors,
            description_placeholders=placeholders,
        )
