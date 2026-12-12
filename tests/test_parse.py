"""Parser tests against scrubbed answers of a RUTC50 (RutOS 7.24)."""

from __future__ import annotations

import pytest
from conftest import parse


def test_device(rutc50):
    device = parse.parse_device(rutc50("system/device/status"))
    assert device.model == "RUTC50"
    assert device.firmware == "RUTC_R_00.07.24.8"
    assert device.hw_version == "0202"


def test_hardware(rutc50):
    assert parse.parse_hardware(rutc50("system/device/status")) == {
        "mobile": True,
        "gnss": True,
        "io": True,
        "wifi": True,
    }


def test_modems(rutc50):
    modems = parse.parse_modems(rutc50("modems/status"))
    assert list(modems) == ["2-1.1"]
    assert modems["2-1.1"].raw["conntype"] == "5G (NSA)"


def test_gps(rutc50):
    fix = parse.parse_gps(rutc50("gps/position/status"))
    assert fix.fix is True
    assert fix.satellites == 9
    assert fix.altitude == pytest.approx(176.9)


def test_gps_without_fix():
    assert parse.parse_gps({"fix_status": "0", "latitude": 0, "longitude": 0}).fix is False


def test_usage_month(rutc50):
    today, month = parse.parse_usage_month(rutc50("data_usage/month/status"))
    assert today.rx == 10697343857
    assert month.rx == 23022157507
    assert month.tx >= today.tx


def test_io(rutc50):
    io = parse.parse_io(rutc50("io/status"))
    assert io["din1"].direction == "in"
    assert io["din1"].state is False
    assert io["dout1"].state is True


def test_firmware_channels(rutc50):
    updates = rutc50("firmware/device/updates/status")
    # Stable says "newest": nothing to offer; latest offers 7.27.
    assert parse.parse_available_firmware(updates, "stable") is None
    assert parse.parse_available_firmware(updates, "latest") == "RUTC_R_00.07.27"


def test_progress(rutc50):
    assert parse.parse_progress(rutc50("firmware/device/progress/status")) == (100.0, "succeeded")


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("RUTC_R_00.07.24.8", (0, 7, 24, 8)),
        ("R_00.07.27", (0, 7, 27)),
        ("garbage", None),
        (None, None),
    ],
)
def test_version_tuple(version, expected):
    assert parse.version_tuple(version) == expected


def test_newer_firmware_compares_numbers_only():
    assert parse.version_tuple("RUTC_R_00.07.27") > parse.version_tuple("R_00.07.24.8")


# --- devices in the network (handmade data, no real addresses) ---

WIRELESS = [
    {
        "mode": "ap",
        "ssid": "TestNet",
        "clients": [
            {
                "macaddr": "02:00:00:00:00:01",
                "hostname": "phone",
                "signal": "-44 dBm",
                "band": "5GHz",
                "interface": "lan",
            },
            {"macaddr": "02:00:00:00:00:02", "hostname": "*", "signal": "-70 dBm"},
        ],
    },
    # Client mode (router as Wi-Fi client of another network): not ours.
    {"mode": "sta", "clients": [{"macaddr": "02:00:00:00:00:09"}]},
]
LEASES = [
    {"macaddr": "02:00:00:00:00:02", "hostname": "sensor", "ipaddr": "192.0.2.2"},
    {"macaddr": "02:00:00:00:00:03", "hostname": "gone", "ipaddr": "192.0.2.3"},
]
SCAN = {
    "start": 200,
    "stop": 232,
    "results": [
        {
            "type": "wired",
            "mac": "02:00:00:00:00:04",
            "port": "LAN 1",
            "active": "1",
            "ip": "192.0.2.4",
            "interface": "lan",
        },
        {"type": "wired", "mac": "02:00:00:00:00:05", "port": "-", "active": "0"},
        {"type": "wifi", "mac": "02:00:00:00:00:01", "active": "1"},
    ],
}


def test_clients_wifi_and_leases():
    clients = parse.parse_clients(WIRELESS, LEASES)
    assert set(clients) == {"02:00:00:00:00:01", "02:00:00:00:00:02", "02:00:00:00:00:03"}
    phone = clients["02:00:00:00:00:01"]
    assert (phone.connected, phone.wifi, phone.signal, phone.band) == (True, True, -44, "5GHz")
    assert (phone.network, phone.ssid) == ("lan", "TestNet")
    # Name and address only from DHCP; "*" is no name.
    assert clients["02:00:00:00:00:02"].hostname == "sensor"
    assert clients["02:00:00:00:00:02"].ip == "192.0.2.2"
    # A lease alone is no presence.
    assert clients["02:00:00:00:00:03"].connected is False


def test_clients_wired_scan():
    clients = parse.parse_clients(WIRELESS, LEASES, SCAN)
    wired = clients["02:00:00:00:00:04"]
    assert (wired.connected, wired.wired, wired.wifi, wired.port) == (True, True, False, "LAN 1")
    assert wired.network == "lan"
    # Inactive wired device and Wi-Fi entries of the scan are not counted.
    assert "02:00:00:00:00:05" not in clients
    assert clients["02:00:00:00:00:01"].wired is False


