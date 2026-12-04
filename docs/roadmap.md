# Roadmap

Each milestone exists as a
[GitHub milestone](https://github.com/FilHouston/track-id-printer/milestones)
with its issues. Milestones are done when their exit criteria are met, not on
a date.

## M1 – Simulation

Captured or synthetic packets plus synthetic `export.pdb` fixtures produce a
receipt as a PNG file, on any computer.

- Pro DJ Link packet parser (keep-alive, status, mixer presence) with tests.
- Synthetic `export.pdb` fixture builder; PDB parser for tracks and artists.
- Read-only NFSv2 client tested against an in-process fake server.
- `TrackSource` interface and the Pro DJ Link + `export.pdb` implementation.
- Selection rule (ADR 0007) with table-driven tests.
- Receipt layout and PNG output; font choice.
- Simulation CLI: replay a scenario, press "button" on the keyboard, get PNGs.

**Exit:** `track-id-printer simulate <scenario>` produces correct receipts for
the scenarios single deck, transition, on-air with mixer, no metadata.

## M2 – Printing on real hardware

- ESC/POS raster output over UART; band size and speed measured.
- Button and breathing LED ring on GPIO; DS3231 time.
- First wiring built and documented in `hardware/`.

**Exit:** a receipt from the simulation scenario prints on the 58 mm printer
from the Pi, triggered by the real button.

## M3 – Operation with CDJ-900NXS

- Live listener on the DJ network; NFS reading with rate limiting and pauses
  during track loads.
- Measured: does a non-announcing listener receive status packets? Effect of
  NFS reads on track loading times.
- Test protocol for "does not disturb a set" (load times, link loads, sync,
  master handover) with and without the device.

**Exit:** a two-hour test set on CDJ-900NXS players without any measurable
disturbance, with correct receipts.

## M4 – Setup interface

- Setup mode via button at power-up; Wi-Fi access point with printed
  credentials.
- Web interface: logo, header and footer, QR target, clock, test print.
- Settings partition with atomic writes.

**Exit:** a fresh device is configured from a phone in under five minutes.

## M5 – Robust image

- Reproducible Raspberry Pi OS Lite image build: read-only overlay root, RTC,
  UART, DHCP client with link-local fallback, Wi-Fi off by default.
- Update bundle format with integrity check; update from USB stick and via the
  setup interface.
- Power-loss test (repeated unplugging during operation and during setup).

**Exit:** 100 random power cuts without corruption; update and rollback work.

## M6 – Compatibility test CDJ-2000NXS2 / CDJ-3000

- Run the M3 test protocol on CDJ-2000NXS2 and CDJ-3000 setups, with and
  without a link-capable mixer.
- Record results in a compatibility table in the README; turn deviations into
  synthetic test cases.

**Exit:** compatibility table published; any player-specific handling covered
by tests.
