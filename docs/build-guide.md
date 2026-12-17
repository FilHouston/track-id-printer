<!--
SPDX-FileCopyrightText: 2026 Fil Houston
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Build guide

**English** | [Deutsch](build-guide.de.md)

This guide takes you from a pile of parts to a working Track ID Printer: parts,
tools, wiring, image build, flashing, first setup and use at the DJ booth.

> **Status: partly tested on a device.** A Raspberry Pi 4 with the Bluetooth
> printer Netum NT-1809DD, the button, the LED ring and a DS3231 clock has
> run: boot, read-only root, data partition, first-time setup, web
> interface, Bluetooth printing, setup access point with captive portal,
> button gestures, setting the clock and power cuts work, and so does the
> power supply of section 4 (USB-C panel socket with the printer's soldered
> charging cable). Test builds of this code were also run on a DJ
> network without a DHCP server with a real CDJ-900NXS (Ethernet with the
> fixed link-local fallback, Pro DJ Link, `export.pdb` over NFS, a receipt on
> a button press, an update from the web interface). Ethernet with a DHCP
> server, Wi-Fi client mode and the Bluetooth printer search have been
> verified with the 0.1.11 code. Steps marked
> **UNTESTED** are still to be checked with the 0.1.11 image (see the
> [test list](../image/README.md#to-be-tested)) and are
> expected to need corrections. Steps marked **not verified on a reference
> build** are designed but not built or tested: the enclosure and the wiring
> of the rest of the reference build. If you build one, please
> report what worked and what did not in an
> [issue](https://github.com/FilHouston/track-id-printer/issues) – that is
> exactly the information the open milestones need.

Building and operating the device is at your own risk. A wiring mistake on the
5 V supply can destroy the Raspberry Pi.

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

A small box with a battery-powered 58 mm receipt printer under a magnetic lid,
one illuminated button on the front, a network socket and a USB-C power input
on the back. Inside:

```mermaid
flowchart LR
    PSU[USB-C power supply 5 V] --> SOCK[USB-C panel socket]
    SOCK --> PI[Raspberry Pi 4 Model B]
    SOCK --> LED[LED ring of the button]
    SOCK -->|5 V: charging| PRN[Battery receipt printer]
    PI -.->|Bluetooth: receipts| PRN
    PI -->|GPIO| BTN[Button + LED ring]
    PI -->|I2C| RTC[DS3231 real-time clock]
    PI -->|Ethernet| SW[DJ network switch]
```

- The Pi joins the Pro DJ Link network as an extra device (never as a player)
  and reads track titles
  from the players' USB sticks or SD cards, strictly read-only
  ([architecture](architecture.md)).
- A press on the button prints the track that is playing. The LED ring
  "breathes" whenever a press would print.
- Configuration happens over Wi-Fi in a web interface; the web interface is
  never reachable on the DJ network.

## 2. Parts and tools

### Parts

The full list with specifications and example prices (about 160 EUR) is in
[hardware/bom.md](../hardware/bom.md). In short:

| # | Part | Note |
| ---: | --- | --- |
| 1 | Raspberry Pi 4 Model B | Any memory size; Ethernet for the DJ network, Bluetooth for the printer |
| 2 | Small passive heat sink for the Pi 4 | At most 6 mm high |
| 3 | microSD card 16–32 GB | High-endurance type preferred |
| 4 | Battery-powered 58 mm receipt printer with USB, ESC/POS | Reference model Netum NT-1809DD |
| 5 | 57 mm thermal paper rolls | At most 40 mm diameter |
| 6 | Illuminated push button 19 mm, momentary, LED ring 5 V or 6 V | |
| 7–8 | DS3231 RTC module + CR2032 cell | Non-charging variant, see [3.2](#32-real-time-clock) |
| 9 | USB-C panel socket with CC resistors | See [3.1](#31-usb-c-panel-socket) |
| 10 | Logic-level N-channel MOSFET, 100 Ω and 100 kΩ resistors | Switches the LED ring |
| 11 | USB-C power supply, 5 V ≥ 3 A | Ideally 5.1 V |
| 12 | USB cable from USB-A to the printer | Often supplied with the printer; the USB-A plug is cut off, see [4](#4-wire-the-power-supply) |
| 13 | RJ45 panel feed-through | |
| 14 | Enclosure | 3D printed, see [7](#7-enclosure) |
| 15 | Wire, connectors, M2.5 screws, heat-set inserts, magnets | |
| 16 | 100 nF ceramic capacitor, 50 V X7R | Button input filter, see [5.3](#53-button) |

You also need a network cable to the DJ switch.

### Tools

- Soldering iron, solder, side cutter, wire stripper, heat-shrink tubing
- Multimeter (voltage, resistance and continuity) – required, not optional
- 3D printer (or a print service) for the enclosure
- For the software: a Linux computer (x86-64 or ARM) with Docker, git,
  Python 3.11 or newer and a microSD card reader. On an x86-64 computer also
  `qemu-user-static` with binfmt support (Debian/Ubuntu package
  `qemu-user-static`).
- A phone or laptop with Wi-Fi and a browser for the setup

## 3. Prepare and test the parts

Test every part on its own before anything is connected to the Pi. A fault
found here costs minutes; found later, it can cost the Pi.

### 3.1 USB-C panel socket

The Pi is fed directly through header pin 2. That bypasses its input
protection, so the socket must deliver clean 5 V with the right polarity.

1. Measure the resistance from each CC pin (if accessible) to GND: about
   5.1 kΩ. Without these resistors a USB-C power supply switches no voltage
   on.
2. Connect the socket to the USB-C power supply with a USB-C cable and measure between the red
   (VBUS) and black (GND) lead: about 5 V. Mark the leads if their colours are
   unclear.

### 3.2 Real-time clock

The DS3231 keeps the time while the device is unplugged; the device has no
internet on the DJ network.

1. Many cheap DS3231 modules contain a charging circuit (a diode and a
   resistor near the battery holder) meant for rechargeable cells. With a
   normal CR2032 this circuit must go: desolder the diode, or buy a module
   that is sold as non-charging. Check the circuit of your module.
2. Insert the CR2032.
3. The module is tested later through the Pi (`/dev/rtc0`, I2C address 0x68).

### 3.3 Thermal printer

1. Charge the printer and insert a paper roll as shown in its manual.
2. Print the printer's self-test page (usually: hold the feed button while
   switching it on). It shows the firmware and often the supported command
   set; ESC/POS is required.
3. Note how long the printer stays on without use and whether it switches off
   while it is connected to USB power. If your model has an auto-off setting,
   switch it off or set the longest time.
4. Note the printer's **Bluetooth address** (six pairs of characters such as
   `AA:BB:CC:DD:EE:FF`). Most models print it on the self-test page;
   otherwise any phone shows it when it searches for Bluetooth devices. The
   device sends the receipts over Bluetooth
   ([ADR 0019](adr/0019-print-over-bluetooth.md)); the reference printer needs
   no PIN.

### 3.4 Button and LED ring

An illuminated button has two separate parts: the switch contacts and the LED
ring.

1. Find the switch contacts with the multimeter in continuity mode: the pair
   that connects while the button is pressed (often labelled C and NO). The
   NC contact is not used.
2. Find the LED contacts (often marked + and −) and briefly connect them to
   5 V: the ring must light up. A ring rated for 5 V or 6 V with a built-in
   resistor is right. A ring without a built-in resistor needs an additional
   series resistor; a 12 V ring stays very dim.

## 4. Wire the power supply

All grounds are connected to **one common ground**: USB-C socket, Pi, printer
cable and the MOSFET source.

```mermaid
flowchart LR
    PSU[USB-C power supply<br/>5 V ≥ 3 A] -->|USB-C| SOCK[USB-C panel socket]
    SOCK -->|5 V| PI[Raspberry Pi<br/>pin 2 5 V, pin 6 GND]
    SOCK -->|5 V| LEDP[LED ring +]
    SOCK -->|5 V, GND| PRN[Printer USB cable<br/>red +, black −]
```

1. **LED ring plus:** to 5 V of the socket. The minus side of the ring is
   switched by the MOSFET (section 5).
2. **Printer charging cable:** the printer is **not** plugged into the Pi; a
   USB port of the Pi cannot reliably supply its charging current
   ([ADR 0021](adr/0021-charge-the-printer-from-the-power-socket.md)).
   Instead its USB cable gets power directly from the socket:
   1. Cut off the USB-A plug, leaving enough cable to reach from the printer
      to the USB-C socket (about 30 cm). Strip the outer jacket for about
      3 cm.
   2. Inside are four wires: **red = plus (5 V)**, **black = minus (GND)**,
      white and green = data. If the colours differ, find plus and minus with
      the multimeter's continuity test against the cut-off plug: looking into
      the USB-A plug with the contacts on top, plus is the outer contact on
      the left, minus the outer contact on the right.
   3. Solder red to 5 V (VBUS) and black to GND of the socket, in parallel to
      the Pi's supply wires; insulate the joints with heat-shrink tubing.
   4. Shorten white and green and insulate each one separately. They are not
      connected.
3. **Pi supply:** connect the supply wires from the socket to pin 2 (5 V) and
   pin 6 (GND) of the Pi, using wires of at least 0.5 mm² (AWG 20). Do
   **not** insert the microSD card yet and do not power the socket until the
   check in section 6 is done.

Never power the Pi through its own USB-C port while it is wired to the
USB-C panel socket.

## 5. Wire the signals

Pin numbers are the physical numbers of the Pi's 40-pin header. Pin 1 has the
square solder pad and sits at the end of the header next to the microSD slot;
odd numbers are on the inner row, even numbers on the edge of the board. Full
reference: [hardware/wiring.md](../hardware/wiring.md).

| What | Pi pin | GPIO | To |
| --- | ---: | --- | --- |
| Button | 11 | GPIO17 | Button contact; other contact to GND; 100 nF capacitor to GND (section 5.3) |
| LED ring | 12 | GPIO18 | 100 Ω → MOSFET gate |
| RTC data | 3 | GPIO2 (SDA) | DS3231 SDA |
| RTC clock | 5 | GPIO3 (SCL) | DS3231 SCL |
| RTC supply | 1 | 3.3 V | DS3231 VCC |
| Ground | 6, 9, 14 | GND | Common ground |
| Pi supply | 2 | 5 V | USB-C socket VBUS |

### 5.1 Network and heat sink

1. Stick the heat sink onto the Pi's processor (the large metal-covered chip
   in the middle of the board).
2. Connect the RJ45 panel feed-through to the Pi's network socket.

### 5.2 Printer

Nothing to wire: the printer is charged from the USB-C socket (section 4) and
receives the receipts over Bluetooth. Do not plug it into a USB port of the
Pi.

### 5.3 Button

1. One switch contact → Pi pin 11 (GPIO17).
2. The other switch contact → GND (for example pin 9).
3. Solder a 100 nF ceramic capacitor (50 V, X7R) between pin 11 and GND. Keep
   the leads short and solder it close to the Pi end of the button wire.

No resistor is needed: the software switches on the Pi's internal pull-up.
The capacitor keeps the input quiet, because the weak pull-up picks up
interference on an unshielded wire. The software also filters the input, but
the capacitor is the actual fix.

### 5.4 LED ring with MOSFET

A GPIO pin cannot drive the LED ring directly. The MOSFET switches the ring's
minus side; the Pi controls the MOSFET and dims the ring with PWM.

```text
5 V ────────────── LED ring +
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

The microSD card stays out of the Pi for this check. Unplug the power supply
and go through this list with the multimeter:

- [ ] No continuity between 5 V (pin 2) and GND.
- [ ] 5 V from the socket on pin 2, GND on pin 6 – not swapped.
- [ ] RTC on 3.3 V (pin 1), not on 5 V.
- [ ] The USB-C power port of the Pi is free.
- [ ] Printer cable: red on 5 V, black on GND of the socket – not swapped;
      white and green insulated; no continuity between red and black.
- [ ] The printer's cable is not plugged into a USB port of the Pi.

Then plug in the power supply (the Pi still **without** microSD card, the
printer not connected) and measure about 5 V between pin 2 and pin 6. Without a
card the Pi does not boot; this step only checks the voltage. Unplug again. Only
then insert the flashed card ([9](#9-flash-the-microsd-card)).

## 7. Enclosure

The enclosure is 3D printed in PETG without supports: base, magnetic lid and
an optional clamp bracket for a DJ booth wall. STL and STEP files, print
settings, the screws, inserts and magnets you need, and the dimensions that are
still estimates are in [hardware/enclosure/](../hardware/enclosure/README.md).

**Not verified on a reference build:** the enclosure is designed around the
official drawing of the Raspberry Pi 4, but has not been printed or built.
Check the positions of the Pi's sockets against the STEP model before printing
the whole base.

1. Print base and lid (and the bracket if you need it).
2. Press the heat-set inserts in with the soldering iron: four M2.5 in the
   columns of the electronics compartment, four M3 in the floor.
3. Glue the magnets into base and lid. Mark the polarity pairwise first, so
   that each pair attracts.
4. Mount button, USB-C socket and RJ45 feed-through, then the Pi on the
   columns (USB and Ethernet ports to the right), RTC and MOSFET breakout with
   double-sided tape in their frames.
5. Lead the printer's charging cable from the USB-C socket forward through
   the channel on the right of the printer. It is not plugged into the Pi; the
   Pi's USB ports stay free.
6. Lay the printer into its compartment, plug in its USB cable and fix the
   spare cable length with cable ties.

## 8. Build the image

**Shortcut:** every [release](https://github.com/FilHouston/track-id-printer/releases)
has a ready image `track-id-printer-<version>.img.xz` with the application
already installed. Download it, check it against the `.sha256` file, unpack it
(`unxz`) and continue with [9](#9-flash-the-microsd-card). The released image
contains the project's release key, so it accepts the signed update bundles of
the project's later releases (see [12](#12-updates-and-backups)). Build the
image yourself (8.1–8.5) if you want to change it; add your own key (8.2) if
you want to install bundles that you sign yourself.

The process is described in detail in [image/README.md](../image/README.md).
The image is built automatically for every release. Test builds
of this code have run on a device; what is still to be checked with the 0.1.11
image is listed in
[image/README.md](../image/README.md#to-be-tested).

The result is a Raspberry Pi OS Lite (Bookworm, 64-bit) with a read-only root
file system, without SSH and without login. The application lives on its own
data partition.

### 8.1 Get the source code

```sh
git clone https://github.com/FilHouston/track-id-printer.git
cd track-id-printer
```

### 8.2 Optional: create an update key

Every image contains the project's release key. Without a key of your own, the
device accepts the signed update bundles of the project, but none built from
your own, modified code. With your own key you can also install bundles that you
sign yourself from the web interface
([ADR 0015](adr/0015-update-bundles.md)).

```sh
mkdir -p ~/tip-keys/public
openssl genpkey -algorithm ed25519 -out ~/tip-keys/tip-1.key
openssl pkey -in ~/tip-keys/tip-1.key -pubout -out ~/tip-keys/public/tip-1.pem
```

- The file name of the public key without `.pem` (here `tip-1`) is the key id
  that you give when building a bundle.
- Keep the private key (`tip-1.key`) offline and make a backup. If it is lost,
  existing devices only accept bundles signed with a new key after reflashing.

### 8.3 Build the operating system image

```sh
TIP_UPDATE_KEYS=~/tip-keys/public image/build.sh
```

Leave out `TIP_UPDATE_KEYS=…` if you skipped 8.2 (the project's release key is
included either way). The script clones pi-gen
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
3. Enter the printer's Bluetooth address from [3.3](#33-thermal-printer):
   re-insert the card into the computer, open the small FAT partition
   (`bootfs`) and edit `track-id-printer.txt`. Remove the `#` in front of the
   address line and enter the address:

   ```text
   printer_bluetooth_address=AA:BB:CC:DD:EE:FF
   ```

   Without this step the device cannot print the access data in
   [10.2](#102-get-the-access-data). The device takes the address over at its
   first start; after that the Printer page of the web interface is
   authoritative.
4. Insert the card into the Pi.

## 10. First start and setup

### 10.1 Power on

1. Optionally connect the network socket to a switch.
2. Plug in the USB-C power supply. The first boot can take a minute or two.
3. The device finds no known Wi-Fi network and therefore opens its own access
   point for 15 minutes (default, adjustable). The LED ring flashes briefly every two seconds while
   the access point is open.

### 10.2 Get the access data

The access point password is generated at the first start. For security, it is
only printed on demand:

1. Hold the button for **5 seconds**.
2. The printer prints a receipt "Setup access" with network name
   (`track-id-printer-…`), password, address (`http://10.42.0.1`) and a QR
   code for joining the network.

This receipt is also the first test of printer, button and wiring. If nothing
comes out, see [troubleshooting](#13-troubleshooting).

### 10.3 First-time setup in the browser

1. Connect your phone or laptop to the Wi-Fi network from the receipt: scan
   the QR code with the phone camera, or enter network name and password.
2. Open `http://10.42.0.1`. Most phones and laptops notice that the access
   point has no internet and offer "Sign in to network" by themselves;
   tapping it opens the same page. If it does not appear, open the address
   manually.
3. The page "First-time setup" asks for:
   - **Admin password** (10 to 128 characters). It protects the web
     interface. There is no way to recover it: if it is lost, only
     reflashing the card helps, and that deletes all settings.
   - **Wi-Fi country** (two letters, e.g. DE, GB, US). It selects the legal
     channels and transmit power.
   - **Time zone**, chosen from a list (e.g. Europe/Berlin).
4. "Save and continue" stores the settings, logs you in and opens the
   settings overview.
5. If the page opened in the small "Sign in to network" window, it now tells
   you to close that window and open `http://10.42.0.1` in your normal
   browser. Do that for anything that needs a file picker, such as uploading a
   logo or a font: the small window cannot open one. Once you are logged in,
   the device treats your phone as online, so the network no longer counts as
   captive. It remembers this until the next restart, also after you log out.

### 10.4 Recommended settings

| Page | What to do |
| --- | --- |
| Printer | Paper width 58 mm. Press **Test print**; if the print is too faint or too dark, set heating time and heating dots (both together, or leave both empty), save, test again. |
| Receipt | Design the receipt: logo (PNG or JPEG), header and footer, track fields, optional QR code. The live preview shows the result before saving. Then **Test print**. |
| Network | Add your home Wi-Fi as a known network, so you can configure the device later without the access point. Change the access point password if you like. |
| System | Set the clock from the browser if the device has no internet access; after that the RTC keeps the time. Export the settings as a backup. |

All settings are described in [docs/settings.md](settings.md).

## 11. Use at the DJ booth

### Connect

1. Plug the network cable into a free port of the DJ network switch, or into a
   LAN port of a link-capable mixer that has a built-in hub.
2. Plug in the power supply. The device takes a DHCP address where a DHCP
   server answers; otherwise, after about 15 seconds, it uses a fixed link-local
   address (169.254.x.x, derived from the board's serial number), like the
   players. Nothing has to be configured on the DJ side.
   Verified with a CDJ-900NXS on a link without a DHCP server: the DHCP
   attempt fails after 15 seconds and the fixed address takes over.
   Also verified: on a network with a DHCP server the lease is taken, even if
   the cable is plugged in only after boot.

Tracks must be played from a USB stick or SD card that was exported with
rekordbox. Tracks from a laptop (Link Export), CDs and unanalysed files are
not supported.

### Operate

| Indication / gesture | Meaning |
| --- | --- |
| LED ring breathes | A press would print now. |
| LED ring dark | Nothing is printable (no player, no track playing, or the device is not sure), or the lock after a print is running (cooldown, rate limit). A press prints nothing. |
| Short flash every 2 s | The setup access point is open. |
| Short press | Prints the current track (with two audible tracks: both, the tempo master marked). |
| Double press | Prints the last played tracks, if "Tracklist receipt" is on. |
| Hold 5 s | Opens the access point for 15 minutes (default, adjustable) and prints the access data once the access point is up. |

After a receipt was sent to the printer, the button is blocked for the cooldown
(10 s by default), and at most 4 receipts per minute are printed (adjustable).
A receipt that could not be sent because the printer was not reachable uses up
neither: only a short guard of a few seconds against a double press applies, so
you can press again as soon as the printer is back. If the connection breaks in
the middle of a receipt, the device does not print it again by itself and counts
it as printed, because part of it may be on paper.

Which track counts as "currently playing" is explained in the
[selection rule](architecture.md#track-selection). The status page in the web
interface shows on site what a press would print and why.

### What the device never does

It never takes a player slot, never sends beats, never becomes tempo master,
never writes to players or media and never serves anything on the DJ network.
Details: [README – Safety design](../README.md#safety-design).

## 12. Updates and backups

- **Settings backup:** System page → export. The file contains everything
  except passwords. It can be imported on another device to clone a setup.
- **Software update:** the device has no internet access and never updates
  itself. Download `track-id-printer-<version>.tipbundle` from the
  [release](https://github.com/FilHouston/track-id-printer/releases) first.
  - *Update through the System page:* upload the bundle on the System page.
    The update is refused while a Pro DJ Link device was seen on the DJ
    network within the last 60 seconds. After the upload the device restarts
    and tests the new version; if it does not come up healthy, it returns to
    the previous one automatically
    ([ADR 0015](adr/0015-update-bundles.md)).
  - *Upload before the first-time setup:* the setup page offers the same
    upload, so a new device can be brought to the latest version first.
  - *Your own bundles:* with a self-built image and your own key (8.2), build a
    bundle (`track-id-printer-bundle build`, then `sign` with your private
    key).
  - The bundle also carries the device's own system files; the device installs
    them at every start from the running version, so returning to the previous
    version restores its files as well
    ([ADR 0022](adr/0022-system-files-in-update-bundles.md)).
- **Operating system:** is updated by flashing a new image. Export the
  settings first and import them afterwards.

## 13. Troubleshooting

| Problem | Likely cause and fix |
| --- | --- |
| Pi does not start, green LED stays off | No 5 V at pin 2: CC resistors missing in the USB-C socket, leads swapped, or power supply off. |
| Pi restarts while printing or charging | Voltage drop: wires too thin, power supply below 3 A, or the printer plugged into the Pi's USB port instead of the socket. |
| Printer does not charge | Red and black of the printer cable not on 5 V / GND of the socket, or swapped; printer switched off (some models only charge when on). |
| Long press prints nothing | Printer switched off or battery empty, wrong Bluetooth address, no paper. The status page shows whether the printer was reachable at the last check. |
| LED never breathes, status page says "printer not reachable" | Printer switched off, battery empty or wrong Bluetooth address on the Printer page. |
| Print too faint | Increase heating time on the Printer page (heating time and heating dots are set together or not at all); charge the printer. |
| Printer drops out while the setup access point has been open for a long time | See [known limitation](#known-limitations): wait until the access point closes, or use Wi-Fi client mode. |
| LED ring never lights | MOSFET pins swapped, gate resistor missing, ring plus not on 5 V, 12 V ring at 5 V. |
| LED ring always on | MOSFET drain and source swapped, or the MOSFET is defective. |
| Button does nothing | Contact on NC instead of NO, or not connected to pin 11 / GND. |
| Status page says "Clock not set", or wrong date and time on receipts | The RTC lost power or is not found: coin cell flat, missing or loose in its holder, charging circuit not removed (cell drained), SDA/SCL swapped. Fix the cause, then set the clock on the System page. If the warning returns after a reboot, the clock stopped again. |
| Access point not visible | The window (15 minutes by default) has expired: hold the button for 5 seconds. |
| Any problem you cannot place | On the Status or System page, use "Download log" and keep the file; it holds the messages of the device software, network, clock and boot checks since the last start (for the previous start, the tail saved when the device last shut down or rebooted; after a power cut there is none, and a file from an earlier shutdown is marked with its save time). It is the first thing to attach to an issue. To get the log of the current start as the "previous start", use "Restart device" on the System page: it reboots the whole device. |
| Web interface unreachable through the network cable | Intended: the web interface is only offered on Wi-Fi. |
| LED never breathes during a set | Status page: are the players listed? Were the tracks exported with rekordbox? Is the device connected to the same switch as the players? |

### Known limitations

- **Occasional Bluetooth drop-outs:** the device sometimes loses the printer
  and finds it again by itself, usually within a minute. Once, shortly after a
  long press opened the setup access point, it took about 10 minutes. Short
  drop-outs also occurred with Wi-Fi switched off, so the access point is not
  the only cause; the exact cause is not known. A receipt that failed is not
  repeated: wait until the status page shows the printer as reachable, then
  press again. Keep the printer close to the device.

If none of this helps, open an
[issue](https://github.com/FilHouston/track-id-printer/issues/new/choose) with
the content of the status page and a description of your setup (player models,
mixer, switch). Do not post track titles from your library.
