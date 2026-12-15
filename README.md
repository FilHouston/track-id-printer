# Track ID Printer

[![CI](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml)
[![REUSE compliant](https://img.shields.io/badge/REUSE-compliant-green)](https://reuse.software/)
[![Software license: GPL-3.0-or-later](https://img.shields.io/badge/software-GPL--3.0--or--later-blue)](LICENSE)
[![Hardware license: CERN-OHL-S-2.0](https://img.shields.io/badge/hardware-CERN--OHL--S--2.0-blue)](hardware/LICENSE)

**English** | [Deutsch](README.de.md)

A small standalone box that plugs into the network switch of a Pro DJ Link
setup and, at the push of a button, prints a receipt with the track that is
playing right now: title, artist, time, an optional logo and a QR code.

It needs no laptop, no cloud service and no other infrastructure: one network
cable to the DJ switch, one USB-C power supply.

> **Status: first release 0.1.9, partly tested on a device.** The software
> runs end to end in the simulation: packet parsing, metadata from
> `export.pdb` over NFS, track selection, receipt rendering, ESC/POS printing,
> button and LED logic, Wi-Fi and web interface, signed updates and the image
> configuration. The way it talks to players and printer is not new: a
> Raspberry Pi 4 announcing itself with a virtual device number, reading
> `export.pdb` over NFS from CDJ-900NXS players and printing raster receipts
> over Bluetooth to the reference printer has been in live use for months.
> This device has also run on a Raspberry Pi 4 with the printer, the button
> and a DS3231 clock: boot, read-only root, first-time setup, web interface,
> Bluetooth printing, setup access point with captive portal, button gestures
> and power cuts work. Test builds of this code (2026-12-15) also worked on a
> DJ network without a DHCP server with a real CDJ-900NXS: Ethernet with the
> fixed link-local fallback, announcing as a virtual device, reading
> `export.pdb` over NFS and a receipt with the playing track on a button
> press, and an update from the web interface. Still to be tested, among
> others, with the 0.1.9 image: Ethernet with a DHCP server, Wi-Fi client
> mode, the Bluetooth printer search and the printer connection while the
> setup access point stays open for hours. The enclosure and the reference
> build's wiring and parts list are designed but not verified on a reference
> build. See the [roadmap](docs/roadmap.md) and the
> [test list](image/README.md#to-be-tested-with-the-019-image).

<p align="center">
  <img src="docs/images/sample-receipt.png" alt="Sample receipt: logo, header, two tracks with title and artist, the tempo master marked, date and time, QR code, footer" width="288">
  <br>
  <em>Sample receipt rendered by the software (invented content, 58 mm paper).</em>
</p>

## How it works

1. The device listens to the status packets that Pro DJ Link players already
   send on the network: which track is loaded on which player, whether it is
   playing, which player is tempo master and, if a link-capable mixer is
   present, which channel is on air.
2. When the button is pressed, it decides which track is "currently playing"
   (see [selection rule](docs/architecture.md#track-selection)).
3. It reads title and artist from the rekordbox `export.pdb` on the player's
   USB stick or SD card over the network, strictly read-only.
4. It renders a receipt and prints it on a built-in 58 mm thermal printer.

Details: [docs/architecture.md](docs/architecture.md) and the
[architecture decision records](docs/adr/).

## Safety promise

The device must never disturb a running DJ set. This is a hard invariant, not
a goal:

- It never takes a player slot. It announces itself with a virtual device
  number from 7 to 15, above every player number, and goes silent at once if
  another device uses the same number.
- It never sends beat packets, never claims tempo master and never takes part
  in sync.
- It never writes to players or media. Media access is read-only, rate limited
  and paused while a player is loading a track.
- It never runs a DHCP server on the DJ network. It takes a DHCP address where
  a DHCP server answers, and otherwise falls back after 15 seconds to a fixed
  link-local address (169.254.0.0/16) derived from the board's serial number,
  like the players have one.
- It never offers its web interface on the DJ network and never connects the
  DJ network to Wi-Fi.
- If it does not know for sure what is playing, it prints nothing and the LED
  ring does not breathe.

Any change that weakens one of these points will not be accepted.

## Configuration

Logo, texts, fonts, QR code, printer and network settings are configured in a
web interface with live preview and test print. The device joins a known
Wi-Fi network, or opens its own password-protected access point for 15 minutes
after power-up (or after a long button press); phones and laptops offer
"Sign in to network" and open the web interface by themselves (captive
portal). A log download helps with troubleshooting. See
[docs/settings.md](docs/settings.md).

## Supported setups

| Setup | Status |
| --- | --- |
| Pioneer DJ / AlphaTheta players that support Pro DJ Link, playing tracks from a rekordbox USB/SD export | Target |
| CDJ-900NXS | Data path proven in live use and verified with this device on 2026-12-15 (test builds, network without DHCP server; milestone M3) |
| CDJ-2000NXS2, CDJ-3000 | Planned (milestone M6, compatibility test) |
| Link-capable mixer for on-air detection | Optional, improves the selection |
| Tracks played from rekordbox on a laptop (Link Export), CDs, unanalysed files | Not supported |
| Engine DJ, Traktor, Serato and other software or hardware ecosystems | Not supported |

The project works with Pioneer DJ / AlphaTheta players that support Pro DJ
Link. Brand and product names are used only to describe compatibility.

## Hardware overview

- Raspberry Pi 4 Model B (built-in Ethernet and USB)
- Battery-powered 58 mm receipt printer with Bluetooth (ESC/POS), e.g. Netum NT-1809DD
- Illuminated push button with LED ring
- DS3231 real-time clock (correct time without internet)
- 5 V supply through a USB-C socket
- 3D-printed enclosure with a magnetic lid

Bill of materials (about 160 EUR), wiring and enclosure: [hardware/](hardware/).
Step by step from the parts to the first receipt: [build guide](docs/build-guide.md).

## Development

The whole software stack is designed to be tested without DJ equipment or a
Raspberry Pi: recorded or synthetic packets, synthetic `export.pdb` fixtures,
and a simulation mode that renders the receipt to a PNG file.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pre-commit install
pytest
```

### Simulation

`track-id-printer simulate` replays a scenario file (players, an optional
mixer, media with invented tracks and a timeline of loads, plays, button
presses) through the whole pipeline and writes the receipts as PNG files. It
needs no network, DJ equipment or Raspberry Pi and does not wait in real time.

```sh
track-id-printer simulate examples/scenarios/transition.toml --out out
track-id-printer simulate examples/scenarios/single-deck.toml --interactive
```

Every press is logged with the simulated time, whether a receipt was printed
and why each deck was or was not selected. With `--interactive` the scenario
runs in real time and every Enter key is a button press (`q` quits). Scenario
format and the example scenarios: [examples/scenarios/](examples/scenarios/).

### Device service and web interface on a computer

The device service runs on a normal computer as well, with fake hardware,
PNG output instead of the printer and the web interface on localhost:

```sh
track-id-printer run --fake-hardware --no-wifi --settings /tmp/tip/settings.json \
    --assets /tmp/tip/assets --png-dir out
```

On stdin, Enter is a button press, `d` a double press and `l` a long press.
It listens for real Pro DJ Link packets on UDP 50000 and 50002 if the computer
is connected to a DJ network, and never sends on these ports. The web
interface alone: `track-id-printer web --settings /tmp/tip/settings.json`.

### Image

The Raspberry Pi OS image is described in [image/](image/) (pi-gen stage,
read-only root, firewall, systemd units, update boot guard).

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licensing

This project uses different licenses for different parts. It is
[REUSE](https://reuse.software/) compliant; every file carries or inherits
its license information (see `REUSE.toml` and `LICENSES/`).

| Part | License |
| --- | --- |
| Software (`src/`, `tests/`, tooling) and its documentation (`README.md`, `docs/` and other files outside `hardware/`) | [GPL-3.0-or-later](LICENSE) |
| Hardware design files and hardware documentation (`hardware/`) | [CERN-OHL-S-2.0](hardware/LICENSE) |
| `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1) | [CC-BY-4.0](LICENSES/CC-BY-4.0.txt) |

The reasoning is recorded in [ADR 0002](docs/adr/0002-software-license-gpl-3.0-or-later.md)
and [ADR 0003](docs/adr/0003-hardware-license-cern-ohl-s-2.0.md). Third-party
components and their licenses are listed in [docs/licenses.md](docs/licenses.md).

## Disclaimer

This is an independent project. It is not affiliated with, endorsed by, or
sponsored by Pioneer DJ, AlphaTheta or any other manufacturer. All trademarks
are the property of their respective owners and are used only to describe
compatibility. The repository contains no firmware, no software and no data
from these manufacturers; all test fixtures are generated synthetically.

The device is provided as is, without warranty. Build and use it at your own
risk.
