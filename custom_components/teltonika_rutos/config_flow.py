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
CONF_SPEED = "speed"
CONF_ALL_VALUES = "all_values"
SECTION_INTERVALS = "read_intervals"
SECTION_FIRMWARE = "firmware_updates"
SECTION_GROUP_PREFIX = "group_"
STEP_FEATURE_PREFIX = "feature_"
STEP_SAVE = "save"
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
    """A menu page with one button per feature (its label shows the current
    read speed), a page per feature, the length of each speed and the
    firmware channel. Nothing is stored before "Save and close"."""

    def __init__(self) -> None:
        # Form values of all pages, in the shape _apply() reads.
        self._draft: dict[str, Any] | None = None
        self._tr: dict[str, str] = {}
        self._status: dict[str, str] = {}
        self._available: list[str] = []
        self._selectable: list[str] = []
        self._enabled: set[str] = set()
        self._consented = False
        self._feature = ""

    def __getattr__(self, name: str) -> Any:
        """Menu buttons lead to async_step_feature_<key>."""
        key = name.removeprefix(f"async_step_{STEP_FEATURE_PREFIX}")
        if key != name and key in GROUPS_BY_KEY:

            async def step(user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
                self._feature = key
                return await self.async_step_feature()

            return step
        raise AttributeError(name)

    async def _load(self) -> None:
        """Read the current options into the draft (once per dialog)."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        self._status = runtime.coordinator.group_status if runtime else {}
        self._available = runtime.coordinator.available_groups() if runtime else list(GROUPS)
        self._selectable = [
            g for g in self._available if self._status.get(g, STATUS_OK) in SELECTABLE
        ]
        self._enabled = runtime.coordinator.enabled_groups() if runtime else set(GROUPS)
        for category in ("selector", "options"):
            self._tr.update(
                await async_get_translations(
                    self.hass, self.hass.config.language, category, {DOMAIN}
                )
            )
        current = self.config_entry.options
        draft: dict[str, Any] = {
            SECTION_INTERVALS: {
                f"{CONF_TIER_PREFIX}{n}": str(tier_seconds(current, n)) for n in TIERS
            },
            SECTION_FIRMWARE: {
                CONF_FIRMWARE_CHANNEL: current.get(CONF_FIRMWARE_CHANNEL, DEFAULT_FIRMWARE_CHANNEL)
            },
        }
        for key in self._selectable:
            group = GROUPS_BY_KEY[key]
            if key not in self._enabled:
                speed = SPEED_OFF
            elif group.on_demand:
                speed = SPEED_ON
            else:
                speed = str(group_tier(current, group))
            draft[f"{CONF_SPEED_PREFIX}{key}"] = speed
            all_key = f"{CONF_ALL_VALUES_PREFIX}{key}"
            values = {all_key: bool(current.get(all_key))}
            if key == GROUP_GNSS:
                values[CONF_HOME_FOLLOWS_GPS] = bool(current.get(CONF_HOME_FOLLOWS_GPS))
            draft[f"{SECTION_GROUP_PREFIX}{key}"] = values
        self._draft = draft

    def _text(self, path: str, default: str) -> str:
        return self._tr.get(f"component.{DOMAIN}.{path}", default)

    def _speed_name(self, name: str) -> str:
        return self._text(f"selector.read_speed.options.{name}", name)

    def _seconds(self, tier: int) -> int:
        assert self._draft is not None
        return int(self._draft[SECTION_INTERVALS][f"{CONF_TIER_PREFIX}{tier}"])

    def _speed_label(self, speed: str) -> str:
        """Off / On / Fast (1 min)."""
        if speed in (SPEED_OFF, SPEED_ON):
            return self._speed_name(speed)
        tier = int(speed)
        return f"{self._speed_name(f'tier_{tier}')} ({_duration(self._seconds(tier), self._tr)})"

    def _unavailable(self, key: str) -> str:
        state = self._status.get(key, STATUS_OK)
        reason = self._text(f"selector.group_status.options.{state}", state)
        return f"{self._speed_name('unavailable')}: {reason}"

    def _feature_name(self, key: str, short: bool = False) -> str:
        """Name from the feature list; short drops the part in brackets."""
        name = self._text(f"selector.groups.options.{key}", key)
        return name.split(" (")[0] if short else name

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Overview: one button per feature with its current speed."""
        if self._draft is None:
            await self._load()
        assert self._draft is not None
        menu: dict[str, str] = {}
        for key in self._available:
            if key in self._selectable:
                state = self._speed_label(self._draft[f"{CONF_SPEED_PREFIX}{key}"])
            else:
                state = self._unavailable(key)
            menu[f"{STEP_FEATURE_PREFIX}{key}"] = f"{self._feature_name(key, True)}: {state}"
        for step in (SECTION_INTERVALS, SECTION_FIRMWARE, STEP_SAVE):
            menu[step] = self._text(f"options.step.init.menu_options.{step}", step)
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_feature(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Read speed and the other settings of one feature."""
        assert self._draft is not None
        key = self._feature
        group = GROUPS_BY_KEY[key]
        speed_key = f"{CONF_SPEED_PREFIX}{key}"
        values_key = f"{SECTION_GROUP_PREFIX}{key}"
        all_key = f"{CONF_ALL_VALUES_PREFIX}{key}"
        if user_input is not None:
            if key in self._selectable:
                speed = user_input[CONF_SPEED]
                self._draft[speed_key] = speed
                values = self._draft[values_key]
                values[all_key] = bool(user_input.get(CONF_ALL_VALUES))
                if key == GROUP_GNSS:
                    values[CONF_HOME_FOLLOWS_GPS] = bool(user_input.get(CONF_HOME_FOLLOWS_GPS))
                if (
                    group.personal
                    and speed != SPEED_OFF
                    and key not in self._enabled
                    and not self._consented
                ):
                    return await self.async_step_clients_confirm()
            return await self.async_step_init()

        name = self._feature_name(key)
        if key not in self._selectable:
            return self.async_show_form(
                step_id="feature",
                data_schema=vol.Schema({}),
                description_placeholders={
                    "name": self._feature_name(key, True),
                    "about": f"{name}\n\n{self._unavailable(key)}.",
                },
            )
        if group.on_demand:
            speeds = [SPEED_OFF, SPEED_ON]
        else:
            speeds = [SPEED_OFF, *(str(n) for n in TIERS)]
        schema: dict[Any, Any] = {
            vol.Required(CONF_SPEED, default=self._draft[speed_key]): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=s, label=self._speed_label(s)) for s in speeds
                    ],
                    mode=SelectSelectorMode.LIST,
                )
            )
        }
        values = self._draft[values_key]
        if key == GROUP_GNSS:
            schema[
                vol.Required(CONF_HOME_FOLLOWS_GPS, default=values[CONF_HOME_FOLLOWS_GPS])
            ] = BooleanSelector()
        if group.generic:
            schema[vol.Required(CONF_ALL_VALUES, default=values[all_key])] = BooleanSelector()
        return self.async_show_form(
            step_id="feature",
            data_schema=vol.Schema(schema),
            description_placeholders={"name": self._feature_name(key, True), "about": name},
        )

    async def async_step_read_intervals(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """How long each read speed is."""
        assert self._draft is not None
        if user_input is not None:
            self._draft[SECTION_INTERVALS] = dict(user_input)
            return await self.async_step_init()
        schema: dict[Any, Any] = {}
        for n in TIERS:
            seconds = self._seconds(n)
            values = sorted({*TIER_CHOICES, seconds})
            schema[vol.Required(f"{CONF_TIER_PREFIX}{n}", default=str(seconds))] = SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=str(v), label=_duration(v, self._tr))
                        for v in values
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        return self.async_show_form(step_id=SECTION_INTERVALS, data_schema=vol.Schema(schema))

    async def async_step_firmware_updates(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Which firmware is offered as an update."""
        assert self._draft is not None
        if user_input is not None:
            self._draft[SECTION_FIRMWARE] = dict(user_input)
            return await self.async_step_init()
        channel = self._draft[SECTION_FIRMWARE][CONF_FIRMWARE_CHANNEL]
        return self.async_show_form(
            step_id=SECTION_FIRMWARE,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_FIRMWARE_CHANNEL, default=channel): SelectSelector(
                        SelectSelectorConfig(
                            options=FIRMWARE_CHANNELS,
                            mode=SelectSelectorMode.LIST,
                            translation_key=CONF_FIRMWARE_CHANNEL,
                        )
                    ),
                }
            ),
        )

    async def async_step_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Store everything and close."""
        assert self._draft is not None
        return self.async_create_entry(data=self._apply(self._draft, self._selectable))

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
        """Explicit consent before tracking other people's devices. Without
        it the feature goes back to off."""
        assert self._draft is not None
        if user_input is not None:
            if user_input.get(CONF_CONFIRM):
                self._consented = True
            else:
                self._draft[f"{CONF_SPEED_PREFIX}{self._feature}"] = SPEED_OFF
            return await self.async_step_init()
        return self.async_show_form(
            step_id="clients_confirm",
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
