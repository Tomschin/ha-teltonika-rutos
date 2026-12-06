"""Catalog consistency, redaction and translations."""

from __future__ import annotations

import json

from conftest import SOURCE, catalog, redact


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


def test_every_feature_has_a_speed_field():
    for name in ("strings.json", "translations/de.json"):
        step = _strings(name)["options"]["step"]["init"]
        for group in catalog.CATALOG:
            assert f"speed_{group.key}" in step["data"], (name, group.key)
            if group.generic:
                sec = step["sections"][f"group_{group.key}"]
                assert f"all_values_{group.key}" in sec["data"], (name, group.key)
        tiers = step["sections"]["read_intervals"]["data"]
        assert set(tiers) == {f"tier_{n}" for n in catalog.TIERS}


def test_read_speeds():
    by_key = catalog.GROUPS_BY_KEY
    assert catalog.default_tier(by_key[catalog.GROUP_MOBILE]) == 2
    assert catalog.default_tier(by_key[catalog.GROUP_PACKAGES]) == 6
    assert all(v in catalog.TIER_CHOICES for v in catalog.DEFAULT_TIER_SECONDS.values())
    # Older options: the general interval becomes speed 2.
    assert catalog.tier_seconds({"scan_interval": 120}, 2) == 120
    assert catalog.tier_seconds({"scan_interval": 120, "tier_2": 30}, 2) == 30
    assert catalog.tier_seconds({}, 3) == 300
    opts = {"speed_mobile": 4}
    assert catalog.group_tier(opts, by_key[catalog.GROUP_MOBILE]) == 4
    assert catalog.group_tier({"speed_mobile": "x"}, by_key[catalog.GROUP_MOBILE]) == 2


def test_gps_section_has_home_option():
    for name in ("strings.json", "translations/de.json"):
        sec = _strings(name)["options"]["step"]["init"]["sections"]["group_gnss"]
        assert "home_follows_gps" in sec["data"]
        assert "home_follows_gps" in sec["data_description"]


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
