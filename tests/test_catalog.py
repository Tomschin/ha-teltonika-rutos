"""Catalog consistency, redaction and translations."""

from __future__ import annotations

import json

from conftest import SOURCE, catalog, estimate, parse, redact, rights


def _strings(name: str) -> dict:
    return json.loads((SOURCE / name).read_text(encoding="utf-8"))


def test_group_keys_unique():
    keys = [g.key for g in catalog.CATALOG]
    assert len(keys) == len(set(keys))


def test_every_group_has_a_name_in_all_languages():
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        options = _strings(name)["selector"]["groups"]["options"]
        missing = {g.key for g in catalog.CATALOG} - set(options)
        assert not missing, f"{name}: {missing}"


def test_strings_and_english_identical():
    assert _strings("strings.json") == _strings("translations/en.json")


def test_german_has_the_same_keys():
    def keys(node, prefix=""):
        if isinstance(node, dict):
            return {k for key, v in node.items() for k in keys(v, f"{prefix}.{key}")}
        return {prefix}

    assert keys(_strings("translations/de.json")) == keys(_strings("strings.json"))


def test_presence_needs_consent():
    personal = {catalog.GROUP_DEVICE[g.key] for g in catalog.CATALOG if g.personal}
    assert personal == set(catalog.PERSONAL_AREAS)


def test_redact_hides_identifiers():
    data = {
        "imei": "356789012345678",
        "serial": "1234567890",
        "mac": "02:00:00:00:00:01",
        "ip": "192.0.2.1",
        "operator": "HoT",
        "nested": [{"iccid": "8943000000000000000"}],
    }
    out = redact.redact(data)
    assert out["operator"] == "HoT"
    for key in ("imei", "serial", "mac", "ip"):
        assert out[key] != data[key], key
    assert out["nested"][0]["iccid"] != data["nested"][0]["iccid"]


def test_flatten():
    flat = catalog.flatten({"a": {"b": 1, "c": [{"d": "x"}]}})
    assert flat
    assert all(isinstance(k, str) for k in flat)


def test_dialogs_have_texts():
    """Setup checklist, "Add feature" and the one options page."""
    for name in ("strings.json", "translations/de.json"):
        strings = _strings(name)
        assert set(strings["options"]["step"]) == {"init"}
        assert "scan_interval" in strings["options"]["step"]["init"]["data"]
        steps = strings["config"]["step"]
        assert set(steps["features"]["sections"]) == set(catalog.SECTIONS)
        for area in catalog.DEVICES:
            assert strings["selector"]["area"]["options"][area]
        assert strings["device"]["basic"]["name"]
        for step in ("summary", "summary_presence"):
            assert "{count}" in steps[step]["description"]
        assert "consent" in steps["summary_presence"]["data"]
        assert "{features}" in steps["summary_presence"]["description"]
        for section in catalog.SECTIONS:
            assert strings["selector"]["words"]["options"][section]
        for section in catalog.SECTIONS:
            assert strings["config_subentries"][section]["entry_type"]
        flow = strings["config_subentries"][catalog.SUBENTRY_FEATURE]
        assert flow["initiate_flow"]["user"]
        assert set(flow["step"]) == {"user", "consent"}
        assert {"all_added", "not_loaded", "cannot_connect", "no_consent", "added_to_group"} <= set(flow["abort"])
        assert set(strings["selector"]["section"]["options"]) == set(catalog.DEVICES)
        assert "poll_now" in strings["entity"]["button"]
        assert "last_poll" in strings["entity"]["sensor"]


class _Subentry:
    def __init__(self, area):
        self.subentry_type = catalog.SUBENTRY_FEATURE
        self.data = {catalog.CONF_AREA: area}


def test_only_added_features_are_read():
    entry = type("Entry", (), {"subentries": {"a": _Subentry(catalog.DEVICE_GPS)}})()
    assert catalog.selected_areas(entry) == {catalog.DEVICE_GPS}
    # The router's own values are always read.
    assert catalog.groups_for(set()) == {"system_usage"}
    assert catalog.groups_for({catalog.DEVICE_GPS}) == {"system_usage", "gnss", "gnss_systems"}
    assert catalog.groups_for(set(catalog.DEVICES)) == set(catalog.GROUP_KEYS)


