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


def test_every_feature_has_an_options_section():
    for name in ("strings.json", "translations/de.json"):
        sections = _strings(name)["options"]["step"]["init"]["sections"]
        for group in catalog.CATALOG:
            sec = sections[f"group_{group.key}"]
            assert f"interval_{group.key}" in sec["data"], (name, group.key)
            if group.generic:
                assert f"all_values_{group.key}" in sec["data"], (name, group.key)


def test_gps_section_has_home_option():
    for name in ("strings.json", "translations/de.json"):
        sec = _strings(name)["options"]["step"]["init"]["sections"]["group_gnss"]
        assert "home_follows_gps" in sec["data"]
        assert "home_follows_gps" in sec["data_description"]
