# 0004: Platform Raspberry Pi Zero 2 W, Raspberry Pi OS Lite, Python

- Status: superseded by [0018](0018-platform-raspberry-pi-4.md)
- Date: 2026-12-04

## Context

The device needs wired Ethernet, a UART, GPIO with PWM, I2C, enough memory to
hold the relevant parts of a large `export.pdb` (up to tens of MB), and enough
CPU to render a receipt image in well under a second. It should be cheap,
available and familiar to makers.

## Decision

- **Board:** Raspberry Pi Zero 2 W with an Ethernet/USB hub HAT (Waveshare
  ETH/USB HUB HAT or equivalent).
- **Operating system:** Raspberry Pi OS Lite, 64-bit.
- **Language:** Python 3.11 or newer, typed, checked with `mypy --strict`.

## Consequences

- 512 MB RAM is enough for in-memory metadata of typical exports; very large
  exports need a memory bound (only the tables needed for printing are kept).
- Python makes the project approachable for contributors; performance-critical
  parts (PDB page parsing) must avoid needless copying.
- The Zero 2 W has limited availability at times; the software does not depend
  on board-specific features beyond UART, GPIO, PWM and I2C, so other Raspberry
  Pi models work as well.

## Alternatives considered

- **ESP32 with Ethernet (e.g. W5500/LAN8720):** cheaper and boots instantly,
  but an NFS client, PDB parsing over large files, Unicode font rendering and a
  setup web server are hard to fit and hard to test.
- **Raspberry Pi 3/4/5:** built-in Ethernet, but larger, more power-hungry and
  more expensive.
- **Rust or Go:** better performance and single binaries, but a smaller pool of
  contributors in this niche; can be reconsidered for hot paths later.
