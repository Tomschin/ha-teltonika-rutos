#!/usr/bin/env python3
"""Read every read endpoint the RutOS Web API documents for this router.

Downloads Teltonika's public API description (OpenAPI) for the router's model
and firmware from developers.teltonika-networks.com, then sends a GET to every
endpoint documented for this model. Endpoints with an id in the path
(e.g. ``fota/config/{id}``) are read for the ids the list endpoint returns.

    python rutos_dump_all.py 192.168.1.1 admin              # asks for password
    python rutos_dump_all.py 192.168.1.1 admin --status     # live values only
    python rutos_dump_all.py 192.168.1.1 admin --raw        # no redaction
    python rutos_dump_all.py 192.168.1.1 admin --spec 7.26.4_v1.18.2.json

Only GET requests are sent to the router; nothing is changed. Downloads,
backups and log files are skipped. Use an admin user to see everything.

The output contains the router's whole configuration. By default it is
redacted with custom_components/teltonika_rutos/redact.py (same rules as the
HA diagnostics download), so run it from a copy of the whole repository
(git clone or "Download ZIP" on GitHub). On top of that, IP and MAC addresses
inside longer texts are hidden. Even redacted, the file shows how your router
is set up: keep it private and look through it before sharing anything from it.
Standard library only, Python 3.9+.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rutos_probe import _load_redact, call

DOCS = "https://developers.teltonika-networks.com/docs"
# Paths that return files or large binary data, or are not configuration.
SKIP = re.compile(r"download|backup|/file|logs?/|/log$|troubleshoot|tcpdump|syslog", re.IGNORECASE)
MAX_IDS = 25
REDACTED = "**REDACTED**"
# IP and MAC addresses inside longer texts (config files, log lines, ...).
_IN_TEXT = re.compile(
    r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![-\w.])"  # IPv4
    r"|\b[0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5}\b"  # MAC
    r"|\b[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{1,4}){7}\b"  # full IPv6
    r"|[0-9a-fA-F]{0,4}(?::[0-9a-fA-F]{1,4})*::[0-9a-fA-F:]*"  # IPv6 with ::
)
# Whole config files in an answer (e.g. the network share's smb.conf).
_TEXT_KEYS = {"config_file"}


def scrub(obj, names: tuple[str, ...] = ()):
    """Hide addresses and the router's own names inside texts."""
    if isinstance(obj, dict):
        return {
            k: REDACTED if str(k).lower() in _TEXT_KEYS and v else scrub(v, names)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [scrub(v, names) for v in obj]
    if isinstance(obj, str):
        for name in names:
            obj = re.sub(re.escape(name), REDACTED, obj, flags=re.IGNORECASE)
        return _IN_TEXT.sub(REDACTED, obj)
    return obj


def fetch_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "rutos-dump-all"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read())


def find_spec(model: str, firmware: str) -> str:
    """File name of the API description for this model and firmware."""
    match = re.search(r"(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$", firmware)
    if not match:
        raise SystemExit(f"Cannot read the firmware version from {firmware!r}; use --spec")
    major = int(match.group(2))
    minor = int(match.group(3))
    patch = match.group(4)
    wanted = [f"{major}.{minor}.{int(patch)}"] if patch else []
    wanted.append(f"{major}.{minor}")
    for family in fetch_json(f"{DOCS}/available-docs.json"):
        for device in family.get("devices", []):
            if device.get("deviceName", "").upper() != model.upper():
                continue
            versions = device.get("versions", {})
            for version in wanted:
                if versions.get(version):
                    return versions[version][-1]["name"]
            raise SystemExit(
                f"No API description for {model} {'/'.join(wanted)}; "
                f"available: {', '.join(sorted(versions))}. Use --spec"
            )
    raise SystemExit(f"Model {model} not found in {DOCS}/available-docs.json; use --spec")


