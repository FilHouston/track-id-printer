# Architecture

This document describes how the Track ID Printer works and why. Individual
decisions and their alternatives are recorded as
[architecture decision records](adr/) (ADRs).

## Goal

A guest or DJ presses a button next to the DJ booth and gets a paper receipt
with the track that is playing right now. The device is a single box with one
network cable to the DJ switch and one power supply. It must be buildable by
others from off-the-shelf parts.

## Invariants

These rules have priority over every feature. A change that weakens one of
them is a bug, regardless of what it enables.

1. **Never disturb a running DJ set.** Every other invariant follows from this.
2. **No player number.** The device never uses a device number from the player
   range and never performs the device-number claim procedure for a player
   slot. If it announces itself at all, it uses a fixed number above every
   possible player number ([ADR 0005](adr/0005-passive-network-participation.md)).
3. **No beats, no tempo master, no sync.** The device never sends beat packets,
   never sends player or mixer status packets, never requests or accepts the
   tempo master role and never sends sync or fader-start commands.
4. **Never write to players or media.** Media are accessed read-only over NFS
   (`MNT`, `LOOKUP`, `GETATTR`, `READ`, `UMNT` only). The device never mounts
   media through the kernel.
5. **Be a quiet client.** Media reads are rate limited, serialised, and paused
   while any player is loading a track, because a second NFS client on a
   player's medium can slow down track loading on older players.
6. **No DHCP server, no router.** The device is a DHCP client with a fallback
   to a link-local address in 169.254.0.0/16, the same behaviour as the players.
   It never hands out addresses, never routes and never bridges Wi-Fi and
   Ethernet.
7. **Print nothing rather than something wrong.** If the device cannot tell
   with certainty what is playing, it prints nothing and the LED ring does not
   breathe.

Invariants 2–6 are enforced in code by having a single, small module that is
allowed to send anything on the DJ network; it has its own tests that assert
the exact set of packets it can emit.

## Context

```mermaid
flowchart LR
    subgraph DJ network
        P1[Player 1] --- SW((Switch))
        P2[Player 2] --- SW
        MX[Link-capable mixer<br/>optional] --- SW
    end
    SW ---|Ethernet| TIP[Track ID Printer]
    BTN[Button with LED ring] --> TIP
    TIP --> PRN[58 mm thermal printer]
    PHONE[Phone or laptop] -.->|setup Wi-Fi, only in setup mode| TIP
```

## Runtime components

The Python package `track_id_printer` is split along these responsibilities:

| Package | Responsibility | Talks to |
| --- | --- | --- |
| `prodj` | Receive and parse Pro DJ Link packets; maintain per-deck state; the only module allowed to send on the DJ network | UDP sockets |
| `library` | Fetch `export.pdb` over NFS (read-only, rate limited), parse it, cache it in RAM, resolve rekordbox IDs to title/artist | NFS on the players |
| `sources` | Combine a transport (`prodj`) and a metadata lookup (`library`) into a stream of enriched deck snapshots; the seam for a second data path | `prodj`, `library` |
| `selection` | Pure function: deck snapshots → tracks to print (or nothing) | — |
| `ticket` | Pure function: tracks + time + settings → 1-bit raster image | — |
| `printer` | Send the raster to the printer (ESC/POS over UART) or write it to PNG (simulation) | serial port, file system |
| `hardware` | Button, LED ring (PWM), real-time clock; fake implementations for tests | GPIO, I2C |
| `setup_ui` | Small web interface in setup mode | HTTP over the setup Wi-Fi |

```mermaid
flowchart LR
    NET[UDP packets] --> PRODJ[prodj<br/>deck state]
    NFS[NFS on players] --> LIB[library<br/>export.pdb lookup]
    PRODJ --> SRC[sources<br/>enriched snapshots]
    LIB --> SRC
    SRC --> SEL[selection]
    BTN[button press] --> APP[app loop]
    SEL --> APP
    APP --> TKT[ticket<br/>raster image]
    TKT --> PRN[printer<br/>ESC/POS or PNG]
    SEL --> LED[LED ring<br/>breathe if printable]
```

