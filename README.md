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
| `update` | **Firmware**: asks the router regularly (default every 5 min, adjustable or off) whether Teltonika's FOTA server offers new firmware and installs updates (keeps settings) with progress. Offers the *stable* channel by default; *latest* can be chosen in the integration options |
| `device_tracker` | **Location** from the built-in GNSS receiver |
| `sensor` | Router: last boot, WAN IP, WAN interface, WAN type, mobile data today / this month; GPS: speed, altitude, course, satellites |
| `sensor` (per modem) | Operator, network type, band, RSSI, RSRP, RSRQ, SINR, signal quality, modem temperature, modem/SIM state, network registration, active SIM, cell ID, ICCID, IMEI |
| `binary_sensor` | WAN connected, GPS fix; per modem: roaming, mobile data |
| `button` | Reboot router; per modem: restart mobile connection, switch SIM, restart modem |
| `switch` | Feature *Internet connections*: one switch per internet connection (SIM, cable, Wi-Fi) |
| `switch` | Feature *Digital I/O*: one switch per digital output, named as in the router (needs **write** *Services → Input/Output*) |
| `select` | Feature *Internet connections*: which connection is used first |

The entities are grouped on child devices of the router (shown as a tree
below it), so each device page stays short: *Firmware*, *Mobile*, *Internet*, *Local network*, *VPN and remote
access*, *GPS*, *I/O*, *Service status*, *Wi-Fi devices* and *Wired devices*. System values (reboot, uptime, RAM, ...) stay on the
router device. Routers with two modems (e.g. RUTX50 dual-modem variants, RUTM)
get one sub-device per modem instead of *Mobile* for the modem values.

## Installation

Requires Home Assistant 2026.9 or newer.

### Marketplace / HACS (custom repository)
1. Add `https://github.com/Tomschin/ha-teltonika-rutos` as a custom repository, category *Integration*:
   - Home Assistant 2026.11+: *Settings → Marketplace → Add from link*.
   - Home Assistant 2026.9–2026.10 with HACS: HACS → ⋮ → *Custom repositories*.
2. Install **Teltonika RutOS**, restart Home Assistant.
3. *Settings → Devices & services → Add integration → Teltonika RutOS*.

### Manual
Copy `custom_components/teltonika_rutos` into your `config/custom_components/` and restart.

## Options

*Settings → Devices & services → Teltonika RutOS → Configure* opens an
overview: **Firmware updates** first, then the router and its sub-devices as in
Home Assistant's device list: *Router*, *GPS*, *I/O*, *Internet*, *Mobile*, ...
(each with e.g. *3 of 5 on*) and *Read intervals*. A device lists its features
with their current setting, e.g. *Mobile: Fast (1 min)* or *Starlink: Not
available: package not installed*. A feature opens its own page, which also
says where the feature is in the router's web interface (e.g. *Services → VPN →
Tailscale*).

At the bottom of every page a box shows the **router rights** the feature needs
and whether the router user has them (read from the router when the dialog
opens):

* green: everything works,
* yellow: read only, changes from Home Assistant (switches, selects, buttons) are refused,
* red: no read right, the feature cannot be used,
* blue: the router did not tell its rights; the needed rights are listed.

Rights are given in the router under *System → Administration → User Settings*
(group of the user Home Assistant logs in with).

**Submitting a page saves at once** and the integration reloads. Close the
dialog with X when you are done (the X always closes the whole dialog;
Home Assistant has no back button in these dialogs).

| Page | Option | Default | Meaning |
| --- | --- | --- | --- |
| A feature | Read speed | see below | How often the feature is read, or *Off*. Features set to Off are not read and their entities are removed. |
| A feature | Sensors for all values, GPS home location | off | Only for features that have these settings (*Sensors for all values* only where the router has more values than the default sensors). |
| Read intervals | Very fast … Very rare | 30 s, 1 min, 5 min, 15 min, 1 h, 6 h | How long each read speed is; each one at least as long as the faster one. *Fast* also reads the router itself (device status). All reads go over the local network (no mobile data). |
| Firmware updates | Check | Normal (5 min) | How often Home Assistant asks the router what Teltonika offers (or *Off*: nothing is looked for). |
| Firmware updates | Router firmware, Modem firmware, Packages | on, off, on | What to look for: new router firmware (update entity, installable), new modem firmware (update entity, install in the router), updates of installed packages (one update entity per package). Below each switch: the router's FOTA channel and where to change it, the packages that are checked. |

