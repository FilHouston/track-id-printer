# 0021: Charge the printer directly from the power socket

- Status: accepted
- Date: 2026-12-07
- Supersedes: [0019](0019-print-over-bluetooth.md) (power path)

## Context

[ADR 0019](0019-print-over-bluetooth.md) kept the printer's USB cable plugged
into a USB-A port of the Raspberry Pi, only to charge the printer's battery.
In practice this connection never worked reliably: with the printer on the
Pi's USB port the Pi ran into problems. A Pi 4 limits all its USB ports
together to 1.2 A, and the printer's charging current flows through the Pi's
supply path and its USB power switch. The printer also enumerates as a USB
device on the Pi although no data is exchanged over USB.

## Decision

- **Printer power:** the printer's USB cable is no longer plugged into the
  Pi. Its USB-A plug is cut off; the plus wire (red, VBUS) goes to 5 V and the
  minus wire (black, GND) to GND of the USB-C panel socket, in parallel to the
  Pi's supply. The data wires (white D−, green D+) are not connected and are
  insulated individually.
- **Data path:** unchanged, Bluetooth Classic SPP (ADR 0019).
- **Power supply:** unchanged, 5 V ≥ 3 A through the USB-C panel socket.

## Consequences

- The printer charges whenever the device is powered, but its charging
  current no longer passes through the Pi or its USB port limit.
- The printer has no USB connection to the Pi at all; nothing appears on the
  Pi's USB bus.
- The supply wires from the socket carry the current of Pi, LED ring and
  printer; the printer's pair is wired directly at the socket, not looped
  through the Pi's header pins.
- One more pair of solder joints at the socket. Swapped wires put reverse
  voltage on the printer, so polarity is checked with the multimeter before
  the first power-up.
- Without connected data wires the printer only sees a plain 5 V source. If
  a printer model charges too slowly this way, its charging current has to be
  measured (M2).
- The enclosure's cable route to the Pi's USB port is no longer needed; the
  cable runs from the printer to the USB-C socket instead.

## Alternatives considered

- **Keep charging from the Pi's USB port (ADR 0019):** the setup that caused
  the problems.
- **USB-A female breakout wired to the socket:** keeps the printer cable
  intact, but needs an extra part and space in the enclosure; the cut cable is
  simpler.
- **Separate power supply for the printer:** a second cable at the venue,
  against the goal of one power supply.
