# 0017: Battery-powered 58 mm receipt printer on USB

- Status: accepted; data path superseded by [0019](0019-print-over-bluetooth.md)
- Date: 2026-12-05

## Context

The first hardware plan used a 58 mm panel-mount printer with a TTL serial
interface on the Pi's UART (QR701, QR204 or compatible). That design needs a
9 V supply for the printer (USB-C PD trigger), a step-down converter for the
Pi, a level divider on the printer's TX line and a large buffer capacitor
against the printer's current peaks. The panel cut-out also ties the enclosure
to one printer model, and the 9600 baud default makes a typical receipt take
30–45 seconds to transfer (see [architecture](../architecture.md#receipt)).

Small battery-powered 58 mm receipt printers (for example the Netum
NT-1809DD) are widely available, understand ESC/POS, have their own paper
compartment with a lid and connect over USB and Bluetooth. A unit of this type
was already used in an earlier prototype enclosure.

## Decision

- **Printer:** a battery-powered 58 mm ESC/POS receipt printer with a USB
  interface, reference model Netum NT-1809DD. It lies in a compartment of the
  enclosure; the receipt leaves through a slot in the lid.
- **Data path:** USB, from the printer to one of the USB-A ports of the
  Ethernet/USB hub HAT. The same cable charges the printer's battery.
  Bluetooth is not used.
- **Power:** the whole device runs on 5 V from a USB-C panel socket (with CC
  pull-down resistors, so any USB-C power supply delivers 5 V). The PD
  trigger, the step-down converter, the level divider and the buffer capacitor
  are dropped.
- **LED ring:** runs on 5 V and is still switched by a logic-level MOSFET from
  a PWM pin, because a GPIO pin cannot drive it directly.
- **Lid:** held by magnets, so paper roll, the printer's power switch, the Pi
  and its microSD card are reachable without tools.

## Consequences

- Fewer parts, no 9 V rail and no level shifting: fewer ways to destroy the Pi
  with a wiring mistake.
- USB is much faster than 9600 baud serial; the transfer time of a receipt
  no longer limits how fast it comes out.
- The printer's battery buffers its current peaks, so the Pi's supply sees
  little more than the charging current. Supply, Pi and HAT must still deliver
  that current; it has to be measured on real hardware (M2).
- The software needs a USB printer transport. Depending on the model the
  printer appears as a USB printer (`/dev/usb/lp0`, kernel driver `usblp`) or
  as a serial device (`/dev/ttyACM0`). The existing serial back end covers the
  second case with a different port; the first case needs a small device-file
  transport. Which one applies is determined in M2. The image configuration
  (UART, device access of the service) follows from that.
- Battery printers switch themselves off after some idle time on battery and
  must be switched on after a power cut. Whether the reference model stays on
  while powered over USB has to be tested; if not, this is a documented
  limitation.
- The enclosure no longer depends on a panel cut-out, but on the outer
  dimensions of the printer. Other battery printers need an adapted
  compartment.
- ESC/POS raster support (`GS v 0`) of the reference model is assumed from the
  manufacturer's ESC/POS claim and is verified in M2.

## Alternatives considered

- **Panel-mount TTL printer on the UART** (previous plan): cleaner front panel
  and no battery, but more power electronics, a model-specific cut-out and
  slow serial transfer.
- **Bluetooth to the same printer:** no cable, but pairing, reconnects and
  radio interference in a crowded venue make it less reliable, and the printer
  would still need power for charging.
