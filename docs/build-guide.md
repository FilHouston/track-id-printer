<!--
SPDX-FileCopyrightText: 2026 Fil Houston
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Build guide

**English** | [Deutsch](build-guide.de.md)

This guide takes you from a pile of parts to a working Track ID Printer: parts,
tools, wiring, image build, flashing, first setup and use at the DJ booth.

> **Status: no device has been built yet.** The steps below follow the
> [bill of materials](../hardware/bom.md), the [wiring plan](../hardware/wiring.md)
> and the [image configuration](../image/README.md), but they have not been
> carried out on real hardware (milestones M2–M5, see the
> [roadmap](roadmap.md)). Steps marked **UNTESTED** are expected to need
> corrections. If you build one, please report what worked and what did not in
> an [issue](https://github.com/FilHouston/track-id-printer/issues) – that is
> exactly the information the open milestones need.

Building and operating the device is at your own risk. The printer draws high
peak currents, and a wiring mistake on the 9 V rail can destroy the Raspberry Pi.

## Contents

1. [What you will build](#1-what-you-will-build)
2. [Parts and tools](#2-parts-and-tools)
3. [Prepare and test the parts](#3-prepare-and-test-the-parts)
4. [Wire the power supply](#4-wire-the-power-supply)
5. [Wire the signals](#5-wire-the-signals)
6. [Check before the first power-up](#6-check-before-the-first-power-up)
7. [Enclosure](#7-enclosure)
8. [Build the image](#8-build-the-image)
9. [Flash the microSD card](#9-flash-the-microsd-card)
10. [First start and setup](#10-first-start-and-setup)
11. [Use at the DJ booth](#11-use-at-the-dj-booth)
12. [Updates and backups](#12-updates-and-backups)
13. [Troubleshooting](#13-troubleshooting)

## 1. What you will build

A small box with a 58 mm thermal printer in the front panel, one illuminated
button, a network socket and a USB-C power input on the back. Inside:

```mermaid
flowchart LR
    PSU[USB-C PD power supply] --> PD[PD trigger 9 V]
    PD --> PRN[Thermal printer]
    PD --> BUCK[Step-down 9 V → 5 V] --> PI[Raspberry Pi Zero 2 W<br/>+ Ethernet/USB HAT]
    PD --> LED[LED ring of the button]
    PI -->|UART| PRN
    PI -->|GPIO| BTN[Button + LED ring]
    PI -->|I2C| RTC[DS3231 real-time clock]
    PI -->|Ethernet| SW[DJ network switch]
```

- The Pi listens passively to the Pro DJ Link network and reads track titles
  from the players' USB sticks or SD cards, strictly read-only
  ([architecture](architecture.md)).
- A press on the button prints the track that is playing. The LED ring
  "breathes" whenever a press would print.
- Configuration happens over Wi-Fi in a web interface; the web interface is
  never reachable on the DJ network.

## 2. Parts and tools

### Parts

The full list with specifications and example prices (about 133 EUR) is in
[hardware/bom.md](../hardware/bom.md). In short:

| # | Part | Note |
| ---: | --- | --- |
| 1 | Raspberry Pi Zero 2 WH | "H" = GPIO header already soldered |
| 2 | Waveshare ETH/USB HUB HAT | Ethernet port for the DJ network |
| 3 | microSD card 16–32 GB | High-endurance type preferred |
| 4 | 58 mm panel-mount thermal printer, TTL serial, ESC/POS | e.g. QR701, QR204 or compatible |
| 5 | 57 mm thermal paper rolls | Check the maximum roll diameter of your printer |
| 6 | Illuminated push button 16 or 19 mm, momentary, LED ring 12 V | |
| 7–8 | DS3231 RTC module + CR2032 cell | Non-charging variant, see [3.3](#33-real-time-clock) |
| 9 | USB-C PD trigger, fixed 9 V, ≥ 2 A | |
| 10 | Step-down converter 9 V → 5 V, ≥ 2.5 A | Adjustable or fixed 5 V |
| 11 | Logic-level N-channel MOSFET, 100 Ω and 100 kΩ resistors | Switches the LED ring |
| 12 | 10 kΩ and 20 kΩ resistors, 1000 µF / 16 V capacitor | Level divider and supply buffer |
| 13 | USB-C power supply with Power Delivery, 9 V ≥ 3 A | 27–30 W |
| 14 | RJ45 panel feed-through | |
| 15 | Enclosure | 3D printed, see [7](#7-enclosure) |
| 16 | Wire, connectors, M2.5 standoffs and screws, heat-set inserts | |

You also need a network cable to the DJ switch.

### Tools

- Soldering iron, solder, side cutter, wire stripper, heat-shrink tubing
- Multimeter (voltage and continuity) – required, not optional
- Small screwdriver for the trimmer of the step-down converter
- 3D printer (or a print service) for the enclosure
- For the software: a Linux computer (x86-64 or ARM) with Docker, git,
  Python 3.11 or newer and a microSD card reader. On an x86-64 computer also
  `qemu-user-static` with binfmt support (Debian/Ubuntu package
  `qemu-user-static`).
- A phone or laptop with Wi-Fi and a browser for the setup

## 3. Prepare and test the parts

Test every part on its own before anything is connected to the Pi. A fault
found here costs minutes; found later, it can cost the Pi.

### 3.1 USB-C PD trigger

1. Plug the PD trigger into the USB-C power supply.
2. Measure the output: it must show about 9 V. Some triggers have a solder
   jumper or a small switch for the voltage; set it to 9 V.
3. If you measure 5 V, the power supply does not offer 9 V or the trigger is
   not set correctly. Do not continue until you see 9 V.

### 3.2 Step-down converter

The Pi is fed directly through header pin 2. That bypasses its input
protection, so the voltage must be right **before** the Pi is connected.

1. Connect the converter input to the 9 V output of the PD trigger
   (observe polarity).
2. Without a load, measure the output and turn the trimmer until it reads
   **5.1 V**. A fixed 5 V module needs no adjustment; still measure it.
3. Mark the trimmer with a dot of paint or nail polish so it is not moved by
   accident.

### 3.3 Real-time clock

The DS3231 keeps the time while the device is unplugged; the device has no
internet on the DJ network.

1. Many cheap DS3231 modules contain a charging circuit (a diode and a
   resistor near the battery holder) meant for rechargeable cells. With a
   normal CR2032 this circuit must go: desolder the diode, or buy a module
   that is sold as non-charging. Check the circuit of your module.
2. Insert the CR2032.
3. The module is tested later through the Pi (`/dev/rtc0`, I2C address 0x68).

### 3.4 Thermal printer

1. Insert a paper roll as shown on the printer.
2. Connect the printer's power input (often labelled VH and GND) to the 9 V
   output of the PD trigger.
3. Most of these printers print a self-test page when the feed button is held
   while the power is switched on. The page usually shows the configured
   **baud rate**. Note it; you will enter it in the web interface later
   (default in the software: 9600).
4. Note the pin labels of the data connector (typically RX, TX, GND, sometimes
   DTR). Labels differ between models; the printer's data sheet is the
   reference.

The printer draws short peaks of 1.5–2.5 A while printing dark areas. Use
wires of at least 0.5 mm² (AWG 20) for its supply.

### 3.5 Button and LED ring

An illuminated button has two separate parts: the switch contacts and the LED
ring.

1. Find the switch contacts with the multimeter in continuity mode: the pair
   that connects while the button is pressed (often labelled C and NO). The
   NC contact is not used.
2. Find the LED contacts (often marked + and −) and briefly connect them to
   9 V: the ring must light up. A ring rated for 12 V with a built-in resistor
   runs at 9 V slightly dimmer, which is intended. A ring rated for 5 V or
   without a built-in resistor needs an additional series resistor.

## 4. Wire the power supply

All grounds are connected to **one common ground**: PD trigger, step-down
converter, printer, Pi and the MOSFET source.

```mermaid
flowchart LR
    PSU[USB-C PD power supply<br/>9 V ≥ 3 A] -->|USB-C| PD[PD trigger<br/>fixed 9 V]
    PD -->|9 V| CAP[1000 µF] --> PRN[Thermal printer<br/>VH / GND]
    PD -->|9 V| BUCK[Step-down<br/>9 V → 5 V]
    PD -->|9 V| LEDP[LED ring +]
    BUCK -->|5.1 V| PI[Raspberry Pi<br/>pin 2 5 V, pin 6 GND]
```

1. **Printer:** 9 V and GND from the PD trigger to the printer's power input.
   Solder the 1000 µF capacitor directly at the printer's power connector:
   the **minus stripe to GND**, the other leg to 9 V. A reversed electrolytic
   capacitor can burst.
2. **Step-down converter:** input from 9 V and GND of the PD trigger.
3. **LED ring plus:** to 9 V. The minus side of the ring is switched by the
   MOSFET (section 5).
4. **Do not connect the Pi yet.** Its supply (pin 2 = 5 V, pin 6 = GND) comes
   last, after the check in section 6.

Never power the Pi through its own micro-USB port while it is wired to the
step-down converter.

## 5. Wire the signals

Pin numbers are the physical numbers of the Pi's 40-pin header. Pin 1 has the
square solder pad and sits at the end of the header next to the microSD slot;
odd numbers are on the inner row, even numbers on the edge of the board. Full
reference: [hardware/wiring.md](../hardware/wiring.md).

| What | Pi pin | GPIO | To |
| --- | ---: | --- | --- |
| Printer data out | 8 | GPIO14 (TXD) | Printer RX |
| Printer data in | 10 | GPIO15 (RXD) | Printer TX via voltage divider |
| Button | 11 | GPIO17 | Button contact; other contact to GND |
| LED ring | 12 | GPIO18 | 100 Ω → MOSFET gate |
| RTC data | 3 | GPIO2 (SDA) | DS3231 SDA |
| RTC clock | 5 | GPIO3 (SCL) | DS3231 SCL |
| RTC supply | 1 | 3.3 V | DS3231 VCC |
| Ground | 6, 9, 14 | GND | Common ground |
| Pi supply | 2 | 5 V | Step-down output (5.1 V) |

### 5.1 Ethernet/USB HAT

The Waveshare HAT sits **under** the Pi Zero and contacts its USB test pads
with spring (pogo) pins; it does not use the GPIO header.

1. Screw the Pi and the HAT together with the M2.5 standoffs supplied with the
   HAT, so that the pogo pins press evenly on the pads.
2. Connect the RJ45 panel feed-through to the HAT's network socket.

### 5.2 Printer data line (UART)

1. Pi pin 8 (TXD) → printer **RX**.
2. Printer **TX** → voltage divider → Pi pin 10 (RXD). The divider protects the
   3.3 V input of the Pi from the 5 V signal of the printer:

   ```text
   Printer TX ──[ 10 kΩ ]──┬──── Pi pin 10 (RXD)
                           │
                        [ 20 kΩ ]
                           │
                          GND
   ```

3. Printer data GND → common ground.

If the printer has a DTR or busy pin, leave it unconnected; the software
works without it.

### 5.3 Button

1. One switch contact → Pi pin 11 (GPIO17).
2. The other switch contact → GND (for example pin 9).

No resistor is needed: the software switches on the Pi's internal pull-up.

### 5.4 LED ring with MOSFET

The Pi cannot drive a 9 V LED ring directly. The MOSFET switches the ring's
minus side; the Pi controls the MOSFET and dims the ring with PWM.

```text
9 V ────────────── LED ring +
                   LED ring − ──── MOSFET drain
Pi pin 12 ──[100 Ω]──┬────────── MOSFET gate
                     │
                  [100 kΩ]
                     │
GND ─────────────────┴────────── MOSFET source
```

- The 100 kΩ resistor between gate and GND keeps the ring off while the Pi
  boots.
- Check the pin order in the data sheet of your MOSFET. For the AO3400 in
  SOT-23 it is usually 1 = gate, 2 = source, 3 = drain; for the IRLZ34N in
  TO-220 seen from the front: gate, drain, source.

### 5.5 Real-time clock

1. DS3231 VCC → Pi pin 1 (3.3 V). **Not** 5 V.
2. GND → common ground.
3. SDA → pin 3, SCL → pin 5.

Many DS3231 modules have their own pull-up resistors on SDA and SCL; that is
fine at 3.3 V.

## 6. Check before the first power-up

Unplug the power supply and go through this list with the multimeter:

- [ ] No continuity between 9 V and GND.
- [ ] No continuity between 5 V (pin 2) and GND.
- [ ] No connection between the 9 V rail and any Pi pin.
- [ ] Capacitor polarity: minus stripe on GND.
- [ ] Voltage divider: 10 kΩ on the printer side, 20 kΩ to GND.
- [ ] RTC on 3.3 V (pin 1), not on 5 V.
- [ ] The micro-USB power port of the Pi is free.

Then plug in the power supply **without** the microSD card and measure again:
9 V at the printer, 5.1 V between pin 2 and pin 6. Without a card the Pi does
not boot; this step only checks the voltages. Unplug again.

## 7. Enclosure

The enclosure has not been designed yet; it follows after the first hardware
build, when the dimensions are fixed ([hardware/enclosure/](../hardware/enclosure/README.md)).
Until then, build the device on a board or in a ready-made project box.

Requirements if you design your own:

- Cut-out for the panel-mount printer with access to the paper compartment.
- Hole for the 16 or 19 mm button.
- RJ45 feed-through and USB-C input on the back.
- Standoffs for Pi + HAT, mounting for step-down converter, PD trigger and RTC.
- Ventilation for the step-down converter; no heat near the paper (thermal
  paper darkens with heat).
- Screw holes or cable-tie slots for mounting in a DJ booth.
- Printable without supports, e.g. in PETG.

Designs are welcome as a contribution under CERN-OHL-S-2.0.

## 8. Build the image

There is no downloadable image yet; you build it yourself. The process is
described in detail in [image/README.md](../image/README.md). The whole
section is **UNTESTED**: no image has been built so far.

The result is a Raspberry Pi OS Lite (Bookworm, 64-bit) with a read-only root
file system, without SSH and without login. The application lives on its own
data partition.

### 8.1 Get the source code

```sh
git clone https://github.com/FilHouston/track-id-printer.git
cd track-id-printer
```

### 8.2 Optional: create an update key

Without a key, the device accepts no software updates; you would have to
reflash the card for every new version. With a key you can install signed
updates from the web interface later ([ADR 0015](adr/0015-update-bundles.md)).

```sh
mkdir -p ~/tip-keys/public
openssl genpkey -algorithm ed25519 -out ~/tip-keys/tip-1.key
openssl pkey -in ~/tip-keys/tip-1.key -pubout -out ~/tip-keys/public/tip-1.pem
```

- The file name of the public key without `.pem` (here `tip-1`) is the key id
  that you give when building a bundle.
- Keep the private key (`tip-1.key`) offline and make a backup. If it is lost,
  existing devices only accept updates again after reflashing.

### 8.3 Build the operating system image

```sh
TIP_UPDATE_KEYS=~/tip-keys/public image/build.sh
```

Leave out `TIP_UPDATE_KEYS=…` if you skipped 8.2. The script clones pi-gen
(branch `bookworm-arm64`) into `build/pi-gen`, adds the project's stage and
runs the Docker build. That takes a while (often an hour or more). The result
is a compressed image in `build/pi-gen/deploy/`. Unpack it:

```sh
unxz build/pi-gen/deploy/*.img.xz
```

### 8.4 Build the application wheels

The application and its Python dependencies go onto the data partition as
wheels for 64-bit ARM and Python 3.11 (the system Python of Bookworm).
`gpiozero` and `lgpio` must **not** be included; the image provides them.

```sh
image/scripts/build-wheelhouse.sh
```

On a 64-bit ARM computer with Python 3.11 the script uses pip directly; on any
other computer it runs pip in the public container image
`python:3.11-slim-bookworm` for ARM (Docker with `qemu-user-static`, see
[tools](#tools)). The result lands in `build/wheelhouse/` and is checked
automatically: every wheel must fit the image, and the application wheel must
be there exactly once. The dependencies are the exact versions of
`requirements/device.txt`, checked against their hashes.

Alternatively, download the artifact `wheelhouse-aarch64-cp311` of the latest
successful run of the
[Wheelhouse workflow](https://github.com/FilHouston/track-id-printer/actions/workflows/wheelhouse.yml)
(a GitHub account is needed to download artifacts) and unpack it to
`build/wheelhouse/`. The workflow builds the same wheels on GitHub-hosted ARM
runners and tests that they install and start.

### 8.5 Add the data partition

```sh
sudo image/scripts/add-data-partition.sh build/pi-gen/deploy/<image>.img build/wheelhouse 0.0.0
```

This appends the partition `tipdata` (1.5 GiB by default, `DATA_SIZE_MIB`
changes it), creates the virtual environment, installs the wheels and marks
release `0.0.0` as the current one. Without the wheelhouse the device has
nothing to start.

## 9. Flash the microSD card

1. Write the `.img` to the card, either with Raspberry Pi Imager
   ("Choose OS" → "Use custom") or with `dd`:

   ```sh
   sudo dd if=build/pi-gen/deploy/<image>.img of=/dev/<card> bs=4M conv=fsync status=progress
   ```

   Check the device name with `lsblk` first – `dd` overwrites the target
   without asking.
2. In Raspberry Pi Imager, **do not** use the OS customisation (user name,
   Wi-Fi, SSH). The image has no first-boot step and is not meant to be
   changed this way.
3. Insert the card into the Pi.

## 10. First start and setup

### 10.1 Power on

1. Optionally connect the network socket to a switch.
2. Plug in the USB-C power supply. The first boot can take a minute or two.
3. The device finds no known Wi-Fi network and therefore opens its own access
   point for 15 minutes. The LED ring flashes briefly every two seconds while
   the access point is open.

### 10.2 Get the access data

The access point password is generated at the first start. For security, it is
only printed on demand:

1. Hold the button for **5 seconds**.
2. The printer prints a receipt "Setup access" with network name
   (`track-id-printer-…`), password and address (`http://10.42.0.1`).

This receipt is also the first test of printer, button and wiring. If nothing
comes out, see [troubleshooting](#13-troubleshooting).

### 10.3 First-time setup in the browser

1. Connect your phone or laptop to the Wi-Fi network from the receipt.
2. Open `http://10.42.0.1`.
3. The page "First-time setup" asks for:
   - **Admin password** (10 to 128 characters). It protects the web
     interface. There is no way to recover it: if it is lost, only
     reflashing the card helps, and that deletes all settings.
   - **Wi-Fi country** (two letters, e.g. DE, GB, US). It selects the legal
     channels and transmit power.
   - **Time zone** (e.g. Europe/Berlin).
4. "Save and continue" stores the settings, logs you in and opens the
   settings overview.

### 10.4 Recommended settings

| Page | What to do |
| --- | --- |
| Printer | Set the **serial speed** to the baud rate from the self-test page (3.4). Paper width 58 mm. Print the **test pattern**; if the print is too faint or too dark, set heating time and heating dots, save, test again. |
| Receipt | Design the receipt: logo (PNG or JPEG), header and footer, track fields, optional QR code. The live preview shows the result before saving. Then **test print**. |
| Network | Add your home Wi-Fi as a known network, so you can configure the device later without the access point. Change the access point password if you like. |
| System | Set the clock from the browser if the device has no internet access; after that the RTC keeps the time. Export the settings as a backup. |

All settings are described in [docs/settings.md](settings.md).

## 11. Use at the DJ booth

### Connect

1. Plug the network cable into a free port of the DJ network switch, or into a
   LAN port of a link-capable mixer that has a built-in hub.
2. Plug in the power supply. The device takes an address by DHCP if a server
   exists and in any case a link-local address (169.254.x.x), like the
   players. Nothing has to be configured on the DJ side.

Tracks must be played from a USB stick or SD card that was exported with
rekordbox. Tracks from a laptop (Link Export), CDs and unanalysed files are
not supported.

### Operate

| Indication / gesture | Meaning |
| --- | --- |
| LED ring breathes | A press would print now. |
| LED ring dark | Nothing is printable (no player, no track playing, or the device is not sure). A press prints nothing. |
| Short flash every 2 s | The setup access point is open. |
| Fast blinking | The printer reports paper out (if supported by the printer). |
| Short press | Prints the current track (with two audible tracks: both, the tempo master marked). |
| Double press | Prints the last played tracks, if "Tracklist receipt" is on. |
| Hold 5 s | Opens the access point for 15 minutes and prints the access data. |

After a print, the button is blocked for the cooldown (10 s by default), and at
most 4 receipts per minute are printed (adjustable).

Which track counts as "currently playing" is explained in the
[selection rule](architecture.md#track-selection). The status page in the web
interface shows on site what a press would print and why.

### What the device never does

It never takes a player number, never sends beats, never becomes tempo master,
never writes to players or media and never serves anything on the DJ network.
Details: [README – Safety promise](../README.md#safety-promise).

## 12. Updates and backups

- **Settings backup:** System page → export. The file contains everything
  except passwords. It can be imported on another device to clone a setup.
- **Software update:** build a bundle (`track-id-printer-bundle build`, then
  `sign` with your private key) and upload the `.tipbundle` on the System page.
  The update is refused while players were seen on the DJ network within the
  last 60 seconds. After the upload the device restarts and tests the new
  version; if it does not come up healthy, it returns to the previous one
  automatically ([ADR 0015](adr/0015-update-bundles.md)).
- **Operating system:** is updated by flashing a new image. Export the
  settings first and import them afterwards.

## 13. Troubleshooting

| Problem | Likely cause and fix |
| --- | --- |
| Pi does not start, green LED stays off | No 5 V at pin 2: check the step-down output and the PD trigger (9 V?). |
| Pi restarts while printing | Voltage drop from printer peaks: capacitor at the printer missing or reversed, wires too thin, power supply below 27 W or without 9 V. |
| Long press prints nothing | Printer TX/RX swapped, wrong baud rate (printer default differs from 9600), printer data GND missing, no paper. |
| Print shows random characters | Baud rate does not match: set the value from the self-test page on the Printer page. |
| Print too faint | Increase heating time on the Printer page; check the supply voltage under load. |
| LED ring never lights | MOSFET pins swapped, gate resistor missing, ring plus not on 9 V. |
| LED ring always on | MOSFET drain and source swapped, or the MOSFET is defective. |
| Button does nothing | Contact on NC instead of NO, or not connected to pin 11 / GND. |
| Wrong time after power-up | RTC battery empty or missing, charging diode not removed (battery drained), SDA/SCL swapped. Set the clock on the System page. |
| Access point not visible | The 15-minute window has expired: hold the button for 5 seconds. |
| Web interface unreachable through the network cable | Intended: the web interface is only offered on Wi-Fi. |
| LED never breathes during a set | Status page: are the players listed? Were the tracks exported with rekordbox? Is the device connected to the same switch as the players? |

If none of this helps, open an
[issue](https://github.com/FilHouston/track-id-printer/issues/new/choose) with
the content of the status page and a description of your setup (player models,
mixer, switch). Do not post track titles from your library.
