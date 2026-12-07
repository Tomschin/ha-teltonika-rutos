"""Constants for the Teltonika RutOS integration."""

from __future__ import annotations

import logging
from datetime import timedelta

DOMAIN = "teltonika_rutos"
LOGGER = logging.getLogger(__package__)

CONF_SCHEME = "scheme"

DEFAULT_USERNAME = "admin"
DEFAULT_SCAN_INTERVAL = 60  # seconds, local router polling
MIN_SCAN_INTERVAL = 10
# Failed polls in a row that keep the last values before entities go
# unavailable (rides out a busy router or a lost request).
MAX_STALE_POLLS = 3
# After a failed check (router busy, FOTA server unreachable).
FIRMWARE_RETRY_INTERVAL = timedelta(minutes=5)

# Firmware channel offered by the update entity. Teltonika recommends
# "stable" for production; "latest" has only passed internal testing.
CONF_FIRMWARE_CHANNEL = "firmware_channel"
CHANNEL_STABLE = "stable"
CHANNEL_LATEST = "latest"
FIRMWARE_CHANNELS = [CHANNEL_STABLE, CHANNEL_LATEST]
DEFAULT_FIRMWARE_CHANNEL = CHANNEL_STABLE

# Time budget for a FOTA download before we give up waiting on progress.
FOTA_DOWNLOAD_TIMEOUT = 15 * 60  # seconds
FOTA_POLL_INTERVAL = 3  # seconds
# Flashing and reboot after the upgrade request, until the router is back.
FOTA_REBOOT_TIMEOUT = 20 * 60  # seconds

MANUFACTURER = "Teltonika"

# Value groups the user can switch on/off in the options. A group that is off
# is not polled and its entities are removed. Groups the hardware lacks are
# not offered at all.
CONF_GROUPS = "groups"
# Groups the user saw when saving the options; groups added later use their default.
CONF_GROUPS_OFFERED = "groups_offered"
# Per-group read interval in the options: interval_<group key>.
CONF_INTERVAL_PREFIX = "interval_"
# Per-group switch: create sensors for every value (all_values_<group key>).
CONF_ALL_VALUES_PREFIX = "all_values_"
# GNSS: move Home Assistant's home location with the router (off by default).
CONF_HOME_FOLLOWS_GPS = "home_follows_gps"

# Custom values: config subentries that turn any read endpoint + JSON path
# into a sensor, for values the integration does not know (yet).
SUBENTRY_CUSTOM_VALUE = "custom_value"
CONF_ENDPOINT = "endpoint"
CONF_PATH = "path"
CONF_VALUE_TYPE = "value_type"
CONF_UNIT = "unit"
VALUE_TYPE_NUMBER = "number"
VALUE_TYPE_TEXT = "text"
VALUE_TYPES = [VALUE_TYPE_NUMBER, VALUE_TYPE_TEXT]

# RutOS Web API endpoints (relative to https://<host>/api)
EP_LOGIN = "login"
EP_LOGOUT = "logout"
EP_SYSTEM_DEVICE = "system/device/status"
EP_SYSTEM_REBOOT = "system/actions/reboot"
EP_MODEMS = "modems/status"
EP_GPS_POSITION = "gps/position/status"
EP_INTERFACES = "interfaces/status"
EP_DATA_USAGE_MONTH = "data_usage/month/status"
EP_IO = "io/status"
EP_TOPOLOGY = "topology/status"
EP_TOPOLOGY_START_SCAN = "topology/actions/start_scan"
EP_FW_DEVICE = "firmware/device/status"
EP_FW_UPDATES = "firmware/device/updates/status"
# The router's own FOTA settings (enable, stable/latest, notifications).
EP_FOTA_CONFIG = "fota/config"
EP_FW_PROGRESS = "firmware/device/progress/status"
EP_FW_FOTA_DOWNLOAD = "firmware/actions/fota_download"
EP_FW_UPGRADE = "firmware/actions/upgrade"
EP_MODEM_RESTART_CONN = "modems/{modem_id}/actions/restart_connection"
EP_MODEM_SWITCH_SIM = "modems/{modem_id}/actions/switch_sim"
EP_MODEM_REBOOT = "modems/{modem_id}/actions/reboot"

# Endpoints dumped by the diagnostics download (read-only GETs).
DIAGNOSTIC_ENDPOINTS = (
    EP_SYSTEM_DEVICE,
    EP_MODEMS,
    "modems/signal/status",
    EP_GPS_POSITION,
    "gps/status",
    EP_INTERFACES,
    "failover/status",
    EP_DATA_USAGE_MONTH,
    EP_FW_DEVICE,
    EP_FW_UPDATES,
    EP_FW_PROGRESS,
)
