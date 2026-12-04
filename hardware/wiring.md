# Wiring

Pin numbers refer to the physical 40-pin header of the Raspberry Pi.

## Power

```mermaid
flowchart LR
    PSU[USB-C PD power supply<br/>9 V ≥ 3 A] -->|USB-C| PD[PD trigger<br/>fixed 9 V]
    PD -->|9 V| CAP[1000 µF] --> PRN[Thermal printer<br/>VH / GND]
    PD -->|9 V| BUCK[Step-down<br/>9 V → 5 V]
    PD -->|9 V| LEDP[LED ring +]
    BUCK -->|5 V| PI[Raspberry Pi<br/>pin 2 5 V, pin 6 GND]
    PI -->|pogo pins| HAT[ETH/USB HUB HAT]
```

All grounds (PD trigger, step-down, printer, Pi, MOSFET source) are connected
to one common ground.

Feeding 5 V into header pin 2 bypasses the Pi's input protection. Set the
step-down converter to 5.1 V before connecting the Pi, and never connect the
Pi's own USB power port at the same time.

## Signals

```mermaid
flowchart LR
    subgraph Pi[Raspberry Pi Zero 2 W]
        TX[GPIO14 TXD<br/>pin 8]
        RX[GPIO15 RXD<br/>pin 10]
        BTN[GPIO17<br/>pin 11]
        PWM[GPIO18 PWM0<br/>pin 12]
        SDA[GPIO2 SDA<br/>pin 3]
        SCL[GPIO3 SCL<br/>pin 5]
        V33[3.3 V<br/>pin 1]
        GND[GND<br/>pin 6/9/14]
    end
    TX --> PRX[Printer RX]
    PTX[Printer TX] --> DIV[10 kΩ / 20 kΩ<br/>divider] --> RX
    SW[Button contact] --> BTN
    SW --> GND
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
| Printer data out | 8 | GPIO14 (TXD) | Printer RX | 3.3 V level |
| Printer data in | 10 | GPIO15 (RXD) | Printer TX via 10 kΩ (top) / 20 kΩ (bottom) divider | Protects the 3.3 V input from 5 V TTL |
| Button | 11 | GPIO17 | Button contact, other side to GND | Internal pull-up, active low |
| LED ring | 12 | GPIO18 (PWM0) | 100 Ω → MOSFET gate; 100 kΩ gate → GND | MOSFET switches the ring's minus side; ring plus at 9 V |
| RTC data | 3 | GPIO2 (SDA) | DS3231 SDA | |
| RTC clock | 5 | GPIO3 (SCL) | DS3231 SCL | |
| RTC supply | 1 | 3.3 V | DS3231 VCC | |
| Ground | 6, 9, 14 | GND | Common ground | |
| Pi supply | 2 | 5 V | Step-down output | Set to 5.1 V first |

## Raspberry Pi configuration (planned for the image, M5)

- UART on GPIO14/15 for the printer, Bluetooth disabled so the full UART is
  available, serial console disabled.
- I2C enabled, DS3231 kernel overlay for the RTC.
- Wi-Fi only for configuration: client for known networks, or a
  time-limited access point (ADR 0014); never bridged to Ethernet.

The exact settings are part of the image build in milestone M5.
