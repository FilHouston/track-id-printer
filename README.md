# Track ID Printer

[![CI](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml)
[![REUSE compliant](https://img.shields.io/badge/REUSE-compliant-green)](https://reuse.software/)
[![Software license: GPL-3.0-or-later](https://img.shields.io/badge/software-GPL--3.0--or--later-blue)](LICENSE)
[![Hardware license: CERN-OHL-S-2.0](https://img.shields.io/badge/hardware-CERN--OHL--S--2.0-blue)](hardware/LICENSE)

**English** | [Deutsch](README.de.md)

**"What's this track?" Press once and take the answer home.**

Plug a Raspberry Pi into a Pro DJ Link setup and print the artist and title of
the playing track on a 58 mm receipt. Enable double press for a short
tracklist (a setting, off by default). No laptop or cloud required: one network cable to the DJ switch, one
USB-C power supply. The receipt can also show date and time, album, BPM, a logo
and a QR code.

<p align="center">
  <img src="docs/images/sample-receipt.png" alt="Sample receipt: logo, header, two tracks with title and artist, the tempo master marked, date and time, QR code, footer" width="288">
  <br>
  <em>Sample receipt rendered by the software (invented content, 58 mm paper).</em>
</p>

Start here:

- [Try it without hardware](#try-it-without-hardware): replay a scenario on
  your computer and get the receipts as PNG files.
- [Build it](docs/build-guide.md): from the parts to the first receipt.
- [Compatibility](#supported-setups): what has been tested and what has not.

| At a glance | |
| --- | --- |
| Cost | about 160 EUR for the reference build ([bill of materials](hardware/)) |
| Computer | Raspberry Pi 4 Model B |
| Printer | 58 mm Bluetooth ESC/POS printer, reference model Netum NT-1809DD |
| Tested with | CDJ-900NXS on a network without a DHCP server ([status](#status)) |

## Try it without hardware

The software runs without DJ equipment, a Raspberry Pi or a printer. You need
a checkout of this repository and Python 3.11 or newer in an activated virtual
environment:

```sh
python -m pip install -e .
python -m track_id_printer simulate examples/scenarios/transition.toml --out out
python -m track_id_printer simulate examples/scenarios/tracklist.toml --out out
```

The first scenario (two decks on air, then one faded out) writes two receipts
as PNG files into `out/`. The second (three tracks played in sequence, then a
double press) writes one tracklist receipt with all three tracks. File names
look like `receipt-20261216-171544-0001.png`. More scenarios and an
interactive mode: [examples/scenarios](examples/scenarios/README.md).

## Status

**First release (0.1.10), early stage.** Read the lists below and the
[limitations](#limitations) before you build or use it. The first release is
not published yet; until it is, there is no image to download.

Verified on a device (test builds of this release's code):

- Boot, read-only root file system, power cuts.
- Setup access point with captive portal and the web interface.
- Bluetooth printing, button gestures, LED ring (breathing and access-point
  blink).
- Ethernet without a DHCP server with a CDJ-900NXS: announcing as a virtual
  device, `export.pdb` over NFS, a receipt with the playing track.
- An update from the web interface.

Not yet verified:

- Ethernet with a DHCP server and Wi-Fi client mode.
- The Bluetooth printer search in the web interface.
- A long-term printer connection while the setup access point is open.
- The boot guard's rollback after a failed update.
- Players other than the CDJ-900NXS.
- The [no-disturbance protocol](docs/testing/README.md) on real players.

The full list is in the [test list](image/README.md#to-be-tested); see also
the [roadmap](docs/roadmap.md).

## Trademarks and independence

Pioneer DJ, rekordbox, CDJ and Pro DJ Link are trademarks of AlphaTheta
Corporation. Raspberry Pi is a trademark of Raspberry Pi Ltd. The Bluetooth
word mark is owned by Bluetooth SIG, Inc. Netum is a trademark of its owner.
This project is not affiliated with or endorsed by any of them. Brand and
product names are used only to describe compatibility.

The Pro DJ Link and `export.pdb` handling was implemented independently from
publicly available protocol documentation (for example the
[DJ Link Ecosystem Analysis](https://djl-analysis.deepsymmetry.org/) by Deep
Symmetry) and own observation. The repository contains no firmware, software
or data from the manufacturers; all test fixtures are generated synthetically
(see [docs/licenses.md](docs/licenses.md)).

## How it works

1. The device listens to the status packets that Pro DJ Link players already
   send on the network: which track is loaded on which player, whether it is
   playing, which player is tempo master and, if a link-capable mixer is
   present, which channel is on air.
2. When the button is pressed, it decides which track is "currently playing"
   (see [selection rule](docs/architecture.md#track-selection)).
3. It reads title and artist from the rekordbox `export.pdb` on the player's
   USB stick or SD card over the network, strictly read-only.
4. It renders a receipt and prints it on the battery-powered 58 mm Bluetooth thermal printer inside the
   enclosure.

Details: [docs/architecture.md](docs/architecture.md) and the
[architecture decision records](docs/adr/).

## Safety design

The device is designed never to disturb a running DJ set. These rules are
fixed rules of the design:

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

These rules are enforced in code, by tests and by a firewall on the Ethernet
port. Changes that weaken one of these points are not accepted.

The measurement protocol for real players
([docs/testing/README.md](docs/testing/README.md)) has not been run yet. "Does
not disturb a set" is therefore a design goal, not yet proven by measurement.
Do not use the device in a live performance before you have run the protocol
on your own setup.

## Requirements

- Raspberry Pi 4 Model B
- A 58 mm Bluetooth ESC/POS receipt printer with a battery (reference model:
  Netum NT-1809DD)
- A push button, preferably illuminated (the LED ring is optional), and a
  DS3231 real-time clock module
- A microSD card (16-32 GB, high-endurance type preferred)
- A network cable to the DJ network's switch, or to a link-capable mixer
- Players that read rekordbox USB/SD exports (`export.pdb`)

The exact parts list, wiring and enclosure are in [hardware/](hardware/) and
the [build guide](docs/build-guide.md#2-parts-and-tools).

## Install

1. Build the hardware, see the [build guide](docs/build-guide.md).
2. Download `track-id-printer-<version>.img.xz` and its `.sha256` file from the
   [latest release](https://github.com/FilHouston/track-id-printer/releases/latest),
   once one is published (until the first release is published there is no
   image to download; [try the simulation](#try-it-without-hardware) in the
   meantime). Verify the checksum (`sha256sum -c`), unpack the image (`unxz`)
   and flash it to the microSD card with Raspberry Pi Imager ("Use custom") or
   `dd`. Do not use the Imager's OS customisation. Details:
   [build guide, section 9](docs/build-guide.md#9-flash-the-microsd-card).
3. Before the first start, enter the printer's Bluetooth address in
   `track-id-printer.txt` on the card's boot partition and remove the leading
   `#` (same section). Without this address the printer cannot print the
   access data for the setup Wi-Fi.
4. Power on. Hold the button for 5 seconds to print the access data, then set
   up the device in the browser:
   [first start and setup](docs/build-guide.md#10-first-start-and-setup).
5. Updates: upload the signed `.tipbundle` of a newer release on the System
   page: [updates and backups](docs/build-guide.md#12-updates-and-backups).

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
| CDJ-900NXS | Data path verified on a device with test builds (network without a DHCP server); the no-disturbance measurement has not been run |
| CDJ-2000NXS2, CDJ-3000 | Planned (compatibility test open, see [roadmap](docs/roadmap.md)) |
| Link-capable mixer for on-air detection | Optional, improves the selection |
| Tracks played from rekordbox on a laptop (Link Export), CDs, unanalysed files | Not supported |
| Engine DJ, Traktor, Serato and other software or hardware ecosystems | Not supported |

## Limitations

- Only the CDJ-900NXS has been tested. Other players are untested.
- Metadata comes only from `export.pdb` over NFS. The device does not use the
  dbserver protocol, so rekordbox Link, streaming and laptop sources are not
  supported.
- Track data is read when a track from a USB stick or SD card is loaded.
- It prints only when the [selection rule](docs/architecture.md#track-selection)
  finds a qualifying deck; otherwise a button press prints nothing.
- Only the reference printer model has been tested.
- The enclosure and the reference build's wiring and parts list are not
  verified on a reference build.
- The no-disturbance measurement on real players has not been run (see
  [Safety design](#safety-design)).

## Hardware overview

- Raspberry Pi 4 Model B (built-in Ethernet and USB)
- Battery-powered 58 mm receipt printer with Bluetooth (ESC/POS), e.g. Netum NT-1809DD
- Illuminated push button with LED ring
- DS3231 real-time clock (correct time without internet)
- 5 V supply through a USB-C socket
- 3D-printed enclosure with a magnetic lid

Bill of materials (about 160 EUR), wiring and enclosure: [hardware/](hardware/).
Step by step from the parts to the first receipt: [build guide](docs/build-guide.md).

## Contributing, security and conduct

- [CONTRIBUTING.md](CONTRIBUTING.md): ground rules, development setup,
  simulation, tests and releases. The software runs without DJ equipment or a
  Raspberry Pi: `pip install -e '.[dev]'`, then `pytest`.
- [SECURITY.md](SECURITY.md): report vulnerabilities privately through
  GitHub's private vulnerability reporting.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md): Contributor Covenant 2.1.

The Raspberry Pi OS image is described in [image/](image/).

## Licensing

This project uses different licenses for different parts. It is
[REUSE](https://reuse.software/) compliant; every file carries or inherits
its license information (see `REUSE.toml` and `LICENSES/`).

| Part | License |
| --- | --- |
| Software (`src/`, `tests/`, tooling) and its documentation (`README.md`, `docs/` and other files outside `hardware/`) | [GPL-3.0-or-later](LICENSE) |
| Hardware design files and hardware documentation (`hardware/`) | [CERN-OHL-S-2.0](hardware/LICENSE) |
| `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1) | [CC-BY-4.0](LICENSES/CC-BY-4.0.txt) |
| Bundled receipt font (IBM Plex Sans) | [OFL-1.1](LICENSES/OFL-1.1.txt), see [docs/licenses.md](docs/licenses.md) |

The reasoning is recorded in [ADR 0002](docs/adr/0002-software-license-gpl-3.0-or-later.md)
and [ADR 0003](docs/adr/0003-hardware-license-cern-ohl-s-2.0.md). Third-party
components and their licenses are listed in [docs/licenses.md](docs/licenses.md).

## Disclaimer

The device is provided as is, without warranty. Build and use it at your own
risk.
