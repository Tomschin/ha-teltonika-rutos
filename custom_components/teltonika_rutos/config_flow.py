"""Config flow for Teltonika RutOS."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section as form_section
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
)
from .catalog import (
    CONF_AREA,
    CONF_AREAS,
    PERSONAL_AREAS,
    SCAN_OPTIONS,
    SECTION_SYSTEM,
    SECTIONS,
    SUBENTRY_FEATURE,
    area_section,
    available_areas,
    scan_seconds,
    section_data,
    section_subentry,
    selected_areas,
    subentry_areas,
)
from .const import (
    CONF_SCHEME,
    DEFAULT_USERNAME,
    DOMAIN,
    EP_SYSTEM_DEVICE,
    LOGGER,
)
from .estimate import count_entities
from .parse import parse_default_gateway, parse_device
from .probe import Probe, async_probe

# Address of a Teltonika router out of the box.
FALLBACK_HOST = "192.168.1.1"
CONF_CONSENT = "consent"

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


async def _validate(
    hass: HomeAssistant, data: Mapping[str, Any], probe: bool = False
) -> dict[str, Any]:
    """Log in, read identity (and, for a new router, what it can deliver).
    Returns extra data for the entry."""
    api = RutosApi(
        async_get_clientsession(hass, verify_ssl=data.get(CONF_VERIFY_SSL, False)),
        data[CONF_HOST],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        verify_ssl=data.get(CONF_VERIFY_SSL, False),
    )
    scheme = await api.async_detect_scheme()
    info = parse_device(await api.get(EP_SYSTEM_DEVICE))
    found = await async_probe(api) if probe else None
    await api.async_logout()
    unique = info.serial or (format_mac(info.mac) if info.mac else None) or data[CONF_HOST]
    title = info.name or info.model or data[CONF_HOST]
    return {"scheme": scheme, "unique_id": str(unique), "title": title, "probe": found}


async def _texts(hass: HomeAssistant) -> dict[str, str]:
    return await async_get_translations(hass, hass.config.language, "selector", {DOMAIN})


def _area_name(tr: Mapping[str, str], area: str) -> str:
    return tr.get(f"component.{DOMAIN}.selector.section.options.{area}", area)


def _count(probe: Probe, area: str) -> int:
    return count_entities(area, probe.status, probe.responses)


def _section_name(tr: Mapping[str, str], section_key: str) -> str:
    return tr.get(f"component.{DOMAIN}.selector.words.options.{section_key}", section_key)


def _in_page_order(tr: Mapping[str, str], areas: list[str]) -> list[str]:
    """Features as Home Assistant lists them on the integration page: groups
    and devices sorted by name."""
    return sorted(
        areas, key=lambda a: (_section_name(tr, area_section(a)).casefold(), _area_name(tr, a).casefold())
    )


def _area_selector(tr: Mapping[str, str], areas: list[str], multiple: bool) -> SelectSelector:
    """Features to pick, each with a short note on what it brings."""
    hint = f"component.{DOMAIN}.selector.area_hint.options"
    return SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(
                    value=a,
                    label=f"{_area_name(tr, a)} – {tr[f'{hint}.{a}']}"
                    if f"{hint}.{a}" in tr
                    else _area_name(tr, a),
                )
                for a in _in_page_order(tr, areas)
            ],
            multiple=multiple,
            mode=SelectSelectorMode.LIST,
        )
    )


def _section_subentry(tr: Mapping[str, str], section: str, areas: list[str]) -> dict[str, Any]:
    """Subentry of a section with its features."""
    return {
        # Each group is its own subentry type (System, Connectivity, Home network).
        "subentry_type": section,
        "title": _section_name(tr, section),
        "data": section_data(section, areas),
        "unique_id": section,
    }


class RutosConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._new: dict[str, Any] = {}
        self._areas: list[str] = []

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Features can be added (and deleted) on the integration page."""
        return {SUBENTRY_FEATURE: RutosFeatureFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for host and credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                result = await _validate(self.hass, user_input, probe=True)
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
                self._new = {
                    "title": result["title"],
                    "data": {**user_input, CONF_SCHEME: result["scheme"]},
                    "probe": result["probe"],
                }
                return await self.async_step_features()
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

    async def async_step_features(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Checklist of the features, nothing ticked."""
        if user_input is not None:
            self._areas = [
                a
                for key in SECTIONS
                for a in (user_input.get(key) or {}).get(CONF_AREAS, [])
            ]
            return await self.async_step_summary()
        probe = self._new["probe"]
        tr = await _texts(self.hass)
        available = available_areas(probe.status)
        # One heading per group, in the order of the integration page.
        schema: dict[Any, Any] = {}
        for key in sorted(SECTIONS, key=lambda s: _section_name(tr, s).casefold()):
            areas = [a for a in SECTIONS[key] if a in available]
            if areas:
                schema[vol.Required(key)] = form_section(
                    vol.Schema(
                        {
                            vol.Optional(CONF_AREAS, default=[]): _area_selector(
                                tr, areas, multiple=True
                            )
                        }
                    ),
                    {"collapsed": False},
                )
        return self.async_show_form(step_id="features", data_schema=vol.Schema(schema))

    async def async_step_summary(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """How many entities that makes; consent for presence detection."""
        probe = self._new["probe"]
        personal = [a for a in self._areas if a in PERSONAL_AREAS]
        tr = await _texts(self.hass)
        if user_input is not None:
            consent = user_input.get(CONF_CONSENT, False)
            chosen = [a for a in self._areas if consent or a not in PERSONAL_AREAS]
            # System holds the router itself, so it is always there.
            subentries = [
                _section_subentry(tr, section, [a for a in chosen if a in areas])
                for section, areas in SECTIONS.items()
                if section == SECTION_SYSTEM or set(chosen) & set(areas)
            ]
            return self.async_create_entry(
                title=self._new["title"], data=self._new["data"], subentries=subentries
            )
        schema: dict[Any, Any] = {}
        if personal:
            schema[vol.Required(CONF_CONSENT, default=False)] = BooleanSelector()
        return self.async_show_form(
            step_id="summary_presence" if personal else "summary",
            data_schema=vol.Schema(schema),
            description_placeholders={
                "count": str(sum(_count(probe, a) for a in self._areas)),
                "total": str(sum(_count(probe, a) for a in available_areas(probe.status))),
            },
        )

    async def async_step_summary_presence(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The summary with the consent box."""
        return await self.async_step_summary(user_input)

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


class RutosFeatureFlow(ConfigSubentryFlow):
    """"Add feature": one of the features not added yet."""

    def __init__(self) -> None:
        self._probe: Probe | None = None
        self._area = ""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Pick the feature."""
        entry = self._get_entry()
        if user_input is not None:
            self._area = user_input[CONF_AREA]
            if self._area in PERSONAL_AREAS:
                return await self.async_step_consent()
            return await self._async_add()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        # The answers from the last start are enough; ask only if there are none.
        self._probe = entry.runtime_data.coordinator.cached_probe()
        if self._probe is None:
            try:
                self._probe = await async_probe(entry.runtime_data.api)
            except RutosError:
                return self.async_abort(reason="cannot_connect")
        added = selected_areas(entry)
        missing = [a for a in available_areas(self._probe.status) if a not in added]
        if not missing:
            return self.async_abort(reason="all_added")
        selector = _area_selector(await _texts(self.hass), missing, multiple=False)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_AREA): selector}),
        )

    async def async_step_consent(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Devices of other people: only with consent."""
        if user_input is not None:
            if not user_input.get(CONF_CONSENT):
                return self.async_abort(reason="no_consent")
            return await self._async_add()
        return self.async_show_form(
            step_id="consent",
            data_schema=vol.Schema(
                {vol.Required(CONF_CONSENT, default=False): BooleanSelector()}
            ),
        )

    async def _async_add(self) -> SubentryFlowResult:
        entry = self._get_entry()
        section = area_section(self._area)
        group = section_subentry(entry, section)
        if group is not None:
            # Joins its section; the entry reloads.
            self.hass.config_entries.async_update_subentry(
                entry,
                group,
                data=section_data(section, [*subentry_areas(group.data), self._area]),
            )
            return self.async_abort(
                reason="added_to_group", description_placeholders={"group": group.title}
            )
        # A new group: its subentry type gives the line under its name, so it
        # is added here instead of as a subentry of this flow's type.
        data = _section_subentry(await _texts(self.hass), section, [self._area])
        self.hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=MappingProxyType(data["data"]),
                subentry_type=data["subentry_type"],
                title=data["title"],
                unique_id=data["unique_id"],
            ),
        )
        return self.async_abort(
            reason="added_to_group", description_placeholders={"group": data["title"]}
        )


class RutosOptionsFlow(OptionsFlow):
    """One setting: how often the router is read."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The read interval."""
        if user_input is not None:
            options = {
                k: v
                for k, v in self.config_entry.options.items()
                # Read speeds of older versions.
                if not k.startswith(("tier_", "speed_", "interval_"))
            }
            options[CONF_SCAN_INTERVAL] = int(user_input[CONF_SCAN_INTERVAL])
            return self.async_create_entry(data=options)
        tr = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        current = scan_seconds(self.config_entry.options)
        choices = [
            SelectOptionDict(value=str(v), label=_duration(v, tr))
            for v in sorted({*SCAN_OPTIONS, current})
        ]
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=str(current)): SelectSelector(
                        SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )
