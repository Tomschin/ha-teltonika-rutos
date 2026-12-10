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
    RutosNotSupported,
    RutosPermissionError,
)
from .catalog import (
    CONF_TIER_PREFIX,
    DEFAULT_TIER_SECONDS,
    DEVICE_FIRMWARE,
    FEATURE_ORDER,
    FIRMWARE_GROUPS,
    FIRMWARE_READS,
    FIRMWARE_WRITES,
    GROUP_KEYS,
    GROUPS_BY_KEY,
    MENU_FIRMWARE,
    ROUTER_PATHS,
    SECTION_ROUTER,
    SELECTABLE,
    STATUS_NO_DATA,
    STATUS_NO_PERMISSION,
    STATUS_OK,
    TIER_OPTIONS,
    TIER_ROUTER,
    TIERS,
    enabled_groups,
    firmware_tier,
    group_tier,
    option_section,
    tier_seconds,
)
from .const import (
    CONF_ENDPOINT,
    CONF_INTERVAL_PREFIX,
    CONF_PATH,
    CONF_SCHEME,
    CONF_UNIT,
    CONF_VALUE_TYPE,
    DEFAULT_USERNAME,
    DOMAIN,
    EP_SYSTEM_DEVICE,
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
from .rights import (
    EP_ACLS,
    RIGHTS_NO_READ,
    RIGHTS_NO_WRITE,
    RIGHTS_OK,
    check,
    parse_acls,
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
    """One page: a table of all features (switched on/off and their speed on
    the device pages), then how long each read speed is."""

    def __init__(self) -> None:
        self._tr: dict[str, str] = {}
        # The router user's rights (users/acls/options); None if not readable.
        self._acls: dict[str, set[str]] | None = None

    def _text(self, path: str, default: str) -> str:
        return self._tr.get(f"component.{DOMAIN}.{path}", default)

    async def _load(self) -> None:
        """Translations and the router user's rights (once per dialog)."""
        for category in ("selector", "options"):
            self._tr.update(
                await async_get_translations(
                    self.hass, self.hass.config.language, category, {DOMAIN}
                )
            )
        runtime = getattr(self.config_entry, "runtime_data", None)
        if runtime:
            try:
                self._acls = parse_acls(await runtime.api.get(EP_ACLS))
            except RutosError as err:
                LOGGER.debug("Rights of the router user not readable: %s", err)

    def _speed_name(self, tier: int) -> str:
        """Very fast (10 s)."""
        options = self.config_entry.options
        name = self._text(f"selector.read_speed.options.tier_{tier}", str(tier))
        return f"{name} ({_duration(tier_seconds(options, tier), self._tr)})"

    def _feature_name(self, key: str) -> str:
        """Name from the feature list, without the part in brackets."""
        return self._text(f"selector.groups.options.{key}", key).split(" (")[0]

    def _rights(
        self, reads: tuple[str, ...], writes: tuple[str, ...], readable: bool | None
    ) -> str:
        """Table cell: rights of the router user for a feature."""
        state = check(reads, writes, self._acls, readable).state
        symbol = {RIGHTS_OK: "✓", RIGHTS_NO_WRITE: "⚠", RIGHTS_NO_READ: "✗"}.get(state, "?")
        if state in (RIGHTS_OK, RIGHTS_NO_WRITE, RIGHTS_NO_READ):
            return f"{symbol} {self._text(f'selector.rights.options.short_{state}', '')}".strip()
        return symbol

    def _rows(self) -> list[tuple[str, ...]]:
        """Device, feature, on/off, speed, rights, where in the router."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        coordinator = runtime.coordinator if runtime else None
        status = coordinator.group_status if coordinator else {}
        options = self.config_entry.options
        enabled = enabled_groups(options)
        on, off = self._text("selector.read_speed.options.on", "On"), self._text(
            "selector.read_speed.options.off", "Off"
        )

        def section_name(section: str) -> str:
            return self._text(f"selector.section.options.{section}", section)

        # Firmware updates first.
        fw = firmware_tier(options)
        reads = list(FIRMWARE_READS)
        for key in FIRMWARE_GROUPS:
            reads.extend(GROUPS_BY_KEY[key].endpoints)
        rows = [
            (
                section_name(DEVICE_FIRMWARE),
                self._text("selector.groups.options.firmware", "Firmware updates"),
                off if fw is None else on,
                "" if fw is None else self._speed_name(fw),
                self._rights(tuple(reads), FIRMWARE_WRITES, None),
                "System → Firmware",
            )
        ]
        available = coordinator.available_groups() if coordinator else list(GROUP_KEYS)
        rank = {key: n for n, key in enumerate(FEATURE_ORDER)}
        keys = sorted(
            (k for k in available if GROUPS_BY_KEY[k].menu != MENU_FIRMWARE),
            key=lambda k: (
                option_section(k) != SECTION_ROUTER,
                section_name(option_section(k)).lower(),
                rank.get(k, len(rank)),
            ),
        )
        for key in keys:
            group = GROUPS_BY_KEY[key]
            state = status.get(key, STATUS_OK)
            readable = {STATUS_NO_PERMISSION: False, STATUS_OK: True, STATUS_NO_DATA: True}.get(
                state
            )
            if state not in SELECTABLE:
                switched = self._text(f"selector.group_status.options.{state}", state)
                speed = ""
            else:
                switched = on if key in enabled else off
                speed = "" if group.on_demand else self._speed_name(group_tier(options, group))
            rows.append(
                (
                    section_name(option_section(key)),
                    self._feature_name(key),
                    switched,
                    speed,
                    self._rights(group.endpoints, group.writes, readable),
                    ROUTER_PATHS.get(key, ""),
                )
            )
        return rows

    def _table(self) -> str:
        head = self._text(
            "options.step.init.data.table_head",
            "Device|Feature|Switched|Read speed|Rights|In the router",
        ).split("|")
        lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        lines.extend("| " + " | ".join(row) + " |" for row in self._rows())
        return "\n".join(lines)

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
        """The table, then the read intervals; each speed at least as long as
        the one before."""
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
            description_placeholders={"table": self._table(), **self._users()},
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
