"""Settings on the device pages: each feature can be switched on/off and its
read speed chosen right where its entities are (instead of in the options).

Changing a setting changes the config entry's options; the integration then
reloads (like after the options dialog). The read speed is kept while a
feature is off.
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations

from .catalog import (
    CATALOG,
    MENU_FIRMWARE,
    SECTION_ROUTER,
    SELECTABLE,
    Group,
    option_section,
)
from .const import DOMAIN
from .coordinator import RutosCoordinator
from .entity import RutosEntity, device_info

# Repairs issue asking for consent before devices in the network are tracked.
ISSUE_TRACK_CLIENTS = "track_clients"


def setting_groups(coordinator: RutosCoordinator) -> list[Group]:
    """Features this router can deliver (they get settings on their device)."""
    return [
        g
        for g in CATALOG
        if g.menu != MENU_FIRMWARE and coordinator.group_status.get(g.key) in SELECTABLE
    ]


def alone_on_device(coordinator: RutosCoordinator, group: Group) -> bool:
    """Only feature on its device? Then its settings need no feature name."""
    section = option_section(group.key)
    return sum(option_section(g.key) == section for g in setting_groups(coordinator)) == 1


async def async_feature_names(hass: HomeAssistant) -> dict[str, str]:
    """Short feature names in Home Assistant's language ("Network shares")."""
    texts = await async_get_translations(hass, hass.config.language, "selector", {DOMAIN})
    prefix = f"component.{DOMAIN}.selector.groups.options."
    return {
        key.removeprefix(prefix): text.split(" (")[0]
        for key, text in texts.items()
        if key.startswith(prefix)
    }


def issue_id(entry_id: str, key: str) -> str:
    """Repairs issue of one feature that waits for consent."""
    return f"{ISSUE_TRACK_CLIENTS}_{entry_id}_{key}"


class RutosSettingEntity(RutosEntity):
    """A setting of one feature, on the device the feature's entities are on."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: RutosCoordinator,
        key: str,
        topic: str | None,
        feature: str = "",
    ) -> None:
        super().__init__(coordinator, key)
        self._attr_device_info = device_info(
            coordinator, None if topic == SECTION_ROUTER else topic
        )
        # Not a value of the router: "update entity" has nothing to read.
        self._group = None
        if feature:
            self._attr_translation_placeholders = {"feature": feature}

    @property
    def available(self) -> bool:
        """Settings work while the router is unreachable, too."""
        return True

    @property
    def _options(self) -> dict[str, Any]:
        return dict(self.coordinator.config_entry.options)

    def _save(self, options: dict[str, Any]) -> None:
        """Store the options; the integration reloads with them."""
        self.hass.config_entries.async_update_entry(
            self.coordinator.config_entry, options=options
        )

    def _ask_consent(self, group: Group, name: str) -> None:
        """Personal data (devices in the network): ask in Repairs first."""
        entry = self.coordinator.config_entry
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id(entry.entry_id, group.key),
            is_fixable=True,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_TRACK_CLIENTS,
            translation_placeholders={"router": entry.title, "feature": name},
            data={"entry_id": entry.entry_id, "key": group.key},
        )
