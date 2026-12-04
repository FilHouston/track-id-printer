# Enclosure

In progress. The design follows the parts of
[ADR 0017](../../docs/adr/0017-battery-powered-usb-receipt-printer.md).

Requirements:

- Compartment for the battery-powered 58 mm printer (reference model Netum
  NT-1809DD, about 78 × 103.5 × 45.5 mm), with room for its USB plug and
  cable, and a receipt slot in the lid above the paper exit.
- Lid without tools (magnets), so paper roll, the printer's power switch, the
  Pi and its microSD card are reachable.
- Mounting hole for the 19 mm illuminated button on the front.
- RJ45 panel feed-through and USB-C panel socket on the back.
- Mounting for Pi + HAT on standoffs, the RTC module and the MOSFET breakout;
  cable-tie points for the printer's USB cable.
- No heat near the paper; a few vents for the Pi.
- Mounting options for a DJ booth (screw points or cable-tie slots).
- Printable without supports on a common FDM printer (PETG).

Design sources (editable CAD files) and exported STL/STEP files will be placed
here. Both are covered by CERN-OHL-S-2.0.
