#!/usr/bin/env python3
"""Dump raw RutOS Web API responses (read-only) to a JSON file.

Use this to check what your router returns before/while developing the
integration, or attach the (redacted) output to an issue.

    python rutos_probe.py 192.168.1.1 admin            # asks for password
    python rutos_probe.py 192.168.1.1 admin --raw      # no redaction
    python rutos_probe.py 192.168.1.1 admin --devices  # devices in the network
    python rutos_probe.py 192.168.1.1 admin --scan     # + start a topology scan
    python rutos_probe.py 192.168.1.1 admin --wan      # WAN and failover settings

Only GET requests are sent; nothing on the router is changed. Exception:
``--scan`` starts the router's topology scan (a network scan, no settings change).
Redaction uses custom_components/teltonika_rutos/redact.py (same rules as the
HA diagnostics download), so run it from a checkout of the repository.
Check the output before you share it.
Standard library only, Python 3.9+.
"""

from __future__ import annotations

import argparse
import getpass
import json
import ssl
import sys
import urllib.error
import urllib.request

ENDPOINTS = [
    "system/device/status",
    "modems/status",
    "modems/signal/status",
    "gps/status",
    "gps/position/status",
    "interfaces/status",
    "failover/status",
    "firmware/device/status",
    "firmware/device/updates/status",
    "firmware/device/progress/status",
    "data_usage/day/status",
    "data_usage/month/status",
    "io/status",
]
# --all: further read endpoints from the RutOS API reference (RUTC50 7.24,
# API v1.16). Endpoints that list other people's devices (DHCP leases,
# connected clients, sessions, connections) are left out on purpose.
EXTRA_ENDPOINTS = [
    "io/config",
    "io/scheduler/global",
    "io/scheduler/config",
    "impulse_counter/global",
    "impulse_counter/status",
    "impulse_counter/config",
    "impulse_counter/historic/status",
    "sim_cards/status",
    "sim_switch/status",
    "esim/status",
    "modem_control/status",
    "modems/apns/status",
    "firmware/modem/status",
    "firmware/modem/updates/status",
    "internet_connection/global",
    "internet_connection/status",
    "network_usage/global",
    "network_usage/metrics/day/status",
    "network_usage/metrics/week/status",
    "network_usage/metrics/month/status",
    "network_usage/metrics/total/status",
    "data_limit/status",
    "services/status",
    "integrity/status",
    "troubleshoot/system/status",
    "wireless/interfaces/status",
    "wireless/devices/status",
    "network/devices/status",
    "gps/global",
    "gps/nmea/status",
    "gps/avl/status",
    "openvpn/status",
    "ipsec/status",
    "tailscale/status",
    "zerotier/status",
    "starlink/status",
    "speedtest/status",
    "topology/status",
    "vrrp/status",
    "ntrip/status",
    "profiles/status",
    "usb_tools/memory_expansion/status",
    "docker/containers/status",
    "package_manager/all_packages/status",
]
# --devices: endpoints that list other devices in the network (for presence
# detection). Device names are redacted as well, on top of IP/MAC.
DEVICE_ENDPOINTS = [
    "dhcp/leases/ipv4/status",
    "dhcp/leases/ipv6/status",
    "dhcp/servers/ipv4/status",
    "wireless/interfaces/status",
    "wireless/devices/status",
    "topology/status",
    "topology/scan/status",
    "network_usage/transfers/day/status",
    "network_usage/metrics/day/status",
    "hotspot/status",
]
# --wan: WAN interfaces and failover (for WAN switches and failover order).
WAN_ENDPOINTS = [
    "interfaces/status",
    "interfaces/config",
    "failover/status",
    "failover/policies/config",
    "failover/rules/config",
    "failover/interfaces/config",
    "failover/members/config",
    "failover/mode/config",
    "messages/status",
    "messages/storage/status",
]