def test_newest_scan():
    old = {"start": 100, "stop": 132}
    running = {"start": 300, "stop": 0}
    assert parse.newest_scan([old, SCAN, running]) is running
    assert parse.newest_scan([]) is None
    assert parse.newest_scan(None) is None


def test_scan_targets():
    topology = {
        "interfaces": [
            {"type": "lan", "device": "br-lan", "ip": "192.168.1.1"},
            {"type": "lan", "device": "br-guest", "ip": "10.1.2.3/16"},
            {"type": "lan", "device": "br-off", "ip": "10.9.9.9", "disabled": True},
            {"type": "wan", "device": "wan", "ip": "198.51.100.7"},
        ]
    }
    assert parse.scan_targets(topology) == ["br-lan:192.168.1.0/24", "br-guest:10.1.0.0/16"]
    assert parse.scan_targets(None) == []


# --- WAN control ---


def test_wan_links(rutc50):
    links = parse.parse_wan_links(rutc50("interfaces/config"))
    assert [(x.id, x.label, x.kind, x.enabled, x.metric) for x in links] == [
        ("mob1s1a1", "SIM 1", "mobile", True, 1),
        ("wan2", "Wi-Fi wifi1", "wifi", False, 1),
        ("wan", "Ethernet wan", "wired", True, 2),
        ("mob1s2a1", "SIM 2", "mobile", True, 3),
        ("mob1s3a1e1", "SIM 3", "mobile", True, 6),
    ]
    assert parse.primary_link(links).id == "mob1s1a1"


def test_slim_interfaces_config_drops_credentials():
    cfg = [{"id": "mob1s1a1", "password": "x", "username": "u", "apn": "a", "metric": "1"}]
    assert parse.slim_interfaces_config(cfg) == [{"id": "mob1s1a1", "metric": "1"}]


def test_reorder_metrics():
    items = [("mob", 1), ("wifi", 1), ("wan", 2), ("sim2", 3)]
    # wan first; the others keep their order, numbers stay strictly increasing.
    assert parse.reorder_metrics(items, "wan") == {"wan": 1, "mob": 2, "wifi": 3, "sim2": 4}
    assert parse.reorder_metrics([("a", 1), ("b", 2)], "a") == {}
    assert parse.reorder_metrics([("a", 1), ("b", 5)], "b") == {"b": 1, "a": 5}


def test_failover_members(rutc50):
    members = parse.failover_members(
        rutc50("failover/rules/config"),
        rutc50("failover/policies/config"),
        rutc50("failover/members/config"),
    )
    assert {m["id"] for m in members} == {
        "wan2_member_mwan",
        "mob1s1a1_member_mwan",
        "wan_member_mwan",
        "mob1s2a1_member_mwan",
        "mob1s3a1_member_mwan",
        "wan1_member_mwan",
    }


def test_is_number():
    for value in ("-69", "16 dB", "45.5°C", " 3 ", 7, 2.5):
        assert parse.is_number(value), value
    for value in ("speedtest03.example.net:8080", "1.2.3", "abc", "", None, True):
        assert not parse.is_number(value), value


def test_speedtest_state():
    assert parse.speedtest_state({"state": "finished"}) == "FINISHED"
    assert parse.speedtest_state({}) == ""
    assert parse.speedtest_state(None) == ""
    assert {"FINISHED", "NOT_RUNNING"} <= parse.SPEEDTEST_DONE_STATES


def test_speedtest_servers():
    options = [
        {"url": "far.example:8080", "host": "far.example", "distance": 900, "preferred": 0},
        {"url": "near.example:8080", "host": "near.example", "distance": "12.5", "preferred": 0},
        {"url": "pref.example:8080", "host": "pref.example", "distance": 300, "preferred": 1},
        "junk",
    ]
    assert parse.speedtest_servers(options, "last.example", limit=2) == [
        "pref.example:8080",
        "pref.example",
        "near.example:8080",
        "near.example",
        "last.example",
    ]
    assert parse.speedtest_servers(None, "last.example") == ["last.example"]
    assert parse.speedtest_servers([], None) == []


def test_default_gateway():
    header = "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
    routes = header + (
        "end0 00000000 FE01A8C0 0003 0 0 600 00000000 0 0 0\n"
        "end0 00000000 0101A8C0 0003 0 0 100 00000000 0 0 0\n"
        "end0 0001A8C0 00000000 0001 0 0 100 00FFFFFF 0 0 0\n"
    )
    assert parse.parse_default_gateway(routes) == "192.168.1.1"
    assert parse.parse_default_gateway(header) is None
    assert parse.parse_default_gateway("") is None


def test_modem_update_progress():
    stale = {
        "status": "failed",
        "modems": [
            {"id": "2-1.1", "status": "failed", "error": "No update found!",
             "error_code": "170", "forced": "0"}
        ],
    }
    assert parse.parse_modem_progress(stale, "2-1.1") == ("failed", "No update found! (170)")
    running = {"status": "downloading", "modems": [{"id": "2-1.1", "status": "downloading"}]}
    state, error = parse.parse_modem_progress(running, "2-1.1")
    assert state in parse.MODEM_UPDATE_RUNNING and error is None
    assert parse.parse_modem_progress(running, "3-1") == (None, None)
    assert parse.parse_modem_progress(None, "2-1.1") == (None, None)
