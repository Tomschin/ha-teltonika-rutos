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
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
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
    GROUPS_BY_KEY,
    SELECTABLE,
    STATUS_ERROR,
    STATUS_OK,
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
    CONF_INTERVAL_PREFIX,
    CONF_PATH,
    CONF_SCHEME,
    CONF_UNIT,
    CONF_VALUE_TYPE,
    DEFAULT_FIRMWARE_CHANNEL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_USERNAME,
    DOMAIN,
    EP_SYSTEM_DEVICE,
    FIRMWARE_CHANNELS,
    LOGGER,
    MIN_SCAN_INTERVAL,
    SUBENTRY_CUSTOM_VALUE,
    VALUE_TYPE_NUMBER,
    VALUE_TYPES,
)
from .parse import (
    normalize_endpoint,
    normalize_path,
    parse_device,
    resolve_path,
    to_float,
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


CONF_GROUP = "group"
CONF_INTERVAL = "interval"
CONF_ALL_VALUES = "all_values"
CONF_CONFIRM = "confirm"
SECTION_VALUES = "values"
SECTION_POLLING = "router_polling"
SECTION_FIRMWARE = "firmware_updates"


class RutosOptionsFlow(OptionsFlow):
    """Value groups, polling intervals and firmware channel."""

    def __init__(self) -> None:
        self._group: str | None = None
        # Options waiting for the consent step (devices in the network).
        self._pending: dict[str, Any] | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Menu: general settings or one group's settings."""
        return self.async_show_menu(step_id="init", menu_options=["settings", "group"])

    async def _group_labels(
        self, keys: list[str], details: bool = False
    ) -> list[SelectOptionDict]:
        """Translated group names, with the router status where it matters.

        ``details`` adds the read interval and "all values" if switched on.
        """
        runtime = getattr(self.config_entry, "runtime_data", None)
        status: dict[str, str] = runtime.coordinator.group_status if runtime else {}
        tr = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        prefix = f"component.{DOMAIN}.selector"
        labels = []
        for key in keys:
            label = tr.get(f"{prefix}.groups.options.{key}", key)
            state = status.get(key, STATUS_OK)
            if state not in (STATUS_OK, STATUS_ERROR):
                label += f" ({tr.get(f'{prefix}.group_status.options.{state}', state)})"
            elif details and runtime is not None:
                group = GROUPS_BY_KEY[key]
                label += f" · {runtime.coordinator.group_interval(group)} s"
                if group.generic and runtime.coordinator.all_values(group):
                    label += f" · {tr.get(f'{prefix}.group_status.options.all_values', 'all')}"
            labels.append(SelectOptionDict(value=key, label=label))
        return labels

    async def async_step_group(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a selected group to edit."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        if runtime is None:
            return self.async_abort(reason="not_loaded")
        status = runtime.coordinator.group_status
        keys = runtime.coordinator.available_groups()
        errors: dict[str, str] = {}
        if user_input is not None and user_input.get(CONF_GROUP) in keys:
            if status.get(user_input[CONF_GROUP], STATUS_OK) in SELECTABLE:
                self._group = user_input[CONF_GROUP]
                return await self.async_step_group_edit()
            errors["base"] = "group_blocked"
        return self.async_show_form(
            step_id="group",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GROUP): SelectSelector(
                        SelectSelectorConfig(
                            options=await self._group_labels(keys, details=True),
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_group_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Read interval and 'all values' switch of one group."""
        assert self._group is not None
        group = GROUPS_BY_KEY[self._group]
        options = dict(self.config_entry.options)
        scan = options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        default_interval = group.interval or scan
        interval_key = f"{CONF_INTERVAL_PREFIX}{group.key}"
        all_key = f"{CONF_ALL_VALUES_PREFIX}{group.key}"
        if user_input is not None:
            interval = int(user_input[CONF_INTERVAL])
            if interval == default_interval:
                options.pop(interval_key, None)
            else:
                options[interval_key] = interval
            if user_input.get(CONF_ALL_VALUES):
                options[all_key] = True
            else:
                options.pop(all_key, None)
            return self.async_create_entry(data=options)
        schema: dict[Any, Any] = {
            vol.Required(
                CONF_INTERVAL, default=options.get(interval_key, default_interval)
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_SCAN_INTERVAL,
                    max=86400,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement="s",
                )
            ),
        }
        if group.generic:
            schema[vol.Required(CONF_ALL_VALUES, default=bool(options.get(all_key)))] = (
                BooleanSelector()
            )
        labels = await self._group_labels([group.key])
        return self.async_show_form(
            step_id="group_edit",
            data_schema=vol.Schema(schema),
            description_placeholders={
                "group": labels[0]["label"],
                "default": str(default_interval),
            },
        )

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

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Value groups, polling interval, firmware channel."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        status: dict[str, str] = runtime.coordinator.group_status if runtime else {}
        errors: dict[str, str] = {}
        if user_input is not None:
            # Sections only group the form; options stay flat.
            options: dict[str, Any] = dict(self.config_entry.options)
            for value in user_input.values():
                if isinstance(value, dict):
                    options.update(value)
            blocked = [
                g for g in options.get(CONF_GROUPS, []) if status.get(g, STATUS_OK) not in SELECTABLE
            ]
            if not blocked:
                options[CONF_GROUPS_OFFERED] = list(GROUPS)
                before = runtime.coordinator.enabled_groups() if runtime else set()
                personal = {g.key for g in CATALOG if g.personal}
                if (set(options.get(CONF_GROUPS, [])) - before) & personal:
                    self._pending = options
                    return await self.async_step_clients_confirm()
                return self.async_create_entry(data=options)
            errors["base"] = "group_unavailable"

        current = self.config_entry.options
        # Offer every group the router has; ones it cannot deliver are marked.
        available = runtime.coordinator.available_groups() if runtime else list(GROUPS)
        enabled = runtime.coordinator.enabled_groups() if runtime else set(GROUPS)
        selected = [
            g
            for g in available
            if g in enabled and status.get(g, STATUS_OK) in SELECTABLE
        ]
        if user_input is not None:
            selected = user_input.get(SECTION_VALUES, {}).get(CONF_GROUPS, selected)
        group_options = await self._group_labels(available)
        return self.async_show_form(
            errors=errors,
            step_id="settings",
            data_schema=vol.Schema(
                {
                    vol.Required(SECTION_VALUES): section(
                        vol.Schema(
                            {
                                vol.Optional(CONF_GROUPS, default=selected): SelectSelector(
                                    SelectSelectorConfig(
                                        options=group_options,
                                        multiple=True,
                                        mode=SelectSelectorMode.LIST,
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
                        and to_float(value) is None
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
