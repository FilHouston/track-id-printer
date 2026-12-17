# Track ID Printer

[![CI](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml)
[![REUSE compliant](https://img.shields.io/badge/REUSE-compliant-green)](https://reuse.software/)
[![Software license: GPL-3.0-or-later](https://img.shields.io/badge/software-GPL--3.0--or--later-blue)](LICENSE)
[![Hardware license: CERN-OHL-S-2.0](https://img.shields.io/badge/hardware-CERN--OHL--S--2.0-blue)](hardware/LICENSE)

**English** | [Deutsch](README.de.md)

**"What's this track?" Press once and take the answer home.**

A small box next to the DJ booth: press the button and it prints the artist
and title of the track that is playing on a 58 mm receipt. Press twice for a
short tracklist (optional setting). It plugs into a Pro DJ Link setup with one
network cable and runs on a Raspberry Pi; no laptop and no cloud.

<p align="center">
  <img src="docs/images/device-demo.webp" alt="A hand presses the illuminated button on the black enclosure; the receipt with the playing track comes out of the slot on top and is torn off" width="480">
  <img src="docs/images/sample-receipt.png" alt="Sample receipt: logo, header, two tracks with title and artist, the tempo master marked, date and time, QR code, footer" width="200">
  <br>
  <em>Left: the device at a DJ booth. Right: a receipt rendered by the software (invented content).</em>
</p>

Start here:

- [Try it without hardware](#try-it-without-hardware): replay a scenario on
  your computer and get the receipts as PNG files.
- [Build it](docs/build-guide.md): from the parts to the first receipt.
- [Compatibility](#supported-setups): what has been tested and what has not.

| At a glance | |
| --- | --- |
| Cost | about 160 EUR for the reference build ([bill of materials](hardware/bom.md)) |
| Computer | Raspberry Pi 4 Model B |
| Printer | battery-powered 58 mm Bluetooth ESC/POS printer, reference model Netum NT-1809DD |
| Tested with | CDJ-900NXS; Ethernet with and without a DHCP server ([status](#status)) |

## What it does

- Prints artist and title of the playing track; optionally date and time,
  album, label, genre, key, year, BPM, a logo, your own header and footer, and
  a QR code (for example a link to a music store search).
- Picks the track the room is actually hearing: on air at the mixer if a
  link-capable mixer is present, past the first and before the last 10 % of
  the track, tempo master first. During a transition the receipt shows both
  tracks.
- Optional tracklist receipt on a double press: the last 3 to 20 tracks that
  were audible.
- Set up from a phone: the device opens its own Wi-Fi access point and a web
  interface with live preview and test print.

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
double press) writes one tracklist receipt with all three tracks. More
scenarios and an interactive mode: [examples/scenarios](examples/scenarios/README.md).

## Status

**First release (0.1.11), early stage.** Image and update bundle are on the
[releases page](https://github.com/FilHouston/track-id-printer/releases).

Verified on a device:

- Boot, read-only root file system, power cuts.
- Setup access point with captive portal and the web interface.
- Bluetooth printing, button gestures, LED ring.
- Ethernet without a DHCP server with a CDJ-900NXS: announcing as a virtual
  device, reading `export.pdb` over NFS, printing the playing track.
- Ethernet with a DHCP server, including a late lease (cable plugged in after
  boot).
- The firewall on Ethernet: the web interface is unreachable there and
  nothing is forwarded between Wi-Fi and Ethernet.
- Wi-Fi client mode with a known network, including the `<hostname>.local`
  name.
- The Bluetooth printer search in the web interface.
- An update from the web interface.

Not yet verified:

- The Bluetooth printer search while a receipt is printing.
- The cause of occasional, self-recovering Bluetooth drop-outs of the printer.
- The "Restart device" button, the log of the previous start, and the rollback
  after a failed update.
- Players other than the CDJ-900NXS.
- The [no-disturbance measurement](docs/testing/README.md) on real players.

The full list is in the [test list](image/README.md#to-be-tested); see also
the [roadmap](docs/roadmap.md).

## Safety design

The device must never disturb a running DJ set. These rules are enforced in
code, by tests and by a firewall on the Ethernet port, and changes that weaken
them are not accepted:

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
  as the players do.
- It never offers its web interface on the DJ network and never connects the
  DJ network to Wi-Fi.
- If it does not know for sure what is playing, it prints nothing and the LED
  ring does not breathe.

**Not yet measured:** the [measurement protocol](docs/testing/README.md) for
real players has not been run. "Does not disturb a set" is a design goal, not
yet a measured result. Run the protocol on your own setup before you use the
device during a live performance.

## How it works

1. The device listens to the status packets that Pro DJ Link players already
   send: which track is loaded on which player, whether it is playing, which
   player is tempo master and, with a link-capable mixer, which channel is on
   air.
2. When a track from a USB stick or SD card is loaded, it reads the rekordbox
   database (`export.pdb`) from that medium over the network, strictly
   read-only, so the metadata is ready before anyone presses the button.
3. On a button press it applies the
   [selection rule](docs/architecture.md#track-selection), renders the receipt
   and sends it to the printer inside the enclosure over Bluetooth.

Details: [docs/architecture.md](docs/architecture.md) and the
[architecture decision records](docs/adr/).

## Requirements

<img src="docs/images/device.jpg" alt="The black 3D-printed enclosure with the illuminated button on the front and the paper slot on top" width="320" align="right">

- Raspberry Pi 4 Model B
- A battery-powered 58 mm Bluetooth ESC/POS receipt printer (reference model:
  Netum NT-1809DD)
- A push button, preferably with an LED ring, and a DS3231 real-time clock
  module (correct time without internet)
- A microSD card (16-32 GB, high-endurance type preferred)
- A USB-C power supply (5 V) and a network cable to the DJ network's switch or
  to a link-capable mixer
- Players that read rekordbox USB/SD exports (`export.pdb`)

The parts list (about 160 EUR), wiring and the 3D-printed enclosure with a
magnetic lid are in [hardware/](hardware/); the
[build guide](docs/build-guide.md) goes step by step from the parts to the
first receipt.

<br clear="right">

## Install

1. Build the hardware, see the [build guide](docs/build-guide.md).
2. Download `track-id-printer-<version>.img.xz` and its `.sha256` file from the
   [latest release](https://github.com/FilHouston/track-id-printer/releases/latest).
   Verify the checksum (`sha256sum -c`), unpack the image (`unxz`)
   and flash it to the microSD card with Raspberry Pi Imager ("Use custom") or
   `dd`. Do not use the Imager's OS customisation. Details:
   [build guide, section 9](docs/build-guide.md#9-flash-the-microsd-card).
3. Before the first start, enter the printer's Bluetooth address in
   `track-id-printer.txt` on the card's boot partition and remove the leading
   `#` (same section). Without this address the device cannot print the access
   data for the setup Wi-Fi.
4. Power on. Hold the button for 5 seconds to print the access data, then set
   up the device in the browser:
   [first start and setup](docs/build-guide.md#10-first-start-and-setup).
5. Updates: upload the signed `.tipbundle` of a newer release on the System
   page: [updates and backups](docs/build-guide.md#12-updates-and-backups).

## Configuration

Logo, texts, fonts, receipt fields, QR code, printer and network settings are
set in the web interface with live preview and test print. The device joins a
known Wi-Fi network, or opens its own password-protected access point for 15
minutes after power-up or after a long button press; phones and laptops then
offer "Sign in to network" and open the web interface by themselves. A log
download helps with troubleshooting. All settings: [docs/settings.md](docs/settings.md).

## Supported setups

| Setup | Status |
| --- | --- |
| Pioneer DJ / AlphaTheta players that support Pro DJ Link, playing tracks from a rekordbox USB/SD export | Target |
| CDJ-900NXS | Verified on a device (network without a DHCP server) |
| CDJ-2000NXS2, CDJ-3000 | Planned (compatibility test open, see [roadmap](docs/roadmap.md)) |
| Link-capable mixer for on-air detection | Optional, improves the selection |
| Tracks played from rekordbox on a laptop (Link Export), CDs, unanalysed files | Not supported |
| Engine DJ, Traktor, Serato and other software or hardware ecosystems | Not supported |

## Limitations

- Metadata comes only from `export.pdb` over NFS. The device does not use the
  dbserver protocol, so rekordbox Link, streaming and laptop sources are not
  supported.
- A button press prints nothing if no deck qualifies under the
  [selection rule](docs/architecture.md#track-selection), for example while
  all faders are down.
- Reading a large `export.pdb` takes a while: the device reads slowly on
  purpose to keep the load on the player low. The status page shows the
  progress.
- Only the reference printer has been tested. It reports no paper status, so
  the device cannot warn when the paper runs out.
- The enclosure and the reference build's wiring and parts list are not
  verified on a reference build.

## Contributing, security and conduct

- [CONTRIBUTING.md](CONTRIBUTING.md): ground rules, development setup,
  simulation, tests and releases.
- [SECURITY.md](SECURITY.md): report vulnerabilities privately through
  GitHub's private vulnerability reporting.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md): Contributor Covenant 2.1.

The Raspberry Pi OS image is described in [image/](image/).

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
