"""Firmware update entity for Teltonika RutOS (FOTA)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.translation import async_get_exception_message
from homeassistant.helpers.update_coordinator import CoordinatorEntity

try:  # Warnings in the update dialog: Home Assistant 2026.12 and newer.
    from homeassistant.components.update import (
        RELEASE_NOTES_MESSAGE_DO_NOT_INTERRUPT,
        UpdateReleaseNotesMessage,
        UpdateReleaseNotesMessageSeverity,
    )
except ImportError:  # pragma: no cover - older Home Assistant
    RELEASE_NOTES_MESSAGE_DO_NOT_INTERRUPT = None

from . import RutosConfigEntry
from .api import RutosConnectionError, RutosError, RutosNoData, RutosPermissionError
from .catalog import (
    DEVICE_FIRMWARE,
    EP_MODEM_FW,
    EP_MODEM_FW_UPDATES,
    EP_PACKAGES,
    GROUP_PACKAGES,
)
from .const import (
    CHANNEL_LATEST,
    DEFAULT_FIRMWARE_CHANNEL,
    DOMAIN,
    EP_FW_FOTA_DOWNLOAD,
    EP_FW_PROGRESS,
    EP_FW_UPGRADE,
    EP_MODEM_FOTA_DOWNLOAD,
    EP_MODEM_PROGRESS,
    FOTA_DOWNLOAD_TIMEOUT,
    FOTA_POLL_INTERVAL,
    FOTA_REBOOT_TIMEOUT,
    LOGGER,
    MODEM_POLL_INTERVAL,
    MODEM_UPDATE_TIMEOUT,
)
from .coordinator import FirmwareCoordinator, RutosCoordinator
from .entity import RutosEntity, by_area, device_info, suggest_entity_id
from .parse import (
    MODEM_UPDATE_RUNNING,
    parse_modem_progress,
    parse_progress,
    version_tuple,
)

PARALLEL_UPDATES = 1

_DONE_STATES = {"done", "finished", "complete", "completed", "downloaded", "success", "succeeded"}
_FAIL_STATES = {"error", "failed", "fail", "aborted", "canceled", "cancelled"}
WIKI_URL = "https://wiki.teltonika-networks.com/view"


def _warnings(*keys: str) -> tuple[Any, ...]:
    """Warnings shown above the Install button (entity.update.
    release_notes_messages.<key> in strings.json), plus Home Assistant's own
    "do not interrupt". Empty on Home Assistant before 2026.12."""
    if RELEASE_NOTES_MESSAGE_DO_NOT_INTERRUPT is None:
        return ()
    return (
        *(
            UpdateReleaseNotesMessage(
                translation_domain=DOMAIN,
                translation_key=key,
                severity=UpdateReleaseNotesMessageSeverity.WARNING,
            )
            for key in keys
        ),
        RELEASE_NOTES_MESSAGE_DO_NOT_INTERRUPT,
    )


# The dialog only shows the warnings of entities with release notes.
_INSTALL_FEATURES = (
    UpdateEntityFeature.INSTALL
    | UpdateEntityFeature.PROGRESS
    | (
        UpdateEntityFeature.RELEASE_NOTES
        if RELEASE_NOTES_MESSAGE_DO_NOT_INTERRUPT is not None
        else UpdateEntityFeature(0)
    )
)


class _WithWarnings(UpdateEntity):
    """Update entity whose dialog shows warnings (no release notes text)."""

    async def async_release_notes(self) -> str | None:
        """No release notes text; the dialog shows the warnings only."""
        return None


class RutosFirmwareUpdate(CoordinatorEntity[FirmwareCoordinator], _WithWarnings):
    """Router firmware, updated through Teltonika's FOTA server."""

    _attr_has_entity_name = True
    _attr_translation_key = "firmware"
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_supported_features = _INSTALL_FEATURES
    _attr_release_notes_messages = _warnings("router_restarts")

    def __init__(self, firmware: FirmwareCoordinator, router: RutosCoordinator) -> None:
        super().__init__(firmware)
        self._router = router
        self.area = DEVICE_FIRMWARE
        base = firmware.config_entry.unique_id or firmware.config_entry.entry_id
        self._attr_unique_id = f"{base}_firmware"
        self._attr_device_info = device_info(router, DEVICE_FIRMWARE)
        self._router_firmware: str | None = None

    async def async_prepare_to_add_to_hass(self) -> None:
        await super().async_prepare_to_add_to_hass()
        suggest_entity_id(self, self._router)

    async def async_added_to_hass(self) -> None:
        """Also follow the router's own status (read every minute)."""
        await super().async_added_to_hass()
        self._router_firmware = self._router_reported()
        self.async_on_remove(self._router.async_add_listener(self._router_updated))

    def _router_reported(self) -> str | None:
        data = self._router.data
        return data.device.firmware if data and data.device.firmware else None

    @callback
    def _router_updated(self) -> None:
        """The router reports another firmware (updated, here or elsewhere):
        ask FOTA again right away instead of in up to 6 hours."""
        reported = self._router_reported()
        if reported and self._router_firmware and reported != self._router_firmware:
            LOGGER.info("Router firmware changed to %s; checking for updates", reported)
            self.hass.async_create_task(self.coordinator.async_request_refresh())
        if reported:
            self._router_firmware = reported
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        """Available while the router answers; a failed FOTA check only means
        "no news about updates", the installed version is still known."""
        return self._router.last_update_success

    @property
    def release_url(self) -> str:
        """Model-specific firmware page in the Teltonika wiki."""
        data = self._router.data
        model = data.device.model if data else None
        if model and model.isalnum():
            return f"{WIKI_URL}/{model.upper()}_Firmware_Downloads"
        return f"{WIKI_URL}/Firmware_Downloads"

    @property
    def title(self) -> str:
        """Firmware name including the selected channel."""
        return f"RutOS ({self._channel})"

    @property
    def release_summary(self) -> str | None:
        """The channel offered and where to change it; a warning for latest."""
        data = self.coordinator.data
        if data and data.fota and data.fota.enabled is False:
            key = "fota_off"
        elif self._channel == CHANNEL_LATEST:
            key = "channel_latest"
        else:
            key = "channel_stable"
        return async_get_exception_message(DOMAIN, key)

    @property
    def _channel(self) -> str:
        data = self.coordinator.data
        return data.channel if data else DEFAULT_FIRMWARE_CHANNEL

    @property
    def installed_version(self) -> str | None:
        """Running firmware (router status, read every minute; FOTA check as fallback)."""
        if reported := self._router_reported():
            return reported
        if self.coordinator.data and self.coordinator.data.installed:
            return self.coordinator.data.installed
        return None

    @property
    def latest_version(self) -> str | None:
        """Newest firmware offered by FOTA."""
        return self.coordinator.data.latest if self.coordinator.data else None

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Compare by numeric part only (``RUTC_R_00.07.24.8`` vs ``R_00.07.24.8``)."""
        latest = version_tuple(latest_version)
        installed = version_tuple(installed_version)
        if latest is None or installed is None:
            return latest_version != installed_version
        return latest > installed

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        """Download via FOTA, then flash keeping the configuration."""
        api = self.coordinator.api
        before = self.installed_version
        self._attr_in_progress = True
        self._attr_update_percentage = None
        self.async_write_ha_state()
        try:
            try:
                # Payload per Teltonika: {"data": {"type": "stable"}}.
                await api.post(EP_FW_FOTA_DOWNLOAD, {"data": {"type": self._channel}})
            except RutosNoData as err:
                # "[7] No update is available": the router already runs it, or
                # its FOTA answer changed since our last check.
                LOGGER.debug("FOTA download: %s", err)
                await self.coordinator.async_request_refresh()
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="firmware_no_update"
                ) from err
            except RutosPermissionError as err:
                LOGGER.debug("FOTA download refused: %s", err)
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="firmware_permission_denied",
                ) from err
            except RutosError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="fota_download_failed",
                    translation_placeholders={"error": str(err)},
                ) from err

            await self._wait_for_download()

            try:
                await api.post(EP_FW_UPGRADE, {"data": {"keep_settings": "1"}})
            except RutosConnectionError:
                # Router dropped the connection because it started flashing.
                LOGGER.debug("Connection closed after upgrade request (expected)")
            except RutosPermissionError as err:
                LOGGER.debug("Upgrade refused: %s", err)
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="firmware_permission_denied",
                ) from err
            except RutosError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="upgrade_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            LOGGER.info("Firmware upgrade started on %s; router will reboot", self.name)
            # Stay "in progress" while the router flashes and reboots, so the
            # old version is not offered again in the meantime.
            self._attr_update_percentage = None
            self.async_write_ha_state()
            await self._wait_for_reboot(before)
        finally:
            self._attr_in_progress = False
            self._attr_update_percentage = None
            self.async_write_ha_state()
        await self.coordinator.async_request_refresh()

    async def _wait_for_reboot(self, before: str | None) -> None:
        """Wait until the router answers again with another firmware."""
        deadline = time.monotonic() + FOTA_REBOOT_TIMEOUT
        while time.monotonic() < deadline:
            await asyncio.sleep(15)
            reported = self._router_reported()
            if self._router.last_update_success and reported and reported != before:
                LOGGER.info("Router is back with firmware %s", reported)
                return
        LOGGER.warning(
            "Router did not report a new firmware within %s minutes",
            FOTA_REBOOT_TIMEOUT // 60,
        )

    async def _wait_for_download(self) -> None:
        """Poll FOTA progress until the new image is downloaded.

        The progress endpoint keeps reporting the *previous* run (e.g.
        ``succeeded`` / ``100``) until the new download has started, so a
        "done" state only counts after we have seen the download running.
        """
        api = self.coordinator.api
        deadline = time.monotonic() + FOTA_DOWNLOAD_TIMEOUT
        seen_running = False
        polls_without_start = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(FOTA_POLL_INTERVAL)
            try:
                percent, state = parse_progress(await api.get(EP_FW_PROGRESS))
            except RutosError as err:
                LOGGER.debug("Progress poll failed: %s", err)
                continue
            LOGGER.debug("FOTA progress: %s%% (%s)", percent, state)
            finished = state in _DONE_STATES or (percent is not None and percent >= 100)

            if not seen_running:
                if finished or state is None:
                    polls_without_start += 1
                    if polls_without_start >= 20:  # ~1 min without a visible start
                        if finished:
                            # Most likely a fast download that finished between
                            # polls (35 MB over 5G takes only seconds).
                            return
                        raise HomeAssistantError(
                            translation_domain=DOMAIN, translation_key="progress_unknown"
                        )
                    continue
                if state in _FAIL_STATES:
                    # Stale failure from an earlier attempt; wait for the new run.
                    polls_without_start += 1
                    continue
                seen_running = True

            if state in _FAIL_STATES:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="fota_download_failed",
                    translation_placeholders={"error": state},
                )
            if percent is not None:
                self._attr_update_percentage = min(int(percent), 100)
                self.async_write_ha_state()
            if finished:
                return
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="fota_timeout")


def _installed_packages(coordinator: RutosCoordinator) -> dict[str, dict[str, Any]]:
    """Installed packages from package_manager/all_packages/status, by name."""
    data = coordinator.data.raw.get(EP_PACKAGES) if coordinator.data else None
    if not isinstance(data, list) or GROUP_PACKAGES not in {
        g.key for g in coordinator.active_groups()
    }:
        return {}
    return {
        str(p["package"]): p
        for p in data
        if isinstance(p, dict) and p.get("package") and p.get("installed_version")
    }


def fota_off(coordinator: RutosCoordinator) -> bool:
    """FOTA switched off in the router: no update is looked for at all, so
    modem and package updates are shown as unknown too."""
    data = coordinator.config_entry.runtime_data.firmware.data
    return bool(data and data.fota and data.fota.enabled is False)


class _FotaGated(RutosEntity, UpdateEntity):
    """Update entity whose news depend on FOTA being on in the router."""

    async def async_added_to_hass(self) -> None:
        """Follow FOTA being switched on or off."""
        await super().async_added_to_hass()
        firmware = self.coordinator.config_entry.runtime_data.firmware
        self.async_on_remove(firmware.async_add_listener(self.async_write_ha_state))


class RutosPackageUpdate(_FotaGated):
    """An installed RutOS package (Package Manager); shows available updates.

    Installing is done in the router's web UI for now.
    """

    def __init__(self, coordinator: RutosCoordinator, package: str) -> None:
        super().__init__(coordinator, f"pkg_{package}")
        self._package = package
        info = _installed_packages(coordinator).get(package, {})
        self._attr_name = str(info.get("tlt_name") or package)

    @property
    def _info(self) -> dict[str, Any] | None:
        return _installed_packages(self.coordinator).get(self._package)

    @property
    def available(self) -> bool:
        """Package still installed and readable?"""
        return super().available and self._info is not None

    @property
    def installed_version(self) -> str | None:
        """Version on the router."""
        info = self._info
        return str(info["installed_version"]) if info else None

    @property
    def latest_version(self) -> str | None:
        """Version the package manager offers."""
        info = self._info
        if not info or fota_off(self.coordinator):
            return None
        return str(info.get("version") or info["installed_version"])

    @property
    def title(self) -> str | None:
        """Package name as shown in the router."""
        return self._attr_name


def _modems(coordinator: RutosCoordinator) -> dict[str, dict[str, Any]]:
    """Modem firmware by modem id: version and update notice."""
    raw = coordinator.data.raw if coordinator.data else {}

    def by_id(data: Any) -> dict[str, dict[str, Any]]:
        modems = data.get("modems") if isinstance(data, dict) else None
        return {
            str(m["id"]): m for m in modems or [] if isinstance(m, dict) and m.get("id")
        }

    updates = by_id(raw.get(EP_MODEM_FW_UPDATES))
    return {
        mid: {**info, **updates.get(mid, {})}
        for mid, info in by_id(raw.get(EP_MODEM_FW)).items()
    }


def _cfg_version(value: Any) -> str | None:
    """``A0.301.A0.301`` (the router repeats it) -> ``A0.301``."""
    if not value:
        return None
    text = str(value)
    half, rest = text[: len(text) // 2], text[len(text) // 2 + 1 :]
    if len(text) % 2 == 1 and text[len(text) // 2] == "." and half == rest:
        return half
    return text


class RutosModemUpdate(_FotaGated, _WithWarnings):
    """Modem firmware over Teltonika's FOTA server (DFOTA).

    The router only says whether an update exists, not its version. Installing
    works like *Download* under System > Firmware > Modem in the router's web
    UI: the router downloads and flashes the modem firmware itself.
    """

    _attr_translation_key = "modem_firmware"
    _attr_supported_features = _INSTALL_FEATURES
    _attr_release_notes_messages = _warnings("mobile_interrupted")

    def __init__(self, coordinator: RutosCoordinator, modem: str) -> None:
        super().__init__(coordinator, f"modem_firmware_{modem}")
        self._modem = modem

    @property
    def _info(self) -> dict[str, Any] | None:
        return _modems(self.coordinator).get(self._modem)

    @property
    def available(self) -> bool:
        return super().available and self._info is not None

    @property
    def installed_version(self) -> str | None:
        """Firmware and configuration version: some updates only change the
        configuration (``A0.300`` -> ``A0.301``), not the firmware name."""
        info = self._info
        if not info or not info.get("version"):
            return None
        version = str(info["version"])
        if cfg := _cfg_version(info.get("cfg_version")):
            return f"{version} ({cfg})"
        return version

    @property
    def latest_version(self) -> str | None:
        """The router only says whether an update exists, not its version."""
        installed = self.installed_version
        if fota_off(self.coordinator):
            return None
        info = self._info or {}
        if installed and str(info.get("update_exists", "0")) in ("1", "true", "True"):
            return f"{installed} (newer version available)"
        return installed

    @property
    def release_summary(self) -> str | None:
        if self.latest_version in (None, self.installed_version):
            return None
        return async_get_exception_message(DOMAIN, "modem_update_info")

    async def _progress(self) -> tuple[str | None, str | None]:
        return parse_modem_progress(
            await self.coordinator.api.get(EP_MODEM_PROGRESS), self._modem
        )

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        """Start the router's modem update; follow it in the background.

        The router runs the update on its own. Following it must not depend on
        the caller: someone connected through this router's mobile connection
        loses that connection during the update, and their call ends with it.
        """
        api = self.coordinator.api
        try:
            # The last run's result stays until a new run starts.
            previous: tuple[str | None, str | None] | None = await self._progress()
        except RutosError:
            previous = None
        try:
            await api.post(EP_MODEM_FOTA_DOWNLOAD, {"data": {"modem": self._modem}})
        except RutosPermissionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="firmware_permission_denied",
            ) from err
        except RutosError as err:
            LOGGER.debug("Modem update refused: %s", err)
            # [15]: no update from the server; HTTP 422: nothing to download.
            if isinstance(err, RutosNoData) or "[15]" in str(err):
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="modem_no_update"
                ) from err
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="modem_update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        LOGGER.info("Modem firmware update started on %s", self.name)
        self._attr_in_progress = True
        self._attr_update_percentage = None
        self.async_write_ha_state()
        self.coordinator.config_entry.async_create_background_task(
            self.hass,
            self._follow_modem_update(previous, self.installed_version),
            f"teltonika_rutos modem update {self._modem}",
        )

    async def _follow_modem_update(
        self, previous: tuple[str | None, str | None] | None, before: str | None
    ) -> None:
        """Wait for the router, then tell the user how it ended."""
        try:
            await self._wait_for_modem_update(previous)
        except HomeAssistantError as err:
            LOGGER.warning("Modem update on %s: %s", self.name, err)
            self._notify("modem_update_failed_title", str(err))
        else:
            await self.coordinator.async_request_refresh()
            after = self.installed_version
            LOGGER.info("Modem update finished: %s -> %s", before, after)
            self._notify(
                "modem_update_done_title",
                async_get_exception_message(
                    DOMAIN,
                    "modem_update_done",
                    {"before": before or "-", "after": after or "-"},
                ),
            )
        finally:
            self._attr_in_progress = False
            self._attr_update_percentage = None
            self.async_write_ha_state()
            await self.coordinator.async_request_refresh()

    @callback
    def _notify(self, title_key: str, message: str) -> None:
        """Notification, so a user who was cut off still learns the result."""
        persistent_notification.async_create(
            self.hass,
            message,
            title=async_get_exception_message(
                DOMAIN, title_key, {"router": self.coordinator.config_entry.title}
            ),
            notification_id=f"{DOMAIN}_modem_update_{self.coordinator.config_entry.entry_id}",
        )

    async def _wait_for_modem_update(
        self, previous: tuple[str | None, str | None] | None
    ) -> None:
        """Poll the router until the update has run (or failed)."""
        deadline = time.monotonic() + MODEM_UPDATE_TIMEOUT
        started = False
        polls_without_start = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(MODEM_POLL_INTERVAL)
            try:
                data = await self.coordinator.api.get(EP_MODEM_PROGRESS)
            except RutosError as err:
                LOGGER.debug("Modem progress poll failed: %s", err)
                continue
            state, error = parse_modem_progress(data, self._modem)
            LOGGER.debug("Modem update: %s %s", state, error or "")
            if previous is None:
                previous = (state, error)  # unknown before the start
            if state in MODEM_UPDATE_RUNNING:
                started = True
                percent, _ = parse_progress(data)
                if percent is not None:
                    self._attr_update_percentage = min(int(percent), 100)
                    self.async_write_ha_state()
                continue
            if not started and (state, error) == previous:
                polls_without_start += 1
                if polls_without_start >= 36:  # 3 minutes without a visible start
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="modem_progress_unknown"
                    )
                continue
            if state == "failed":
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="modem_update_failed",
                    translation_placeholders={"error": error or state},
                )
            return
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="modem_update_timeout"
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RutosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the firmware update entity (if FOTA is reachable) and package updates."""
    async_add_entities = by_area(entry, async_add_entities)
    runtime = entry.runtime_data
    async_add_entities(
        RutosPackageUpdate(runtime.coordinator, name)
        for name in _installed_packages(runtime.coordinator)
    )
    async_add_entities(RutosModemUpdate(runtime.coordinator, m) for m in _modems(runtime.coordinator))
    if not runtime.firmware.check_updates:
        return  # Firmware feature not added
    # The FOTA check runs in the background after setup; the router's own
    # firmware version is enough to create the entity.
    if not runtime.coordinator.data.device.firmware and (
        runtime.firmware.data is None or runtime.firmware.data.installed is None
    ):
        LOGGER.info("Firmware version unknown; no update entity created")
        return
    async_add_entities([RutosFirmwareUpdate(runtime.firmware, runtime.coordinator)])