def test_features_in_three_sections():
    every = [a for areas in catalog.SECTIONS.values() for a in areas]
    assert sorted(every) == sorted(catalog.DEVICES)
    assert catalog.area_section(catalog.DEVICE_WIFI) == catalog.SECTION_HOME
    data = catalog.section_data(catalog.SECTION_HOME, [catalog.DEVICE_WIRED, catalog.DEVICE_WIFI])
    assert data[catalog.CONF_AREAS] == [catalog.DEVICE_WIFI, catalog.DEVICE_WIRED]
    home = _Subentry(catalog.SECTION_HOME)
    home.data = data
    system = _Subentry(catalog.SECTION_SYSTEM)
    system.subentry_type = catalog.SUBENTRY_SYSTEM
    system.data = catalog.section_data(catalog.SECTION_SYSTEM, [])
    entry = type("Entry", (), {"subentries": {"a": home, "s": system}})()
    assert catalog.selected_areas(entry) == {catalog.DEVICE_WIFI, catalog.DEVICE_WIRED}
    assert catalog.system_subentry(entry) is system
    assert catalog.section_subentry(entry, catalog.SECTION_HOME) is home
    assert catalog.section_subentry(entry, catalog.SECTION_CONNECTIVITY) is None
    # Entries made before the sections keep working.
    assert catalog.subentry_areas({catalog.CONF_AREA: catalog.DEVICE_WIRED}) == [
        catalog.DEVICE_WIRED
    ]


def test_only_offer_what_the_router_can():
    status = {g.key: catalog.STATUS_NO_HARDWARE for g in catalog.CATALOG}
    assert catalog.available_areas(status) == [catalog.DEVICE_FIRMWARE]
    status["gnss"] = catalog.STATUS_OK
    assert catalog.available_areas(status) == [catalog.DEVICE_FIRMWARE, catalog.DEVICE_GPS]


def test_entity_estimate(rutc50):
    endpoints = ("modems/status", "interfaces/status", "io/status", "data_usage/month/status")
    responses = {ep: rutc50(ep) for ep in endpoints}
    status = {g.key: catalog.STATUS_OK for g in catalog.CATALOG}
    assert estimate.count_entities(catalog.DEVICE_IO, status, responses) == len(
        parse.parse_io(responses["io/status"])
    )
    assert estimate.count_entities(catalog.DEVICE_MOBILE, status, responses) > 10
    assert estimate.count_entities(catalog.DEVICE_FIRMWARE, status, {}) == 4
    assert estimate.count_entities(catalog.DEVICE_REMOTE, status, {}) == 0


def test_one_read_interval():
    assert catalog.scan_seconds({}) == 60
    assert catalog.scan_seconds({"scan_interval": 120}) == 120
    assert catalog.scan_seconds({"scan_interval": 5}) == catalog.MIN_SCAN_SECONDS
    assert catalog.scan_seconds({"scan_interval": "x"}) == 60
    assert catalog.DEFAULT_SCAN_SECONDS in catalog.SCAN_OPTIONS
    by_key = catalog.GROUPS_BY_KEY
    # Packages follow the interval; only two things are read less often.
    assert catalog.group_seconds({}, by_key[catalog.GROUP_PACKAGES]) == 60
    assert catalog.group_seconds({}, by_key[catalog.GROUP_CLIENTS_WIRED]) == 300
    assert catalog.group_seconds({}, by_key[catalog.GROUP_MODEM_FIRMWARE]) == 6 * 3600
    assert {g.key for g in catalog.CATALOG if g.min_interval} == {
        catalog.GROUP_CLIENTS_WIRED,
        catalog.GROUP_MODEM_FIRMWARE,
    }
    slow = {"scan_interval": 900}
    assert catalog.group_seconds(slow, by_key[catalog.GROUP_CLIENTS_WIRED]) == 900
    assert all(g.menu in (*catalog.MENUS, catalog.MENU_FIRMWARE) for g in catalog.CATALOG)
    assert {g.key for g in catalog.CATALOG if g.menu == catalog.MENU_FIRMWARE} == set(
        catalog.FIRMWARE_GROUPS
    )


def test_speed_test_has_a_button():
    assert any(g.on_demand for g in catalog.CATALOG)
    for name in ("strings.json", "translations/de.json"):
        assert "speedtest_start" in _strings(name)["entity"]["button"]


def test_speedtest_speed_is_bytes_per_second():
    group = catalog.GROUPS_BY_KEY[catalog.GROUP_SPEEDTEST]
    meta = group.field_meta("avgDownloadSpeed")
    assert meta.unit == "Mbit/s"
    # 32822344 B/s from a RUTC50 test = about 262.6 Mbit/s
    assert round(32822344 * meta.scale, 1) == 262.6


def test_every_path_has_a_router_page():
    """The Repairs notice names the router page for every path used."""
    for g in catalog.CATALOG:
        for path in (*g.endpoints, *g.writes):
            assert "→" in rights.page(path), path


def test_sim_label():
    assert parse.sim_label({"sim": "2"}) == "SIM 2"
    assert parse.sim_label({"position": "3", "esim_profile": "1"}) == "eSIM 1"


def test_every_generic_group_has_sensors():
    """Without "all values", a group with no default values would show nothing."""
    for group in catalog.CATALOG:
        if not group.curated:
            assert group.enabled, group.key


