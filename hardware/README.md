# Hardware

Hardware design files and documentation for the Track ID Printer.

Everything in this directory is licensed under the
[CERN Open Hardware Licence Version 2 – Strongly Reciprocal](LICENSE)
(CERN-OHL-S-2.0), see [ADR 0003](../docs/adr/0003-hardware-license-cern-ohl-s-2.0.md).

| File | Content |
| --- | --- |
| [bom.md](bom.md) | Bill of materials with indicative prices |
| [wiring.md](wiring.md) | Wiring plan and power distribution |
| [enclosure/](enclosure/) | 3D-printable enclosure: STL, STEP, print settings, hardware |

Step-by-step assembly, image build and first setup: [build guide](../docs/build-guide.md)
([Deutsch](../docs/build-guide.de.md)).

Status: the electronics (Raspberry Pi 4, Bluetooth printer Netum NT-1809DD,
button, DS3231 clock and the power supply of
[ADR 0021](../docs/adr/0021-charge-the-printer-from-the-power-socket.md)) have
run on a device with a 0.1.7 image. The enclosure, the LED ring and the rest
of the reference build's wiring and parts list are designed but not built or
tested: not verified on a reference build.

Building and operating the device is at your own risk. Use a proper power
supply, and keep the printer's battery and the paper away from heat sources.
