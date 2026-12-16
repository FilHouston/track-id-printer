# Bill of materials

Indicative prices in EUR, as of December 2026, single quantities, without
shipping. Shops are examples only (no affiliate links); equivalent parts from
any supplier work.

| # | Part | Specification | Example source | Qty | Price (EUR) |
| ---: | --- | --- | --- | ---: | ---: |
| 1 | Raspberry Pi 4 Model B | Any memory size, 1 GB is enough (built-in Gigabit Ethernet and 4× USB-A) | Berrybase, Reichelt, Pimoroni | 1 | 57.90 |
| 2 | Heat sink | Small passive heat sink for the Pi 4's processor, about 14 × 14 mm, at most 6 mm high, self-adhesive | Electronics retailers | 1 | 2.00 |
| 3 | microSD card | 16–32 GB, A1, high-endurance type preferred | Reichelt | 1 | 9.90 |
| 4 | Thermal printer | Battery-powered 58 mm receipt printer with Bluetooth SPP and USB charging, ESC/POS; reference model Netum NT-1809DD (about 78 × 103.5 × 45.5 mm) | Online retailers | 1 | 39.90 |
| 5 | Thermal paper | 57 mm wide rolls, at most 40 mm diameter, phenol-free (pack of 5) | Stationery shops | 1 pack | 4.90 |
| 6 | Illuminated push button | 19 mm metal panel mount (M19 thread), momentary, LED ring rated 5 V or 6 V (built-in resistor) | AliExpress, Reichelt | 1 | 6.50 |
| 7 | Real-time clock | DS3231 module, I2C, with CR2032 holder (non-charging variant, or charging diode removed) | Electronics retailers | 1 | 4.50 |
| 8 | Coin cell | CR2032 | Any | 1 | 1.00 |
| 9 | USB-C panel socket | USB-C receptacle with wire leads and snap-in latches, rated ≥ 3 A, **with 5.1 kΩ CC pull-down resistors** | Online retailers | 1 | 1.50 |
| 10 | MOSFET | Logic-level N-channel, e.g. AO3400 (SOT-23 on breakout) or IRLZ34N; plus 100 Ω gate and 100 kΩ pull-down resistors | Reichelt | 1 set | 1.00 |
| 11 | USB-C power supply | 5 V (ideally 5.1 V) ≥ 3 A (15 W) | Electronics retailers | 1 | 9.90 |
| 12 | USB cable | USB-A to the printer's USB connector for charging (often supplied with the printer); the USB-A plug is cut off and the cable soldered to the USB-C socket | Any | 1 | – |
| 13 | RJ45 panel feed-through | Panel-mount RJ45 extension, short cable, Cat 5e or better | Electronics retailers | 1 | 5.90 |
| 14 | Enclosure | 3D printed, PETG, base and lid about 230 g, optional mounting bracket about 110 g, see [enclosure/](enclosure/) | Own print | 1 | 7.50 |
| 15 | Wiring and mechanics | Stranded wire, JST-XH or Dupont connectors, 4 × M2.5 × 6 screws, heat-set inserts (4 × M2.5, 4 × M3), 12 disc magnets, 6 × 3 mm, cable ties; full list in [enclosure/](enclosure/README.md#hardware) | Electronics retailers | 1 set | 7.00 |
| 16 | Ceramic capacitor | 100 nF, 50 V, X7R (ceramic, leaded or SMD on breakout); soldered between button input and GND | Electronics retailers | 1 | 0.10 |
| | **Total** | | | | **159.50** |

Not included: network cable to the DJ switch, tools, solder.

## Notes

- **Printer:** the reference model is chosen for its size, its own paper
  compartment and its ESC/POS support (see
  [ADR 0017](../docs/adr/0017-battery-powered-usb-receipt-printer.md)); it
  receives the receipts over Bluetooth
  ([ADR 0019](../docs/adr/0019-print-over-bluetooth.md)). Other
  battery-powered 58 mm printers with Bluetooth SPP and ESC/POS raster support
  should work, but need an adapted printer compartment in the enclosure.
- **USB-C socket:** without the two 5.1 kΩ resistors on the CC pins, USB-C
  power supplies (and USB-C to USB-C cables) deliver no voltage at all. Check
  the product description, or measure: each CC pin to GND reads about 5.1 kΩ.
- **Raspberry Pi:** the reference board is the Pi 4 Model B
  ([ADR 0018](../docs/adr/0018-platform-raspberry-pi-4.md)); a Pi 4 you already
  own works with any memory size. The price is the lowest offer found in
  December 2026; the 2 GB variant costs about 72 EUR. Other boards need an
  adapted enclosure.
- **Power budget:** the Pi 4 draws roughly 0.6 A idle and up to about 1.3 A
  under load; the printer charges its battery directly from the USB-C socket,
  not through the Pi's USB ports
  ([ADR 0021](../docs/adr/0021-charge-the-printer-from-the-power-socket.md)).
  A 3 A supply is the minimum;
  a supply with 5.1 V, such as the official Raspberry Pi 4 supply, leaves
  margin for the voltage drop under load. The actual currents have not been
  measured.
- **LED ring:** a ring rated for 5 V or 6 V with built-in resistor runs
  directly on the 5 V rail. A 12 V ring stays very dim at 5 V; a ring without
  built-in resistor needs a series resistor.
- **RTC module:** common DS3231 modules have a charging circuit for
  rechargeable cells; with a CR2032 remove the diode or buy a non-charging
  module.