### FOTA (router's own update check)

The router's FOTA settings (*System → Firmware → FOTA Settings*) are always read
with the firmware check and become entities on the router device:

* **FOTA** (switch): on/off, e.g. switched off by an automation on a slow connection. With FOTA off, Home Assistant does not look for updates.
* **Firmware update preference** (select): *stable* or *latest*; the firmware update entity offers this channel.
* **Firmware update notifications** (binary sensor, display only).

Changing them needs **write** access to *System → Firmware* for the router user's group.

## What is read: features

On setup the integration asks the router once for every feature it knows and
offers what the router answers. Features the router cannot deliver stay visible
in the options overview as *Not available* with the reason (no permission, package not
installed, no device found). Features your hardware lacks (e.g. GPS) are not shown.
If a feature you selected loses its permission, a notice appears under
*Settings → Repairs*. After changing rights or installing packages on the
router, reload the integration.

Features with hand-made entities have proper names and units. For the other
features the useful values become sensors named after the router's field.
Yes/no values (enabled, running, up, online, ...) become binary sensors (on/off).
All values stay in your Home Assistant, personal ones too (GPS position, IP
addresses, ...); **passwords, keys and tokens never become entities**. The
diagnostics download and the tools redact personal data.

The page of a feature that gets generic sensors has the switch
**Create sensors for all values**: off by default. When on, every value the
router delivers for that feature becomes a sensor (new ones start disabled,
enable them under *Device → Entities*). Turning it off removes them again.

| Feature | On by default | Default read speed | RutOS read right needed (tested, group "user") |
|---|---|---|---|
| Mobile, GPS/GNSS, WAN, Data usage, Digital I/O | yes | Fast (1 min) | default "user" group is enough; switching an output needs **write** *Services → Input/Output* |
| Internet connection | yes | Fast (1 min) | default |
| Failover | yes | Fast (1 min) | *Network* |
| SIM cards (select **Default SIM**) | yes | Normal (5 min) | default; changing the default SIM needs **write** *Network → Mobile → SIM* |
| SIM switch (switch **Automatic SIM switching** per SIM, rule counters) | yes | Normal (5 min) | *Network*; switching needs **write** *Network → Mobile → SIM switch* |
| Impulse counter | yes | Fast (1 min) | default |
| I/O scheduler | no | Normal (5 min) | default |
| Speed test (start button, last result) | no | On/Off: read at start and after each test | default; starting a test needs **write** *System → Maintenance → Speed Test* |
| Mobile data limit | no | Normal (5 min) | default |
| Tailscale, Starlink | yes | Normal / Fast | default; the package must be installed |
| VPN (OpenVPN, IPsec) | yes | Normal (5 min) | default |
| Wi-Fi radios | no | Normal (5 min) | *Network* |
| Service status, Configuration profile | no | Rare (1 h) | default |
| Devices in the network (presence) | no, asks for consent | Fast (1 min) | *Network* (Wi-Fi clients); Wi-Fi hardware needed |
| Wired devices (presence) | no, asks for consent | Normal (5 min, = scan interval) | read and **write** *Status → Network → Topology* (starts the network scan) |
| Internet connections and failover order | no | Normal (5 min) | read *Network*; switching needs **write** *Network → WAN*, *Network → Mobile* and *Network → Failover* |
| System usage (RAM, flash, load) | no | Fast (1 min) | not tested |
| Ethernet ports (link, speed) | no | Fast (1 min) | not tested |
| Network interfaces (traffic counters per interface) | no | Fast (1 min) | not tested |
| 802.1X port authentication | no | Normal (5 min) | not tested |
| SMS storage | no | Slow (15 min) | not tested |
| Dynamic DNS, RMS | no | Normal (5 min) | not tested |
| Network shares (Samba), Hotspot | no | Normal (5 min) | not tested; the package must be installed |