The service is a single process with one `asyncio` event loop. Parsing,
selection and layout are pure functions without I/O, so they can be tested in
isolation. Blocking I/O (serial port, GPIO) runs in worker threads behind small
interfaces with fake implementations.

## Data path

The first and currently only data path reads Pro DJ Link status packets and
rekordbox export databases ([ADR 0006](adr/0006-data-path-status-packets-and-export-pdb.md)).

### 1. Deck state from status packets

Players announce themselves with keep-alive packets on UDP port 50000 and send
status packets on UDP port 50002 several times per second. A status packet
contains, among other things:

- the player's device number,
- where the loaded track comes from (source player and slot: USB or SD),
- the track type (rekordbox-analysed or not) and the rekordbox track ID,
- the play state (playing, paused, cueing, loading, …),
- flags for tempo master and on air.

Mixers that take part in Pro DJ Link announce themselves as well. Their
presence tells us whether the on-air flags in player status packets are
meaningful.

`prodj` keeps the latest state per device and marks a deck as stale if no
status packet arrived for 2 seconds. A mixer counts as present while its
packets arrive (10-second timeout).

Whether a purely listening device receives status packets from all player
generations, or must announce itself first, is verified in milestones M3 and
M6. If announcing is needed, it is done under invariant 2.

### 2. Metadata from export.pdb

Status packets contain only IDs. Title and artist come from the rekordbox
database `PIONEER/rekordbox/export.pdb` on the medium the track was loaded
from — which may be in a different player than the one playing it.

- The players export their media over NFS version 2 (ONC RPC over UDP). The
  device uses its own small user-space client with read-only procedures only.
- The database is read in pages with a strict rate limit and paused while any
  player reports that it is loading a track. Reads start as soon as a new medium
  appears, so that metadata are usually ready before the first button press.
- The parsed tables needed for printing (tracks, artists, and optionally
  albums) are kept in RAM, keyed by a fingerprint of the medium (size,
  modification time and a hash of the first page, excluding fields the player
  updates on every load). Nothing is written to the device's own storage.
- If the database cannot be read (no rekordbox export, CD, unanalysed file, link
  export from a laptop), the deck has no metadata and is not printable.

The dbserver protocol (TCP) that newer players offer is deliberately not used
in the first version: older players do not answer it, and querying it may
require a player number on some firmware versions, which would violate
invariant 2.

### 3. Second data path later

`sources` defines a `TrackSource` interface that yields deck snapshots with
resolved metadata. The Pro DJ Link + `export.pdb` combination is one
implementation. A different implementation (for example the dbserver protocol
on players that support it from a non-player device number, or a completely
different ecosystem) can be added without touching `selection`, `ticket` or
`printer`.

## Track selection

`selection` decides what "currently playing" means
([ADR 0013](adr/0013-track-selection-audible-and-mid-track.md)). Input is the
set of fresh deck snapshots; output is an ordered list of at most two tracks,
possibly empty.

1. **Strict pass.** A deck qualifies if it is playing, its title, artist and
   duration are known, it is audible and it is mid-track:
   - *Audible:* if a link-capable mixer is present, the deck must be on air;
     without a mixer the on-air flag is ignored.
   - *Mid-track:* the played position lies between 10 % and 90 % of the track
     duration (configurable). A track that just started or is about to end is
     not what someone presses the button for.
   Qualifying decks are ordered tempo master first, then on air, then by device
   number; the same track on two decks appears once.
2. **Fallback.** If nothing qualifies: the playing tempo master, otherwise a
   playing on-air deck, otherwise any playing deck — only decks whose title and
   artist are known.
3. **Nothing.** Otherwise nothing is printed and the LED ring stays off.

The LED ring breathes exactly when the selection is non-empty, so the light
always tells the truth about what a press would do. After a print the button
rests for 10 seconds.

