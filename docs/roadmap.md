# Roadmap

## Status (December 2026)

| Milestone | Software | On hardware |
| --- | --- | --- |
| M1 Simulation | done | — |
| M2 Printing on real hardware | done (ESC/POS over Bluetooth, button, LED, RTC) | verified on a device: Bluetooth printing, button, LED ring (breathing and access-point blink; paper-out pattern not available: the printer reports no paper status), RTC |
| M3 Operation with CDJ-900NXS | software done (listener, announcer, service, test protocol); exit criterion open (two-hour test set not run) | device test partly done: verified on a device (test builds, 2026-12-15, network without DHCP server): Ethernet with the link-local fallback, announcing as virtual device 7, player status, `export.pdb` over NFS, receipt on a button press; verified on a device (2026-12-16): Ethernet with a DHCP server, including a late lease; open: players other than the CDJ-900NXS, the no-disturbance measurement on real players |
| M4 Setup interface | done (Wi-Fi, web interface, designer, status page) | verified on a device, including Wi-Fi client mode and the Bluetooth printer search (2026-12-16); open: the search during a running print |
| M5 Robust image | software done (image configuration, signed updates, boot guard); exit criterion open (100 random power cuts not run) | device test partly done (boot, read-only root, data partition, power cuts, polkit, update from the web interface incl. system files and trial boot confirmation, fixed address on Ethernet, firewall on Ethernet in operation); open: boot guard rollback, log of the previous start, the `/data` fix of the boot guard |
| M6 Compatibility test | — | open |

The enclosure and the rest of the reference build's wiring and
parts list are designed but not built or tested (not verified on a reference
build). They are not open milestone work.

The data path does not start from zero: announcing with a virtual device
number, reading `export.pdb` over NFS from CDJ-900NXS players and printing
raster receipts over Bluetooth to the reference printer are described in
[ADR 0019](adr/0019-print-over-bluetooth.md) and
[ADR 0020](adr/0020-announce-with-a-virtual-device-number.md). The image has run on a
Raspberry Pi 4 with the printer, the button and a DS3231 clock, and test
builds of this code were verified with a CDJ-900NXS on a network without DHCP
server (2026-12-15); on 2026-12-16 the 0.1.11 code was also verified on a
network with a DHCP server, with the firewall on Ethernet, in Wi-Fi client
mode and with the Bluetooth printer search. What remains is the rest of the
test list and players other than the CDJ-900NXS. The list is in
[image/README.md](../image/README.md#to-be-tested); every
open issue describes what has to be verified.

Each milestone exists as a
[GitHub milestone](https://github.com/FilHouston/track-id-printer/milestones)
with its issues. Milestones are done when their exit criteria are met, not on
a date.

## M1 – Simulation

Milestone: [M1](https://github.com/FilHouston/track-id-printer/milestone/1) · first issue: [#1](https://github.com/FilHouston/track-id-printer/issues/1)

Captured or synthetic packets plus synthetic `export.pdb` fixtures produce a
receipt as a PNG file, on any computer.

- Pro DJ Link packet parser (keep-alive, status, mixer presence) with tests.
- Synthetic `export.pdb` fixture builder; PDB parser for tracks and artists.
- Read-only NFSv2 client tested against an in-process fake server.
- `TrackSource` interface and the Pro DJ Link + `export.pdb` implementation.
- Selection rule (ADR 0013) with table-driven tests.
- Receipt layout and PNG output; font choice.
- Simulation CLI: replay a scenario, press "button" on the keyboard, get PNGs.

**Exit:** `track-id-printer simulate <scenario>` produces correct receipts for
the scenarios single deck, transition, mixed-out master with and without
mixer, track just started, no metadata.

## M2 – Printing on real hardware

Milestone: [M2](https://github.com/FilHouston/track-id-printer/milestone/2) · first issue: [#2](https://github.com/FilHouston/track-id-printer/issues/2)

- ESC/POS raster output to the printer over Bluetooth (ADR 0019).
  The printer is charged directly from the USB-C socket (ADR 0021).
- Button and breathing LED ring on GPIO; DS3231 time.
- First wiring documented in `hardware/`.

**Exit:** a receipt from the simulation scenario prints on the 58 mm printer
from the Pi, triggered by the real button. Met on a device. The LED ring runs on
the test device (paper-out pattern not available: the printer reports no paper
status); the enclosure is not verified on a reference build and is not open
work.

## M3 – Operation with CDJ-900NXS

Milestone: [M3](https://github.com/FilHouston/track-id-printer/milestone/3) · first issue: [#3](https://github.com/FilHouston/track-id-printer/issues/3)

- Live listener on the DJ network; NFS reading with rate limiting and pauses
  during track loads.
- Announcer with a virtual device number (ADR 0020). Measured: effect of NFS
  reads on track loading times.
- Test protocol for "does not disturb a set" (load times, link loads, sync,
  master handover) with and without the device:
  [no-disturbance-protocol.md](testing/no-disturbance-protocol.md).

**Exit:** a two-hour test set on CDJ-900NXS players without any measurable
disturbance, with correct receipts. Not run yet; the data path itself has been
verified on a device (see the status table).

## M4 – Setup interface

Milestone: [M4](https://github.com/FilHouston/track-id-printer/milestone/4) · first issue: [#4](https://github.com/FilHouston/track-id-printer/issues/4)

- Wi-Fi client for known networks and time-limited access point
  (ADR 0014); access point on demand with printed credentials.
- Web interface with admin password: receipt design with live preview and
  test print, behaviour, printer, network and system settings
  ([settings.md](settings.md)).
- Status page for troubleshooting on site.
- Settings partition with atomic writes; export and import of settings.

**Exit:** a fresh device is configured from a phone in under five minutes.

## M5 – Robust image

Milestone: [M5](https://github.com/FilHouston/track-id-printer/milestone/5) · first issue: [#5](https://github.com/FilHouston/track-id-printer/issues/5)

- Reproducible Raspberry Pi OS Lite image build: read-only overlay root, RTC,
  DHCP client with fallback to a fixed link-local address, Wi-Fi client and
  access point profiles, firewall on Ethernet. The configuration and the pi-gen recipe are
  in [`image/`](../image/README.md) (issue #34); what was verified on a device
  and what is still untested is listed there.
- Signed update bundles applied atomically, with automatic rollback
  ([ADR 0015](adr/0015-update-bundles.md)); update from USB stick and via the
  web interface.
- Power-loss test (repeated unplugging during operation and during setup).

**Exit:** 100 random power cuts without corruption; update and rollback work.
Open. Power cuts during operation (not 100 of them), an update from the web
interface and the trial boot confirmation have been verified on a device; the
rollback after a failed trial boot and the 100-cut series are open.

## M6 – Compatibility test CDJ-2000NXS2 / CDJ-3000

Milestone: [M6](https://github.com/FilHouston/track-id-printer/milestone/6) · first issue: [#6](https://github.com/FilHouston/track-id-printer/issues/6)

- Run the [M3 test protocol](testing/no-disturbance-protocol.md) on
  CDJ-2000NXS2 and CDJ-3000 setups, with and without a link-capable mixer.
- Record results in a compatibility table in the README; turn deviations into
  synthetic test cases.

**Exit:** compatibility table published; any player-specific handling covered
by tests.