def _redact_names(obj):
    """Also hide device names (any key containing 'name') in device lists."""
    if isinstance(obj, dict):
        return {
            k: ("**REDACTED**" if "name" in k.lower() and isinstance(v, str) else _redact_names(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact_names(v) for v in obj]
    return obj


def _load_redact():
    """Use the integration's redaction rules, so probe and diagnostics match."""
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parent.parent
        / "custom_components" / "teltonika_rutos" / "redact.py"
    )
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("rutos_redact", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.redact


def _scan(base, ctx, token, result, raw):
    """Start a topology scan on the LAN bridges and wait for its result."""
    import time

    _, topo = call(base, "GET", "topology/status", ctx, token=token)
    ifaces = ((topo or {}).get("data") or {}).get("interfaces") or []
    # The router wants "<device>:<network>/<prefix>", e.g. "br-lan:192.168.1.0/24".
    import ipaddress

    devices = []
    for i in ifaces:
        if i.get("type") != "lan" or not i.get("device") or not i.get("ip"):
            continue
        ip = str(i["ip"]).split(",")[0].strip()
        net = ipaddress.ip_interface(ip if "/" in ip else f"{ip}/24").network
        devices.append(f"{i['device']}:{net}")
    status, body = call(
        base, "POST", "topology/actions/start_scan", ctx, token=token,
        body={"data": {"device": devices or ["br-lan"]}},
    )
    print(f"{'OK ' if status == 200 else 'ERR'} {status} topology/actions/start_scan")
    for err in (body or {}).get("errors") or []:
        if isinstance(err, dict):
            err.pop("value", None)  # echoes the LAN address range
    result["topology/actions/start_scan"] = {
        "http": status, "body": body, "devices": [d.split(":")[0] for d in devices]
    }
    if status != 200:
        return
    started = time.monotonic()
    done = False
    for _ in range(40):
        time.sleep(3)
        status, body = call(base, "GET", "topology/scan/status", ctx, token=token)
        scans = (body or {}).get("data") or []
        # Newest scan first; older scans stay in the list.
        newest = max(
            (x for x in scans if isinstance(x, dict)), key=lambda x: x.get("start") or 0,
            default=None,
        )
        if newest and newest.get("stop"):
            done = True
            break
    seconds = round(time.monotonic() - started)
    print(f"    scan {'finished' if done else 'NOT finished'} after {seconds} s")
    result["topology/scan/status (after scan)"] = {
        "http": status,
        "seconds": seconds,
        "finished": done,
        "body": body if raw else _redact_names(body),
    }
    # Same result with vendor names (the web UI asks for them; format unknown).
    for query in ("vendor=1", "vendor=true"):
        status, body = call(base, "GET", f"topology/scan/status?{query}", ctx, token=token)
        print(f"{'OK ' if status == 200 else 'ERR'} {status} topology/scan/status?{query}")
        result[f"topology/scan/status?{query}"] = {
            "http": status,
            "body": body if raw else _redact_names(body),
        }
        if status == 200:
            break


def call(base, method, path, ctx, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{base}/{path}", data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read() or b"null")
        except ValueError:
            return err.code, None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("host")
    ap.add_argument("username")
    ap.add_argument("--http", action="store_true", help="use plain HTTP")
    ap.add_argument("--raw", action="store_true", help="do not redact personal data")
    ap.add_argument("--all", action="store_true", help="also try many more read endpoints")
    ap.add_argument(
        "--devices", action="store_true", help="only endpoints listing other devices"
    )
    ap.add_argument(
        "--scan", action="store_true", help="with --devices: also run a topology scan"
    )
    ap.add_argument("--wan", action="store_true", help="only WAN and failover endpoints")
    ap.add_argument("--endpoints", nargs="+", help="only these read endpoints")
    ap.add_argument("-o", "--output", default="rutos_probe.json")
    args = ap.parse_args()

    redact = None if args.raw else _load_redact()
    if not args.raw and redact is None:
        print(
            "Redaction rules not found (custom_components/teltonika_rutos/redact.py). "
            "Run this script from a full checkout of the repository.",
            file=sys.stderr,
        )
        return 1

    password = getpass.getpass(f"Password for {args.username}@{args.host}: ")
    base = f"{'http' if args.http else 'https'}://{args.host}/api"
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    status, body = call(base, "POST", "login", ctx, body={"username": args.username, "password": password})
    if status != 200 or not (body or {}).get("success"):
        print(f"Login failed: HTTP {status} {body}", file=sys.stderr)
        return 1
    token = body["data"]["token"]
    result = {"login": {k: v for k, v in body["data"].items() if k != "token"}}

    if args.endpoints:
        # Read only: anything with "actions" would change the router.
        paths = [p for p in args.endpoints if "actions" not in p]
    elif args.devices:
        paths = DEVICE_ENDPOINTS
    elif args.wan:
        paths = WAN_ENDPOINTS
    else:
        paths = ENDPOINTS + (EXTRA_ENDPOINTS if args.all else [])
    for path in paths:
        status, body = call(base, "GET", path, ctx, token=token)
        ok = isinstance(body, dict) and body.get("success")
        print(f"{'OK ' if ok else 'ERR'} {status} {path}")
        if args.devices and not args.raw:
            body = _redact_names(body)
        result[path] = {"http": status, "body": body}

    if args.devices and args.scan:
        _scan(base, ctx, token, result, args.raw)

    call(base, "POST", "logout", ctx, token=token)
    if redact is not None:
        result = redact(result)
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, ensure_ascii=False)
    print(f"\nWritten to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