def ids_from(body) -> list[str]:
    """Ids of the items in a list answer."""
    data = body.get("data") if isinstance(body, dict) else None
    if isinstance(data, list):
        found = [str(item["id"]) for item in data if isinstance(item, dict) and "id" in item]
    elif isinstance(data, dict):
        found = [str(k) for k, v in data.items() if isinstance(v, (dict, list))]
    else:
        found = []
    return found[:MAX_IDS]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("host")
    ap.add_argument("username")
    ap.add_argument("--http", action="store_true", help="use plain HTTP")
    ap.add_argument("--raw", action="store_true", help="do not redact personal data")
    ap.add_argument(
        "--status", action="store_true", help="only live values (*/status), no settings"
    )
    ap.add_argument("--spec", help="local API description (JSON) instead of downloading it")
    ap.add_argument("-o", "--output", default="rutos_dump_all.json")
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

    status, body = call(
        base, "POST", "login", ctx, body={"username": args.username, "password": password}
    )
    if status != 200 or not (body or {}).get("success"):
        print(f"Login failed: HTTP {status} {body}", file=sys.stderr)
        return 1
    token = body["data"]["token"]

    _, device = call(base, "GET", "system/device/status", ctx, token=token)
    info = (device or {}).get("data") or {}
    mnf = info.get("mnfinfo") or {}
    static = info.get("static") or {}
    # Names the user gave the router also show up inside other texts.
    names = tuple(
        str(static[k])
        for k in ("device_name", "hostname")
        if isinstance(static.get(k), str) and len(static[k]) >= 3
    )
    model = str(mnf.get("name") or static.get("model") or "")[:6]
    firmware = str(static.get("fw_version") or "")
    print(f"Router: {model} {firmware}")

    if args.spec:
        spec_name = Path(args.spec).name
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    else:
        spec_name = find_spec(model, firmware)
        print(f"API description: {DOCS}/{spec_name}")
        spec = fetch_json(f"{DOCS}/{spec_name}")

    templates = []
    for path, item in spec.get("paths", {}).items():
        web = item.get("x-web") or {}
        if "get" not in item or SKIP.search(path):
            continue
        if web.get("devices") and model.upper() not in web["devices"]:
            continue
        if args.status and not re.search(r"status($|/)", path):
            continue
        templates.append((path.strip("/"), web.get("menu")))
    print(f"{len(templates)} read endpoints documented for {model}\n")

    result: dict = {
        "router": {"model": model, "firmware": firmware, "spec": spec_name},
        "endpoints": {},
    }
    answers: dict[str, object] = {}
    started = time.monotonic()

    def get(path: str, menu) -> object:
        if path in answers:
            return answers[path]
        try:
            status, body = call(base, "GET", path, ctx, token=token)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as err:
            status, body = 0, {"error": str(err)}
        ok = isinstance(body, dict) and body.get("success")
        done = len(result["endpoints"]) + 1
        print(f"[{done}] {'OK ' if ok else 'ERR'} {status} {path}")
        result["endpoints"][path] = {"http": status, "menu": menu, "body": body}
        answers[path] = body
        return body

    # Plain paths first, so lists are known before paths with ids.
    for path, menu in sorted(templates, key=lambda t: ("{" in t[0], t[0])):
        pending = [path]
        while pending:
            current = pending.pop()
            if "{" not in current:
                get(current, menu)
                continue
            head, _, _ = current.partition("{")
            parent = head.rstrip("/")
            body = get(parent, menu) if parent else None
            for value in ids_from(body):
                pending.append(re.sub(r"\{[^}]+\}", value, current, count=1))

    call(base, "POST", "logout", ctx, token=token)
    if redact is not None:
        # Redact each answer on its own: endpoint paths such as "serial/status"
        # would otherwise match the key rules and hide the whole answer.
        for entry in result["endpoints"].values():
            entry["body"] = scrub(redact(entry["body"]), names)
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, ensure_ascii=False)
    counts: dict[int, int] = {}
    for entry in result["endpoints"].values():
        counts[entry["http"]] = counts.get(entry["http"], 0) + 1
    took = time.monotonic() - started
    print(f"\n{len(result['endpoints'])} requests in {took:.0f} s; HTTP status counts: {counts}")
    print(f"Written to {args.output}. Keep it private: it holds the router's configuration.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