Why not simply "the master"? A track that has been mixed out often keeps
playing until its end and keeps the tempo-master flag; it would be exactly the
track the guest is not hearing.

## Receipt

The receipt is rendered completely as a 1-bit image of the printer width
(384 dots for 58 mm paper) and sent as a raster image. This avoids printer
code pages, so titles in any script print correctly as long as the bundled
font covers them.

Content, top to bottom: optional logo, optional header text, one block per
selected track (title, artist; the tempo master is marked when there are
several), date and time, optional QR code, optional
footer text. Logo, texts and QR target are set in the setup interface.

## Hardware

Details: [hardware/](../hardware/).

- Raspberry Pi Zero 2 W with an Ethernet/USB hub HAT, Raspberry Pi OS Lite
  64-bit ([ADR 0004](adr/0004-platform-raspberry-pi-zero-2-w.md)).
- 58 mm panel-mount thermal printer with a TTL serial interface (ESC/POS) on
  the Pi's UART.
- Push button on a GPIO input; its LED ring is driven from the 9 V rail through
  a transistor and dimmed with PWM ("breathing").
- DS3231 real-time clock on I2C.
- Power: USB-C PD trigger negotiates 9 V for the printer; a step-down
  converter supplies 5 V to the Pi.

## Operation and robustness

- **Read-only root file system.** The root file system runs with an overlay so
  that pulling the plug at any time cannot corrupt it
  ([ADR 0008](adr/0008-read-only-root-and-rtc.md)). Settings live on a small
  separate partition that is only written in setup mode, with atomic replace
  and `fsync`.
- **Time.** The DS3231 provides the time at boot. There is usually no internet
  on a DJ network; the setup interface can set the clock from the phone's time.
- **Network.** DHCP client with link-local fallback; no other network services
  on the Ethernet interface.
- **Updates.** An update bundle is applied from a USB stick or uploaded in the
  setup interface. The format and integrity checks are defined in milestone M5.

## Setup mode

([ADR 0009](adr/0009-setup-via-temporary-access-point.md))

- Setup mode is entered by holding the button during power-up. The device
  then opens a Wi-Fi access point with a random password, prints the network
  name, password and address on a receipt, and serves the setup interface.
- The interface allows: logo upload, header and footer text, QR target, setting
  the clock, test print, software update.
- Setup mode ends after saving, on a button press, or after an inactivity
  timeout. In normal operation Wi-Fi is switched off.
- The access point never bridges or routes to the DJ network.

## Testability

The project must be developable without DJ equipment and without a Raspberry
Pi ([ADR 0010](adr/0010-hardware-free-testability.md)).

- **Packets:** parsers are tested with synthetic packets built in code and
  with small packet captures that contain only Pro DJ Link traffic.
- **export.pdb:** a fixture builder in `tests/` writes synthetic databases with
  invented tracks. No real exports are ever committed.
- **NFS:** the NFS client is tested against an in-process fake server that
  serves the synthetic database, including the error cases seen on real
  players (stale handles, timeouts).
- **Simulation mode:** the service runs on a normal computer, replays a
  capture or a scripted scenario, takes button presses from the keyboard and
  writes receipts as PNG files.
- **Hardware:** button, LED ring, RTC and printer have fake implementations.

## Security

- The device only parses input from the DJ network and from the setup
  interface. All parsers treat input as untrusted and bound every length and
  offset.
- The setup interface is reachable only over the setup access point, only in
  setup mode, protected by the per-session password.
- See [SECURITY.md](../SECURITY.md) for reporting vulnerabilities.

## Open questions

Tracked as issues on the corresponding milestones ([roadmap](roadmap.md)):

- Do all player generations send status packets to a device that does not
  announce itself? (M3, M6)
- Which mixers provide usable on-air information? (M3, M6)
- Behaviour with several media containing the same rekordbox IDs, and with
  link loads between players. (M3)
- Update bundle format and integrity protection. (M5)
