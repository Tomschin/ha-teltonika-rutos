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
    CONF_FIRMWARE_ROUTER,
    CONF_SPEED_PREFIX,
    CONF_TIER_PREFIX,
    DEFAULT_FIRMWARE_TIER,
    DEFAULT_TIER_SECONDS,
    EP_PACKAGES,
    FEATURE_ORDER,
    FIRMWARE_GROUPS,
    FIRMWARE_KEY,
    FIRMWARE_READS,
    FIRMWARE_WRITES,
    GROUP_GNSS,
    GROUP_MODEM_FIRMWARE,
    GROUP_PACKAGES,
    GROUPS_BY_KEY,
    MENU_FIRMWARE,
    OPTION_SECTIONS,
    ROUTER_PATHS,
    SECTION_ROUTER,
    SELECTABLE,
    STATUS_NO_DATA,
    STATUS_NO_PERMISSION,
    STATUS_OK,
    TIER_OPTIONS,
    TIERS,
    default_tier,
    firmware_tier,
    group_tier,
    option_section,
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

FIRMWARE_NOTE = {GROUP_MODEM_FIRMWARE: "modem", GROUP_PACKAGES: "packages"}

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
STEP_MENU_PREFIX = "menu_"
SPEED_OFF = "off"
# On-demand features (speed test): read once, then only when asked.
SPEED_ON = "on"
FIRMWARE_SPEED = f"{CONF_SPEED_PREFIX}{FIRMWARE_KEY}"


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
    """Overview with the router and its sub-devices as in Home Assistant's
    device list; each opens a list of its features with their current
    setting; each feature has its own page. Submitting a page saves at once."""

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
        # The router user's rights (users/acls/options); None if not readable.
        self._acls: dict[str, set[str]] | None = None

    def __getattr__(self, name: str) -> Any:
        """Menu buttons lead to async_step_menu_<menu> / _feature_<key>."""
        key = name.removeprefix(f"async_step_{STEP_FEATURE_PREFIX}")
        if key != name and (key in GROUPS_BY_KEY or key == FIRMWARE_KEY):

            async def feature(user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
                self._feature = key
                return await self.async_step_feature()

            return feature
        menu = name.removeprefix(f"async_step_{STEP_MENU_PREFIX}")
        if menu != name and menu in OPTION_SECTIONS:

            async def show(user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
                return await self._show_menu(menu)

            return show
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
        self._acls = None
        if runtime:
            try:
                self._acls = parse_acls(await runtime.api.get(EP_ACLS))
            except RutosError as err:
                LOGGER.debug("Rights of the router user not readable: %s", err)
        for category in ("selector", "options"):
            self._tr.update(
                await async_get_translations(
                    self.hass, self.hass.config.language, category, {DOMAIN}
                )
            )
        current = self.config_entry.options
        fw_tier = firmware_tier(current)
        draft: dict[str, Any] = {
            SECTION_INTERVALS: {
                f"{CONF_TIER_PREFIX}{n}": str(tier_seconds(current, n)) for n in TIERS
            },
            SECTION_FIRMWARE: {
                CONF_FIRMWARE_CHANNEL: current.get(CONF_FIRMWARE_CHANNEL, DEFAULT_FIRMWARE_CHANNEL),
                CONF_FIRMWARE_ROUTER: bool(current.get(CONF_FIRMWARE_ROUTER, True)),
            },
            FIRMWARE_SPEED: str(fw_tier) if fw_tier else SPEED_OFF,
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

    def _speed(self, key: str) -> str | None:
        """Current speed of a feature, None if not available."""
        assert self._draft is not None
        if key == FIRMWARE_KEY:
            return self._draft[FIRMWARE_SPEED]
        if key not in self._selectable:
            return None
        return self._draft[f"{CONF_SPEED_PREFIX}{key}"]

    def _features(self, section: str) -> list[str]:
        """Features of a device section (firmware groups have their own page)."""
        keys = [
            k
            for k in self._available
            if GROUPS_BY_KEY[k].menu != MENU_FIRMWARE and option_section(k) == section
        ]
        rank = {key: n for n, key in enumerate(FEATURE_ORDER)}
        return sorted(keys, key=lambda k: rank.get(k, len(rank)))

    def _rights(
        self, reads: tuple[str, ...], writes: tuple[str, ...], readable: bool | None
    ) -> str:
        """Box at the bottom of a page: rights needed, and whether they are there."""
        result = check(reads, writes, self._acls, readable)
        kind = {
            RIGHTS_OK: "success",
            RIGHTS_NO_WRITE: "warning",
            RIGHTS_NO_READ: "error",
        }.get(result.state, "info")

        def text(key: str, default: str) -> str:
            return self._text(f"selector.rights.options.{key}", default)

        lines = [f"<b>{text(result.state, result.state)}</b>"]
        lines.append(
            text("needs_read", "Read: {pages}").format(pages=", ".join(result.read_pages))
        )
        if result.write_pages:
            lines.append(
                text("needs_write", "Write: {pages}").format(
                    pages=", ".join(result.write_pages)
                )
            )
        if result.missing:
            lines.append(
                text("missing", "Missing: {pages}").format(pages=", ".join(result.missing))
            )
        if result.state != RIGHTS_OK:
            lines.append(text("where", "Rights: System → Administration → User Settings"))
        return f'<ha-alert alert-type="{kind}">{"<br>".join(lines)}</ha-alert>'

    def _readable(self, key: str) -> bool | None:
        """Could the router read this feature when it was probed?"""
        status = self._status.get(key)
        if status == STATUS_NO_PERMISSION:
            return False
        if status in (STATUS_OK, STATUS_NO_DATA):
            return True
        return None

    def _group_rights(self, key: str) -> str:
        group = GROUPS_BY_KEY[key]
        return self._rights(group.endpoints, group.writes, self._readable(key))

    def _save(self) -> None:
        """Store the draft; the integration reloads with it."""
        assert self._draft is not None
        self.hass.config_entries.async_update_entry(
            self.config_entry, options=self._apply(self._draft, self._selectable)
        )

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Overview: firmware, the router, its sub-devices (sorted by name
        like Home Assistant's device list), then the read intervals."""
        if self._draft is None:
            await self._load()
        # Firmware updates first: the reason most people use this integration.
        menu: dict[str, str] = {
            f"{STEP_FEATURE_PREFIX}{FIRMWARE_KEY}": (
                f"{self._feature_name(FIRMWARE_KEY, True)}: "
                + (
                    self._text("options.step.init.data.fota_off", "Off (FOTA off in the router)")
                    if self._fota_off()
                    else self._speed_label(self._draft[FIRMWARE_SPEED])
                )
            )
        }
        summary = self._text("options.step.init.data.summary", "{on} of {total} on")
        sections = [s for s in OPTION_SECTIONS if self._features(s)]
        sections.sort(key=lambda s: (s != SECTION_ROUTER, self._section_name(s).lower()))
        for name in sections:
            features = self._features(name)
            if len(features) == 1:
                # One feature: no list in between, the button opens its page.
                menu[f"{STEP_FEATURE_PREFIX}{features[0]}"] = (
                    f"{self._section_name(name)}: {self._state(features[0])}"
                )
                continue
            on = sum(self._speed(k) not in (None, SPEED_OFF) for k in features)
            menu[f"{STEP_MENU_PREFIX}{name}"] = (
                f"{self._section_name(name)}: {summary.format(on=on, total=len(features))}"
            )
        menu[SECTION_INTERVALS] = self._text(
            f"options.step.init.menu_options.{SECTION_INTERVALS}", SECTION_INTERVALS
        )
        return self.async_show_menu(step_id="init", menu_options=menu)

    def _state(self, key: str) -> str:
        """Current setting of a feature, as shown on its button."""
        speed = self._speed(key)
        return self._unavailable(key) if speed is None else self._speed_label(speed)

    def _section_name(self, section: str) -> str:
        """Name of a device section, as on its page title."""
        return self._text(f"options.step.{STEP_MENU_PREFIX}{section}.title", section)

    async def _show_menu(self, name: str) -> ConfigFlowResult:
        """Features of one device, each with its current setting."""
        menu: dict[str, str] = {}
        for key in self._features(name):
            menu[f"{STEP_FEATURE_PREFIX}{key}"] = f"{self._feature_name(key, True)}: {self._state(key)}"
        menu["init"] = self._text(f"options.step.{STEP_MENU_PREFIX}{name}.menu_options.init", "Back")
        # One step id per menu: Home Assistant fills no placeholders in
        # menu titles, so each menu has its own fixed title.
        return self.async_show_menu(step_id=f"{STEP_MENU_PREFIX}{name}", menu_options=menu)

    async def _back(self) -> ConfigFlowResult:
        """After a feature page: back to the list it came from."""
        if self._feature == FIRMWARE_KEY:
            return await self.async_step_init()
        section = option_section(self._feature)
        if len(self._features(section)) == 1:
            return await self.async_step_init()
        return await self._show_menu(section)

    async def async_step_feature(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Read speed and the other settings of one feature."""
        assert self._draft is not None
        key = self._feature
        if key == FIRMWARE_KEY:
            return await self._firmware(user_input)
        group = GROUPS_BY_KEY[key]
        speed_key = f"{CONF_SPEED_PREFIX}{key}"
        values_key = f"{SECTION_GROUP_PREFIX}{key}"
        all_key = f"{CONF_ALL_VALUES_PREFIX}{key}"
        if user_input is not None:
            if key in self._selectable:
                speed = user_input[CONF_SPEED]
                self._draft[speed_key] = speed
                values = self._draft[values_key]
                values[all_key] = group.offers_all_values and bool(
                    user_input.get(CONF_ALL_VALUES)
                )
                if key == GROUP_GNSS:
                    values[CONF_HOME_FOLLOWS_GPS] = bool(user_input.get(CONF_HOME_FOLLOWS_GPS))
                if (
                    group.personal
                    and speed != SPEED_OFF
                    and key not in self._enabled
                    and not self._consented
                ):
                    return await self.async_step_clients_confirm()
                self._save()
            return await self._back()

        name = self._feature_name(key)
        if path := ROUTER_PATHS.get(key):
            where = self._text("options.step.init.data.router_path", "In the router: {path}")
            name = f"{name}\n\n{where.format(path=path)}"
        placeholders = {
            "name": self._feature_name(key, True),
            "about": name,
            "rights": self._group_rights(key),
        }
        if key not in self._selectable:
            placeholders["about"] = f"{name}\n\n{self._unavailable(key)}."
            return self.async_show_form(
                step_id="feature",
                data_schema=vol.Schema({}),
                description_placeholders=placeholders,
            )
        speeds = [SPEED_OFF, SPEED_ON] if group.on_demand else None
        schema: dict[Any, Any] = {
            vol.Required(CONF_SPEED, default=self._draft[speed_key]): self._speed_selector(speeds)
        }
        values = self._draft[values_key]
        if key == GROUP_GNSS:
            schema[
                vol.Required(CONF_HOME_FOLLOWS_GPS, default=values[CONF_HOME_FOLLOWS_GPS])
            ] = BooleanSelector()
        if group.offers_all_values:
            schema[vol.Required(CONF_ALL_VALUES, default=values[all_key])] = BooleanSelector()
        return self.async_show_form(
            step_id="feature",
            data_schema=vol.Schema(schema),
            description_placeholders=placeholders,
        )

    def _speed_selector(self, speeds: list[str] | None = None) -> SelectSelector:
        """Off and the six speeds with their length."""
        speeds = speeds or [SPEED_OFF, *(str(n) for n in TIERS)]
        return SelectSelector(
            SelectSelectorConfig(
                options=[SelectOptionDict(value=s, label=self._speed_label(s)) for s in speeds],
                mode=SelectSelectorMode.DROPDOWN,
            )
        )

    def _firmware_groups(self) -> list[str]:
        """Modem firmware and packages, if this router can deliver them."""
        return [g for g in FIRMWARE_GROUPS if g in self._selectable]

    async def _firmware(self, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        """One page for all updates: how often to look, and for what."""
        assert self._draft is not None
        section = self._draft[SECTION_FIRMWARE]
        groups = self._firmware_groups()
        if user_input is not None:
            speed = user_input[CONF_SPEED]
            self._draft[FIRMWARE_SPEED] = speed
            # FOTA off: the ticks are not shown; keep what was set.
            if CONF_FIRMWARE_ROUTER in user_input:
                section[CONF_FIRMWARE_ROUTER] = bool(user_input[CONF_FIRMWARE_ROUTER])
            for key in groups:
                if key not in user_input:
                    continue
                on = speed != SPEED_OFF and bool(user_input.get(key))
                self._draft[f"{CONF_SPEED_PREFIX}{key}"] = speed if on else SPEED_OFF
            self._save()
            return await self._back()
        schema: dict[Any, Any] = {
            vol.Required(CONF_SPEED, default=self._draft[FIRMWARE_SPEED]): self._speed_selector(),
        }
        prefix = "options.step.firmware_updates.data"
        # Explanations go below the switches (data_description); only what
        # cannot be ticked is said above them.
        notes: list[str] = []
        fota_off = self._fota_off()
        if fota_off:
            # The router does not look for anything: no ticks that would
            # suggest otherwise.
            notes.append(
                '<ha-alert alert-type="warning">'
                + self._text(f"{prefix}.fota_off", "FOTA is off in the router.")
                + "</ha-alert>"
            )
        else:
            schema[
                vol.Required(CONF_FIRMWARE_ROUTER, default=section[CONF_FIRMWARE_ROUTER])
            ] = BooleanSelector()
            for key in groups:
                schema[vol.Required(key, default=self._speed(key) != SPEED_OFF)] = (
                    BooleanSelector()
                )
        for key in FIRMWARE_GROUPS:
            if key in self._available and key not in groups:
                notes.append(
                    self._text(f"{prefix}.{FIRMWARE_NOTE[key]}_none", "-").format(
                        reason=self._unavailable(key)
                    )
                )
        reads = list(FIRMWARE_READS)
        for key in FIRMWARE_GROUPS:
            if key in self._available:
                reads.extend(GROUPS_BY_KEY[key].endpoints)
        return self.async_show_form(
            step_id=SECTION_FIRMWARE,
            data_schema=vol.Schema(schema),
            description_placeholders={
                "channel": self._channel(),
                "packages": self._packages(),
                "notes": "".join(f"{n}\n\n" for n in notes),
                "rights": self._rights(tuple(reads), FIRMWARE_WRITES, None),
            },
        )

    def _fota_off(self) -> bool:
        """FOTA switched off in the router: nothing is looked for."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        data = runtime.firmware.data if runtime else None
        return bool(data and data.fota and data.fota.enabled is False)

    def _channel(self) -> str:
        """The router's FOTA setting: off, stable or latest (display only)."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        data = runtime.firmware.data if runtime else None
        fota = data.fota if data else None
        prefix = "options.step.firmware_updates.data"
        if fota is None:
            return self._text(f"{prefix}.channel_unknown", "unknown")
        if fota.enabled is False:
            return self._text(f"{prefix}.channel_off", "FOTA is off in the router")
        channel = "latest" if fota.latest else "stable"
        return self._text(f"selector.firmware_channel.options.{channel}", channel)

    def _packages(self) -> str:
        """Installed packages whose updates are checked, one per line."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        data = runtime.coordinator.data if runtime else None
        packages = data.raw.get(EP_PACKAGES) if data else None
        names = sorted(
            str(p.get("tlt_name") or p["package"])
            for p in packages or []
            if isinstance(p, dict) and p.get("package") and p.get("installed_version")
        )
        if not names:
            return self._text("options.step.firmware_updates.data.no_packages", "-")
        return "\n".join(f"- {n}" for n in names)

    async def async_step_firmware_updates(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Submit of the firmware page."""
        self._feature = FIRMWARE_KEY
        return await self._firmware(user_input)

    async def async_step_read_intervals(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """How long each read speed is; each at least as long as the one before."""
        assert self._draft is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            previous = 0
            for n in TIERS:
                name = f"{CONF_TIER_PREFIX}{n}"
                seconds = int(user_input[name])
                if seconds < previous:
                    errors[name] = "tier_order"
                previous = max(previous, seconds)
            if not errors:
                self._draft[SECTION_INTERVALS] = dict(user_input)
                self._save()
                return await self.async_step_init()
        chosen = user_input or self._draft[SECTION_INTERVALS]
        schema: dict[Any, Any] = {}
        for n in TIERS:
            name = f"{CONF_TIER_PREFIX}{n}"
            seconds = int(chosen[name])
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
            step_id=SECTION_INTERVALS, data_schema=vol.Schema(schema), errors=errors
        )

    def _apply(self, user_input: dict[str, Any], selectable: list[str]) -> dict[str, Any]:
        """Flat options from the pages; speeds only stored if they differ from
        the default."""
        options: dict[str, Any] = {
            k: v
            for k, v in self.config_entry.options.items()
            # Older versions: general interval and per-feature seconds.
            if k != CONF_SCAN_INTERVAL and not k.startswith(CONF_INTERVAL_PREFIX)
        }
        options.update(user_input.get(SECTION_FIRMWARE) or {})
        fw_speed = user_input.get(FIRMWARE_SPEED, str(DEFAULT_FIRMWARE_TIER))
        fw_tier = 0 if fw_speed == SPEED_OFF else int(fw_speed)
        if fw_tier == DEFAULT_FIRMWARE_TIER:
            options.pop(FIRMWARE_SPEED, None)
        else:
            options[FIRMWARE_SPEED] = fw_tier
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
            if values.get(all_key) and group.offers_all_values:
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
        it the feature stays off."""
        assert self._draft is not None
        if user_input is not None:
            if user_input.get(CONF_CONFIRM):
                self._consented = True
                self._save()
            else:
                self._draft[f"{CONF_SPEED_PREFIX}{self._feature}"] = SPEED_OFF
            return await self._back()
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
