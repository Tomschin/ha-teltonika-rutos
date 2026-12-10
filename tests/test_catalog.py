"""Catalog consistency, redaction and translations."""

from __future__ import annotations

import json

from conftest import SOURCE, catalog, redact, rights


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


def test_personal_groups_are_opt_in():
    for group in catalog.CATALOG:
        if group.personal:
            assert group.default is False, group.key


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


def test_options_pages_have_texts():
    """One options page (table + read intervals); settings on the devices."""
    for name in ("strings.json", "translations/de.json"):
        strings = _strings(name)
        steps = strings["options"]["step"]
        assert set(steps) == {"init"}
        init = steps["init"]
        assert "{table}" in init["description"]
        assert len(init["data"]["table_head"].split("|")) == 6
        for n in catalog.TIERS:
            assert f"tier_{n}" in init["data"]
            assert f"{{used_{n}}}" in init["data_description"][f"tier_{n}"]
        assert "tier_order" in strings["options"]["error"]
        sections = strings["selector"]["section"]["options"]
        assert set(catalog.OPTION_SECTIONS) | {catalog.DEVICE_FIRMWARE} <= set(sections)
        rights = strings["selector"]["rights"]["options"]
        assert {"ok", "no_read", "no_write", "unknown", "short_no_write"} <= set(rights)
        assert "firmware" in strings["selector"]["groups"]["options"]
        switches, selects = strings["entity"]["switch"], strings["entity"]["select"]
        for key in ("feature", "all_values", "all_values_of", "check_router"):
            assert key in switches, (name, key)
        for key in catalog.FIRMWARE_GROUPS:
            assert f"check_{key}" in switches, (name, key)
        for key in ("read_speed", "read_speed_of", "update_check"):
            assert {f"tier_{n}" for n in catalog.TIERS} <= set(selects[key]["state"])
        confirm = strings["issues"]["track_clients"]["fix_flow"]["step"]["confirm"]
        assert "confirm" in confirm["data"]


def test_switching_keeps_the_speed():
    gps = catalog.GROUPS_BY_KEY[catalog.GROUP_GNSS]
    options = catalog.with_speed({}, gps, 1)
    assert options["speed_gnss"] == 1
    options = catalog.with_group(options, "gnss", False)
    assert "gnss" not in catalog.enabled_groups(options)
    assert catalog.group_tier(options, gps) == 1
    options = catalog.with_group(options, "gnss", True)
    assert "gnss" in catalog.enabled_groups(options)
    assert catalog.group_tier(options, gps) == 1
    # Default speed is not stored.
    assert "speed_gnss" not in catalog.with_speed(options, gps, catalog.default_tier(gps))
    off = catalog.with_firmware_speed({}, None)
    assert catalog.firmware_tier(off) is None
    on = catalog.with_firmware_speed(off, 5)
    assert catalog.firmware_tier(on) == 5
    assert catalog.group_tier(on, catalog.GROUPS_BY_KEY[catalog.GROUP_PACKAGES]) == 5
    assert catalog.setting_group("set_io_scheduler_on") == "io_scheduler"
    assert catalog.entity_group("set_gnss_speed") is None


def test_read_speeds():
    by_key = catalog.GROUPS_BY_KEY
    assert catalog.default_tier(by_key[catalog.GROUP_MOBILE]) == 2
    assert catalog.default_tier(by_key[catalog.GROUP_PACKAGES]) == 6
    for n, seconds in catalog.DEFAULT_TIER_SECONDS.items():
        assert seconds in catalog.TIER_OPTIONS[n]
    assert all(g.menu in (*catalog.MENUS, catalog.MENU_FIRMWARE) for g in catalog.CATALOG)
    in_menus = {g.key for g in catalog.CATALOG if g.menu in catalog.MENUS}
    assert in_menus == set(catalog.FEATURE_ORDER)
    assert {g.key for g in catalog.CATALOG if g.menu == catalog.MENU_FIRMWARE} == set(
        catalog.FIRMWARE_GROUPS
    )
    assert catalog.firmware_tier({}) == 3
    assert catalog.firmware_tier({"speed_firmware": 0}) is None
    assert catalog.firmware_tier({"speed_firmware": 5}) == 5
    # Older options: the general interval becomes speed 2.
    assert catalog.tier_seconds({"scan_interval": 120}, 2) == 120
    assert catalog.tier_seconds({"scan_interval": 120, "tier_2": 30}, 2) == 30
    assert catalog.tier_seconds({}, 3) == 300
    opts = {"speed_mobile": 4}
    assert catalog.group_tier(opts, by_key[catalog.GROUP_MOBILE]) == 4
    assert catalog.group_tier({"speed_mobile": "x"}, by_key[catalog.GROUP_MOBILE]) == 2


