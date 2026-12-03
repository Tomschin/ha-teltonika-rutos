# Teltonika RutOS for Home Assistant

Custom integration for Teltonika routers running **RutOS 7.06 or newer**
(RUT, RUTX, RUTC, RUTM, TRB, …). It talks to the router's official **Web API**
(`https://<router>/api`), so no Modbus, SSH, scripts or MQTT setup is needed.

> Home Assistant 2026.3+ ships a core `teltonika` integration that covers basic
> modem signal sensors. This integration goes further: firmware updates, GPS,
> WAN state and router actions. Both can run side by side.

## Features

Entities are only created for what your router actually reports, so a model
without GPS simply gets no tracker.

| Platform | Entities |
|---|---|
| `update` | **Firmware**: asks the router every 6 h whether Teltonika's FOTA server offers new firmware and installs updates (keeps settings) with progress. Offers the *stable* channel by default; *latest* can be chosen in the integration options |
| `device_tracker` | **Location** from the built-in GNSS receiver |
| `sensor` | Router: last boot, WAN IP, WAN interface, WAN type, mobile data today / this month; GPS: speed, altitude, course, satellites |
| `sensor` (per modem) | Operator, network type, band, RSSI, RSRP, RSRQ, SINR, signal quality, modem temperature, modem/SIM state, network registration, active SIM, cell ID, ICCID, IMEI |
| `binary_sensor` | WAN connected, GPS fix; per modem: roaming, mobile data |
| `button` | Reboot router; per modem: restart mobile connection, switch SIM, restart modem |

Routers with two modems (e.g. RUTX50 dual-modem variants, RUTM) get one
sub-device per modem.

## Installation

Requires Home Assistant 2026.8 or newer.

### Marketplace / HACS (custom repository)
1. Add `https://github.com/Tomschin/ha-teltonika-rutos` as a custom repository, category *Integration*:
   - Home Assistant 2026.11+: *Settings → Marketplace → Add from link*.
   - Home Assistant 2026.8–2026.10 with HACS: HACS → ⋮ → *Custom repositories*.
2. Install **Teltonika RutOS**, restart Home Assistant.
3. *Settings → Devices & services → Add integration → Teltonika RutOS*.

### Manual
Copy `custom_components/teltonika_rutos` into your `config/custom_components/` and restart.

## Options

*Settings → Devices & services → Teltonika RutOS → Configure*

| Section | Option | Default | Meaning |
| --- | --- | --- | --- |
| Router polling | Interval (seconds) | 60 | How often status values are read from the router over the local network (no mobile data). Shortest allowed interval: 10 s. |
| Firmware updates | Firmware channel | Stable | Which firmware is offered as an update. The integration asks the router every 6 hours whether Teltonika offers new firmware (fixed; independent of this option and of the router's own FOTA settings). |

## Router setup (recommended)

Create a dedicated user in RutOS: *System → Administration → User settings*.

* For **read-only** monitoring, use a group with read access to *System*, *Network*, *Mobile* and *GPS*.
* For the **firmware update** entity and the **buttons**, the user needs write access to *System → Firmware* and *Mobile*.

With restricted read rights RutOS strips fields from its answers. For example,
`interfaces/status` then only returns `up`, `ipaddrs` and `area_type`.
The integration copes with that, but *WAN interface*, *WAN type*, *WAN IPv6*
and *Last boot* are only created when the user can read the full network
interface details (*Network → Interfaces*).

The integration tries HTTPS first and falls back to HTTP. The router's
certificate is self-signed, so leave *Verify SSL certificate* off unless you
installed your own certificate.

## Firmware updates: please read

Installing firmware reboots the router. If Home Assistant reaches the internet
through that router, it will be offline for a few minutes. The update is
downloaded over the router's WAN (mobile data!) and flashed with
**"keep settings"** enabled. Do not power off the router while it is flashing.

## Troubleshooting / contributing data

RutOS response formats differ between models and firmware releases. If an
entity is missing or wrong:

1. *Settings → Devices & services → Teltonika RutOS → ⋮ → Download diagnostics*.
   This contains the raw (redacted) API responses.
2. Or run the stand-alone probe (Python 3.9+, read-only, no dependencies):
   ```
   python tools/rutos_probe.py 192.168.1.1 admin
   ```
3. Open an issue and attach the JSON together with your model and firmware version.

Debug logging:
```yaml
logger:
  logs:
    custom_components.teltonika_rutos: debug
```

## Tested devices

| Model | Firmware | Status |
|---|---|---|
| RUTC50 (Quectel RG520N, 5G) | RUTC_R_00.07.24.8 | API responses verified, HA runtime in testing |

PRs that add your model to this list are welcome.

## Disclaimer

Not affiliated with or endorsed by Teltonika. Use firmware updates at your own risk.