The router's own answers decide: a feature with no permission is reported, not
guessed. The table above was measured on a RUTC50 with RutOS 7.24.

### Devices in the network (presence detection)

The feature *Devices in the network* shows which devices are connected to the
router's Wi-Fi, like the router integrations for FRITZ!Box and others. It is
off by default; switching it on asks you to confirm that you may track these
devices, because this is data about other people.

* Every device that connects gets a `device_tracker` (home / away),
  enabled (you agreed to tracking in the options). Disable the ones you don't
  need under *Device → Entities*. Names and IPv4
  addresses come from the router's DHCP leases; a device another integration
  knows (e.g. a Shelly) keeps that name.
* The trackers are on the router's child devices *Wi-Fi devices* and *Wired
  devices* (how the device was connected when Home Assistant started).
* *Wi-Fi clients* counts the devices connected right now.
* Each tracker shows how the device is connected: attribute `connection`
  (`wifi` with `ssid`, `band` and `signal_strength`, or `wired` with the LAN
  `port`) and `network` (the router network, e.g. `lan` or a guest network).
  The icon shows Wi-Fi or cable, crossed out while the device is away.
* Presence means "associated with the router's Wi-Fi". Devices only holding a
  DHCP lease are not tracked (a lease lasts for hours after a device left).
* The router user needs read access to *Network*: with *Read action: Deny*,
  remove *Network* from the *Read access* list of the user's group.

**Wired devices.** The separate feature *Wired devices* adds devices on the
router's LAN ports (and behind switches). The router keeps no live list of
them, so the integration starts the router's own network scan (*Status →
Network → Topology*) every 5 minutes; one scan takes about 30 seconds on a
RUTC50. Wired devices get the same trackers as Wi-Fi devices.

* A wired device turns **away only after up to one scan interval** (plus the
  scan time), not within seconds as on Wi-Fi. Pick a faster read speed for the
  feature in the options if you need it faster; each scan briefly probes every address
  of the LAN.
* How long to wait for a result is taken from the router's own start/stop times
  of the previous scan; if the scan is not finished yet, the result is read
  again a few seconds later.
* If scans fail or the last result is too old (two missed scans), wired devices
  show **unknown**, not away.
* Starting the scan is a write action: add *Status → Network → Topology* to the
  *Write access* list of the router user's group (*Write action: Allow*).
  Without it, a Repairs entry explains this.
* Deselecting both features removes all trackers. The diagnostics download never
  contains this data.

### Speed test

The feature *Speed test* shows the result of the router's last speed test
(download, upload, provider, state) and adds a button **Start speed test**.

* The router has no schedule for speed tests (its page is *System → Maintenance
  → Speed Test*). To test regularly, press the button from an automation, e.g.
  at night.
* **A test uses a lot of data**: one test on a 5G connection downloaded about
  460 MB. It runs over the router's active internet connection, which may be
  mobile data with a monthly limit.
* The integration picks the router's preferred, else nearest server, waits for
  the test (about half a minute), then reads the result. The result is not read
  on a schedule; it is read once at start and after each test started from Home
  Assistant. A test started in the router's web UI shows up after the next
  restart of Home Assistant.
* Starting a test is a write action: add *System → Maintenance → Speed Test* to
  the *Write access* list of the router user's group (*Write action: Allow*).

### Internet connections and failover order

The feature *Internet connections* (off by default) adds one switch per
internet connection the router has set up (mobile SIMs, the cable WAN port,
Wi-Fi used as WAN) and a select *First internet connection*.

* The switch turns the connection on or off, like the toggle in *Network →
  WAN* or *Network → Mobile*. Turning off the connection Home Assistant is
  reached through from outside cuts that access.
