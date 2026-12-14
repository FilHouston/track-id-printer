# Wiring

Pin numbers refer to the physical 40-pin header of the Raspberry Pi.

## Power

```mermaid
flowchart LR
    PSU[USB-C power supply<br/>5 V ≥ 3 A] -->|USB-C| SOCK[USB-C panel socket<br/>with CC resistors]
    SOCK -->|5 V| PI[Raspberry Pi<br/>pin 2 5 V, pin 6 GND]
    SOCK -->|5 V| LEDP[LED ring +]
    SOCK -->|5 V: charging only| PRN[Battery receipt printer]
    PI -.->|Bluetooth: receipts| PRN
```

All grounds (USB-C socket, Pi, MOSFET source) are connected to one common
ground. The printer is charged through its USB cable, whose USB-A plug is cut
off: red (VBUS) to 5 V and black (GND) to GND of the USB-C socket, white and
green insulated and not connected. The printer is **not** plugged into the
Pi ([ADR 0021](../docs/adr/0021-charge-the-printer-from-the-power-socket.md));
the receipts go over Bluetooth
([ADR 0019](../docs/adr/0019-print-over-bluetooth.md)).

Feeding 5 V into header pin 2 bypasses the Pi's input protection. Never
connect the Pi's own USB-C power port at the same time.

## Signals

```mermaid
flowchart LR
    subgraph Pi[Raspberry Pi 4 Model B]
        BTN[GPIO17<br/>pin 11]
        PWM[GPIO18 PWM0<br/>pin 12]
        SDA[GPIO2 SDA<br/>pin 3]
        SCL[GPIO3 SCL<br/>pin 5]
        V33[3.3 V<br/>pin 1]
        GND[GND<br/>pin 6/9/14]
    end
    SW[Button contact] --> BTN
    SW --> GND
    CAP[100 nF ceramic] --> BTN
    CAP --> GND
    PWM --> RG[100 Ω] --> G[MOSFET gate]
    G --> RPD[100 kΩ to GND]
    LEDN[LED ring −] --> D[MOSFET drain]
    S[MOSFET source] --> GND
    SDA --> RTC[DS3231]
    SCL --> RTC
    V33 --> RTC
```

| Function | Pi pin | GPIO | Connects to | Notes |
| --- | ---: | --- | --- | --- |
| Button | 11 | GPIO17 | Button contact, other side to GND; 100 nF ceramic capacitor from pin 11 to GND | Internal pull-up, active low; capacitor soldered close to the Pi end of the wire |
| LED ring | 12 | GPIO18 (PWM0) | 100 Ω → MOSFET gate; 100 kΩ gate → GND | MOSFET switches the ring's minus side; ring plus at 5 V |
| RTC data | 3 | GPIO2 (SDA) | DS3231 SDA | |
| RTC clock | 5 | GPIO3 (SCL) | DS3231 SCL | |
| RTC supply | 1 | 3.3 V | DS3231 VCC | |
| Ground | 6, 9, 14 | GND | Common ground | |
| Pi supply | 2 | 5 V | USB-C panel socket VBUS | |

The button input has only the Pi's weak internal pull-up, so an unshielded
wire picks up interference. The 100 nF ceramic capacitor between pin 11 and
GND keeps the input quiet; solder it close to the Pi end of the button wire.
The software also filters the input, but the capacitor is the actual fix.

| Connection | From | To |
| --- | --- | --- |
| Printer | Printer USB cable, red / black | USB-C socket VBUS / GND (charging only; not to the Pi; data over Bluetooth) |
| Network | Pi RJ45 socket | RJ45 panel feed-through |

## Raspberry Pi configuration (set by the image)

- Bluetooth on for the printer (ADR 0019); the UART on GPIO14/15 belongs to
  the Bluetooth controller and is not used otherwise.
- I2C enabled, DS3231 kernel overlay for the RTC.
- Wi-Fi only for configuration: client for known networks, or a
  time-limited access point (ADR 0014); never bridged to Ethernet.

The exact settings are in [image/](../image/README.md).