def test_on_demand_groups_have_on_label():
    on_demand = [g for g in catalog.CATALOG if g.on_demand]
    assert on_demand, "speed test should be on demand"
    for name in ("strings.json", "translations/de.json"):
        assert "on" in _strings(name)["selector"]["read_speed"]["options"]
        assert "speedtest_start" in _strings(name)["entity"]["button"]


def test_speedtest_speed_is_bytes_per_second():
    group = catalog.GROUPS_BY_KEY[catalog.GROUP_SPEEDTEST]
    meta = group.field_meta("avgDownloadSpeed")
    assert meta.unit == "Mbit/s"
    # 32822344 B/s from a RUTC50 test = about 262.6 Mbit/s
    assert round(32822344 * meta.scale, 1) == 262.6


def test_rights_check():
    acls = rights.parse_acls(
        {"api": {"/sim_cards/*": ["read"], "/modems/*": ["read", "write"], "/x": "y"}}
    )
    assert acls == {"/sim_cards/*": {"read"}, "/modems/*": {"read", "write"}}
    assert rights.allowed(acls, "modems/{modem_id}/actions/switch_sim", "write")
    assert rights.allowed(acls, "sim_cards/status", "read")
    assert not rights.allowed(acls, "sim_cards/config", "write")
    group = catalog.GROUPS_BY_KEY[catalog.GROUP_SIM_CARDS]
    result = rights.check(group.endpoints, group.writes, acls)
    assert result.state == rights.RIGHTS_NO_WRITE
    assert result.missing == ("Network → Mobile → SIM",)
    assert rights.check(("gps/position/status",), (), acls).state == rights.RIGHTS_NO_READ
    assert rights.check(("modems/status",), (), acls).state == rights.RIGHTS_OK
    assert rights.check(("modems/status",), (), None).state == rights.RIGHTS_UNKNOWN
    assert rights.check(("modems/status",), (), None, False).state == rights.RIGHTS_NO_READ
    # Every path the integration reads or writes has a router page.
    for g in catalog.CATALOG:
        for path in (*g.endpoints, *g.writes):
            assert "→" in rights.page(path), path


def test_sim_label():
    from conftest import parse

    assert parse.sim_label({"sim": "2"}) == "SIM 2"
    assert parse.sim_label({"position": "3", "esim_profile": "1"}) == "eSIM 1"


def test_all_values_only_where_there_are_more_values():
    by_key = catalog.GROUPS_BY_KEY
    for key in ("internet_connection", "samba", "hotspot", "rms", "profiles", "modem_firmware"):
        assert not by_key[key].offers_all_values, key
    assert by_key["mobile"].offers_all_values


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
    assert device("g_io_scheduler_io/scheduler/status:x") == catalog.DEVICE_IO
    assert device("last_boot") is None
    assert device("reboot") is None
    assert set(catalog.GROUP_DEVICE.values()) <= set(catalog.DEVICES)
    assert set(catalog.GROUP_DEVICE) <= set(catalog.GROUP_KEYS)
    for path in ("strings.json", "translations/en.json", "translations/de.json"):
        names = _strings(path)["device"]
        assert set(names) == set(catalog.DEVICES), path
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
    rms = catalog.GROUPS_BY_KEY["rms"]
    assert not rms.is_bool("rms/status", "status", "2")
    assert catalog.value_text("rms/status", "status", "2") == "Standby"
    assert catalog.value_text("tailscale/status", "0.status", "3") == "Needs machine authorization"
    assert catalog.value_text("starlink/status", "status", "3") is None


def test_every_feature_has_an_options_page():
    """Each feature (but firmware) sits on a device page and, where known,
    says where it is in the router's web interface."""
    for group in catalog.CATALOG:
        if group.menu == catalog.MENU_FIRMWARE:
            continue
        assert catalog.option_section(group.key) in catalog.OPTION_SECTIONS
    assert set(catalog.ROUTER_PATHS) <= set(catalog.GROUPS_BY_KEY)
    assert catalog.option_section("clients") == catalog.DEVICE_WIFI
    assert catalog.option_section("system_usage") == catalog.SECTION_ROUTER
