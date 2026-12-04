# Bill of materials

Indicative prices in EUR, as of December 2026, single quantities, without
shipping. Shops are examples only (no affiliate links); equivalent parts from
any supplier work.

| # | Part | Specification | Example source | Qty | Price (EUR) |
| ---: | --- | --- | --- | ---: | ---: |
| 1 | Raspberry Pi Zero 2 WH | Zero 2 W with pre-soldered GPIO header | Berrybase, Reichelt, Pimoroni | 1 | 22.90 |
| 2 | Ethernet/USB hub HAT | Waveshare ETH/USB HUB HAT (RJ45 100 Mbit/s + 3× USB 2.0), connects via pogo pins | Berrybase, Waveshare | 1 | 16.90 |
| 3 | microSD card | 16–32 GB, A1, high-endurance type preferred | Reichelt | 1 | 9.90 |
| 4 | Thermal printer | 58 mm panel-mount receipt printer, TTL serial, ESC/POS, 5–9 V supply (e.g. QR701, QR204 or compatible) | AliExpress, electronics retailers | 1 | 26.90 |
| 5 | Thermal paper | 57 mm wide rolls that fit the printer's paper compartment (usually ≤ 30–40 mm diameter), phenol-free | Stationery shops | 5 | 4.90 |
| 6 | Illuminated push button | 16 or 19 mm panel mount, momentary, LED ring rated 12 V (built-in resistor) | AliExpress, Reichelt | 1 | 6.50 |
| 7 | Real-time clock | DS3231 module, I2C, with CR2032 holder (non-charging variant, or charging diode removed) | Electronics retailers | 1 | 4.50 |
| 8 | Coin cell | CR2032 | Any | 1 | 1.00 |
| 9 | USB-C PD trigger | Fixed 9 V output, ≥ 2 A | AliExpress, electronics retailers | 1 | 3.90 |
| 10 | Step-down converter | 9 V → 5 V, ≥ 2.5 A continuous, synchronous buck | AliExpress, electronics retailers | 1 | 3.50 |
| 11 | MOSFET | Logic-level N-channel, e.g. AO3400 (SOT-23 on breakout) or IRLZ34N; plus 100 Ω gate and 100 kΩ pull-down resistors | Reichelt | 1 set | 1.50 |
| 12 | Passive parts | 10 kΩ + 20 kΩ voltage divider (printer TX → Pi RX), 1000 µF / 16 V capacitor at the printer supply | Reichelt | 1 set | 1.50 |
| 13 | USB-C power supply | USB Power Delivery with 9 V ≥ 3 A (27–30 W) | Electronics retailers | 1 | 14.90 |
| 14 | RJ45 panel feed-through | Panel-mount RJ45 extension, short cable, Cat 5e or better | Electronics retailers | 1 | 5.90 |
| 15 | Enclosure | 3D printed, PETG, about 150 g filament | Own print | 1 | 4.50 |
| 16 | Wiring and mechanics | Stranded wire, JST-XH or Dupont connectors, M2.5 standoffs and screws, heat-set inserts | Electronics retailers | 1 set | 4.00 |
| | **Total** | | | | **133.20** |

Not included: network cable to the DJ switch, tools, solder.

## Notes

- **Printer supply:** thermal printers draw short peaks of about 1.5–2.5 A
  while printing dark areas. The 9 V rail from the PD trigger feeds the printer
  directly; the 1000 µF capacitor close to the printer buffers the peaks.
- **Printer logic level:** many of these printers use 5 V TTL levels on their
  TX line. The voltage divider protects the Pi's 3.3 V RX input. The Pi's TX
  (3.3 V) is accepted by the printers listed above; verify with your model.
- **LED ring:** a 12 V-rated ring runs visibly at 9 V and stays well within
  ratings. A ring rated for 5 V or without built-in resistor needs a series
  resistor.
- **RTC module:** common DS3231 modules have a charging circuit for
  rechargeable cells; with a CR2032 remove the diode or buy a non-charging
  module.
- **Availability:** the Raspberry Pi Zero 2 W is sometimes hard to get. Other
  Raspberry Pi models work too, at higher cost and size.
