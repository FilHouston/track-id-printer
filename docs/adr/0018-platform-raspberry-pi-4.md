# 0018: Platform Raspberry Pi 4 Model B

- Status: accepted
- Date: 2026-12-05
- Supersedes: [0004](0004-platform-raspberry-pi-zero-2-w.md)

## Context

[ADR 0004](0004-platform-raspberry-pi-zero-2-w.md) chose a Raspberry Pi Zero 2
W with an Ethernet/USB hub HAT. That combination has not been built by anyone
working on the project, and the hardware milestones (M2, M3, M5) can only be
closed on hardware that is actually available for testing. A design that is
never tested cannot be recommended to people who want to rebuild the device.

The Zero 2 W combination also carries risks of its own: the HAT contacts the
Pi's USB test pads with spring pins, its connector positions could not be
confirmed from a drawing, the Ethernet and the printer share one USB 2.0 link
through the HAT's hub, and 512 MB RAM needs a memory bound for large
`export.pdb` files.

A Raspberry Pi 4 Model B is available for testing, is widely sold and has the
required interfaces on board.

## Decision

- **Board:** Raspberry Pi 4 Model B, any memory size (1 GB is enough). It
  replaces the Zero 2 W and the Ethernet/USB hub HAT. The decision on the
  operating system (Raspberry Pi OS Lite, 64-bit) and the language (Python)
  from ADR 0004 stays.
- **Network:** the built-in Gigabit Ethernet port, connected to the RJ45 panel
  feed-through of the enclosure.
- **Printer:** the battery-powered USB receipt printer of
  [ADR 0017](0017-battery-powered-usb-receipt-printer.md) connects to one of
  the Pi's own USB-A ports (data and charging) instead of a port of the HAT.
- **Power:** unchanged from ADR 0017: 5 V from the USB-C panel socket into
  header pin 2 and GND (pin 6). The Pi's own USB-C port stays unused.
- **Enclosure:** the electronics compartment is designed for the Pi 4. Other
  boards need an adapted compartment.

## Consequences

- Every part of the reference build is available to the project, so the
  hardware milestones can be run and the "untested" markers in the
  documentation can be resolved step by step.
- No spring-pin contact and no USB hub between the Pi and the network: the
  Ethernet port is a separate controller, and the printer has a USB port to
  itself.
- At least 1 GB RAM: the memory bound for large `export.pdb` files becomes a
  safeguard instead of a necessity. Size limits that were derived from 512 MB
  (for example the upload limit for update bundles in
  [ADR 0015](0015-update-bundles.md)) stay as they are; they are still
  reasonable.
- Higher power draw than the Zero 2 W: the Pi 4 draws roughly 0.6 A idle and
  up to about 1.3 A under load, plus the printer's charging current through
  the Pi's USB ports (shared limit 1.2 A). A 5 V supply with at least 3 A is
  required. The actual draw is measured in M2.
- The Pi 4 gets warmer than the Zero 2 W. The enclosure has vents over the
  electronics compartment and room for a small passive heat sink.
- Larger and more expensive than the Zero 2 W with HAT: the board measures
  about 85 × 56 mm instead of 65 × 30 mm, and in December 2026 a Pi 4 costs
  roughly 58–72 EUR against about 41 EUR for Zero 2 W and HAT. Many makers
  already own a Pi 4, which offsets the price. The enclosure grows
  accordingly.
- The Pi 4 has one Wi-Fi radio, like the Zero 2 W, so the reasoning of
  [ADR 0014](0014-wifi-client-and-timed-access-point.md) is unchanged.
- The software still uses nothing beyond Ethernet, USB, GPIO, PWM and I2C, so
  other 64-bit Raspberry Pi boards with Ethernet (3 B+, 5, or a Zero 2 W with
  an Ethernet adapter) are expected to run it, but they are not tested and do
  not fit the enclosure without changes.

## Alternatives considered

- **Keep the Zero 2 W and HAT:** smaller and slightly more frugal, but nobody
  on the project can test it, so it would stay a paper design.
- **Raspberry Pi 5:** faster and has a built-in RTC, but needs more power
  (5 A supply for full USB current), costs more and brings no advantage for
  this workload.
- **Raspberry Pi 3 B+:** cheaper and less power-hungry, but Ethernet runs over
  USB 2.0 at about 300 Mbit/s, and its connector layout differs from the Pi 4,
  so the enclosure could not serve both.