def test_removed_features_are_gone():
    removed = {
        "profiles", "sms_storage", "starlink", "ddns", "dot1x", "hotspot", "vpn", "rms",
        "impulse_counter", "io_scheduler",
    }
    assert not removed & set(catalog.GROUP_KEYS)
    for name in ("strings.json", "translations/de.json"):
        assert not removed & set(_strings(name)["selector"]["groups"]["options"])


def test_entities_on_topic_devices():
    """Every feature lands on a known sub-device or the router itself."""
    device = catalog.entity_device
    assert device("modem_1-1_rssi") == catalog.DEVICE_MOBILE
    assert device("default_sim_2-1") == catalog.DEVICE_MOBILE
    assert device("sim_switching_3") == catalog.DEVICE_MOBILE
    assert device("modem_firmware_2-1") == catalog.DEVICE_FIRMWARE
    assert device("pkg_tailscale") == catalog.DEVICE_FIRMWARE
    assert device("fota_enabled") == catalog.DEVICE_FIRMWARE
    assert device("wanctl_mob1s1a1") == catalog.DEVICE_INTERNET
    assert device("io_dout1") == catalog.DEVICE_IO
    assert device("last_boot") is None
    assert device("reboot") is None
    assert set(catalog.GROUP_DEVICE.values()) <= set(catalog.DEVICES)
    assert set(catalog.GROUP_DEVICE) <= set(catalog.GROUP_KEYS)
    for path in ("strings.json", "translations/en.json", "translations/de.json"):
        names = _strings(path)["device"]
        assert set(names) == {*catalog.DEVICES, "basic"}, path
        assert all("{" not in n["name"] for n in names.values()), path


def test_credentials_never_become_sensors():
    """Passwords and keys: redacted and never a sensor; other personal data
    stays local (sensors) but is redacted in downloads."""
    data = {
        "key": "wifi-secret",
        "private_key": "wg-secret",
        "password": "x",
        "ip": "10.0.0.1",
        "latitude": "48.1",
        "running": True,
    }
    flat = catalog.flatten(data)
    assert "key" not in flat and "private_key" not in flat and "password" not in flat
    assert flat["ip"] == "10.0.0.1" and flat["latitude"] == "48.1"
    hidden = redact.redact(data)
    for key in ("key", "private_key", "password", "ip", "latitude"):
        assert hidden[key] == redact.REDACTED, key
    assert redact.is_credential("psk_group") and not redact.is_credential("latitude")


def test_yes_no_values():
    group = catalog.GROUPS_BY_KEY["samba"]
    assert group.is_bool("samba/status", "running", True)
    assert group.is_bool("x", "radio0.up", "1")
    assert group.is_bool("gps/global", "glonass_sup", "1")
    assert not group.is_bool("x", "radio0.channel", "1")
    assert not group.is_bool("x", "enabled", "maybe")
    assert catalog.value_text("tailscale/status", "0.status", "3") == "Needs machine authorization"
    assert catalog.value_text("samba/status", "status", "3") is None


def test_every_group_belongs_to_a_feature_or_the_router():
    assert {g.key for g in catalog.CATALOG if g.key not in catalog.GROUP_DEVICE} == {"system_usage"}
    for area in catalog.DEVICES:
        assert catalog.area_groups(area), area
    assert catalog.entity_device("wifi_clients") == catalog.DEVICE_WIFI
    assert catalog.entity_device("gps_home_follows") == catalog.DEVICE_GPS
    assert catalog.entity_device("poll_now") is None
    assert catalog.entity_device("last_poll") is None


def test_service_status_is_running_yes_no():
    services = catalog.GROUPS_BY_KEY["services"]
    assert services.is_bool("services/status", "DDNS.status", "Disabled")
    assert services.is_bool("services/status", "Call Utilities.status", "Running")
    assert not services.is_running_field("services/status", "DDNS.enabled")


def test_entity_names_do_not_repeat_device():
    """Home Assistant puts the device name in front ("Internet" + "via SIM 1")."""
    on_device = {
        ("binary_sensor", "gps_fix"): "gps",
        ("binary_sensor", "data_connected"): "mobile",
        ("binary_sensor", "fota_notify"): "firmware",
        ("select", "fota_channel"): "firmware",
        ("switch", "wan_link"): "internet",
        ("sensor", "wifi_clients"): "wifi_devices",
        ("sensor", "data_today"): "mobile",
        ("sensor", "data_month"): "mobile",
        ("update", "firmware"): "firmware",
        ("update", "modem_firmware"): "firmware",
    }
    for path in ("strings.json", "translations/de.json"):
        strings = _strings(path)
        for (platform, key), device in on_device.items():
            name = strings["entity"][platform][key]["name"].lower()
            first = strings["device"][device]["name"].lower().split()[0].split("-")[0]
            assert not name.startswith(first), (path, key)
    for value, name in catalog.VALUE_NAMES.items():
        if value.startswith("internet_connection/"):
            assert not name.lower().startswith("internet")
