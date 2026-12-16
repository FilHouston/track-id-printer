# 0019: Send receipts to the printer over Bluetooth

- Status: accepted; power path superseded by [0021](0021-charge-the-printer-from-the-power-socket.md)
- Date: 2026-12-06
- Supersedes: [0017](0017-battery-powered-usb-receipt-printer.md) (data path)

## Context

[ADR 0017](0017-battery-powered-usb-receipt-printer.md) chose a
battery-powered 58 mm receipt printer (reference model Netum NT-1809DD) and
sent the receipt over USB. Bluetooth was rejected because of pairing,
reconnects and radio interference in a crowded venue.

How the reference printer behaves on USB (USB printer class or serial device,
whether it stays on) was never observed. Its Bluetooth path is known: an
earlier, separate setup on a Raspberry Pi 4 printed to the reference model
over Bluetooth Classic SPP (RFCOMM), with ESC/POS raster images
(`GS v 0`, 384 dots wide), logo and QR code. The problems named in ADR 0017
were solved there:

- **Pairing:** the printer only needs to be trusted once (`trust`); it does
  not ask for a PIN.
- **Reconnects:** a connection that stays open between receipts can die
  unnoticed. Opening a fresh connection for every receipt avoids that state;
  setting up the connection takes 0.2–0.7 s, negligible against the print
  mechanism.
- **Readiness:** without an open connection the device cannot know whether the
  printer is reachable, so it proves it with a short connection every 20
  seconds instead of assuming it. Two failed checks in a row make the printer
  "not reachable"; the state only drives the LED ring and the status page, a
  press always tries to print.

Inside the enclosure, Pi and printer are a few centimetres apart, so range and
interference from the crowd do not matter.

## Decision

- **Data path:** Bluetooth Classic SPP over an RFCOMM socket opened directly
  by the application (printer address and channel, default channel 1), one
  fresh connection per receipt, one retry after a short pause, then the
  receipt is dropped and the error is shown. Reachability is probed
  periodically; the LED ring only signals "ready" after a successful probe.
- **Power:** the printer stays connected to a USB port of the Pi, but only to
  charge its battery. This supersedes the USB data path of ADR 0017; the
  printer model, the enclosure and the power supply stay.
- **Image:** Bluetooth is enabled; the UART is no longer reserved for a
  printer. The printer is trusted once from the web interface.

## Consequences

- No dependence on how a printer model presents itself on USB; no udev rules
  or device-file permissions for the printer.
- Any battery-powered ESC/POS printer with Bluetooth SPP can be used without a
  software change; only its address is configured.
- The Pi 4 has one chip for Wi-Fi and Bluetooth. A Wi-Fi client connection
  and Bluetooth printing have run at the same time on the same board; the
  time-limited access point of [ADR 0014](0014-wifi-client-and-timed-access-point.md)
  uses the same chip in access point mode, which it supports alongside
  Bluetooth.
- A printer that is switched off or out of battery shows up as
  "not ready" within one probe interval instead of failing silently on the
  next press.
- Receipts are not printed faster than over USB, but the transfer time is
  small against the print mechanism at receipt lengths.

## Alternatives considered

- **USB (ADR 0017):** no radio, but the printer's USB behaviour is unknown and
  would need a separate transport for each possible device class.
- **A permanently open Bluetooth connection:** saves the connection setup, but
  dies unnoticed between receipts.
- **`rfcomm bind` with a device file:** needs a system service that creates
  the binding at boot, and a connection error only shows when writing.