* **Remote access:** putting another connection first moves all internet
  traffic to it. Access from outside that needs incoming connections (port
  forwarding, a public or fixed IP of one SIM, a VPN server on the router)
  stops working if the new first connection does not offer that (e.g. a phone
  hotspot). Switch back from inside your network, or use remote access that
  works outgoing (e.g. Home Assistant Cloud, Tailscale), which reconnects over
  the new connection.
* Wi-Fi as WAN (e.g. a phone hotspot) connects only to the network set up in
  the router (*Network → WAN*, Wi-Fi client); the switch does not choose the
  network.
* The select puts the chosen connection first; the others keep their order.
  It changes both the interface priority (used while failover is off) and the
  order of the active failover policy (used while failover is on).
* The router may reload its network after a change; values update a moment
  later. The settings are read every 5 minutes, so changes made in the router's
  web interface show up within that time.
* IPv6 helper interfaces (e.g. `wan6`) are not changed.

### GPS: home location follows the router

For routers in vans, boats or other vehicles: on the page *GPS/GNSS* in the
options, switch on *Move Home Assistant's home location with the router*. The
home location (and with it the home zone) then follows the router's position,
so "home" means "at the vehicle".

* It moves after more than 100 m; while driving at most every 10 minutes,
  right away once the vehicle stops.
* A zone named "Home" created in the zone editor or in YAML replaces the
  built-in home zone and does not move; a Repairs entry points this out.
* GPS speed (whole km/h), altitude (10 m) and accuracy (1 m) are rounded, so
  jitter while parked does not write a new state on every poll.

### Read now from an automation

The action `homeassistant.update_entity` on an entity of this integration reads
its feature from the router right away (one request, other features are not
touched). The feature's next regular read is then one interval later. Example:
a feature read every hour, read fresh before an automation uses its value:

```yaml
- action: homeassistant.update_entity
  target:
    entity_id: sensor.my_router_data_limit
```

## Advanced: raw API values

Normally not needed: every value of a supported feature is already an entity
(enable it under *Device → Entities*). For endpoints the integration does not
support, *Advanced: add raw API value* on the integration page turns any read
endpoint + path into a sensor. If you find a useful endpoint, please open an
issue and help testing, so it can become a proper feature.

| Field | Example | Meaning |
| --- | --- | --- |
| Name | Modem temperature | Sensor name in Home Assistant |
| API endpoint | `modems/status` | Read endpoint, without `/api` |
| Path to the value | `0.temperature` | Dots between levels, list entries by number from 0 |
| Kind of value | Number | Number (graphs, statistics) or text |
| Unit | °C | Optional, numbers only |

The value is read once before saving, so a wrong path is reported right away
together with the keys available at that point. To see what your router
returns, download the diagnostics (see below) and look under `raw`. Only read
endpoints are allowed; actions are refused.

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
2. Or run the probe from a copy of this repository (Python 3.9+, read-only,
   standard library only; it needs the repository because it uses the same
   redaction rules as the diagnostics):
   ```
   python tools/rutos_probe.py 192.168.1.1 admin
   ```
   To see **everything** your router can report, run the full dump instead.
   It downloads Teltonika's public API description for your model and
   firmware and reads every documented read endpoint (only GET requests,
   nothing is changed; takes a few minutes, about 900 requests on a RUTC50).
   Use an admin user, otherwise many answers are "permission denied".
   `--status` limits it to live values and leaves out the settings:
   ```
   python tools/rutos_dump_all.py 192.168.1.1 admin
   python tools/rutos_dump_all.py 192.168.1.1 admin --status
   ```
   On top of the usual redaction it hides IP/MAC addresses and the router's
   name inside longer texts. The full dump still shows how your router is set
   up, so check it with extra care.
3. **Look through the file before you share it.** Passwords, Wi-Fi and VPN
   keys, serial numbers, IMEI/ICCID, MAC and IP addresses, GPS position, cell
   location and the router name are redacted, but you decide what leaves your
   house. Dumps made with a version before 0.1.1b35 may contain Wi-Fi keys and
   VPN private keys: delete them and make new ones.
4. Open an issue with the *Missing or wrong value* template and attach the file.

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
