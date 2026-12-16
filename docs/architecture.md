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
2. **No player slot.** The device never uses a device number from the player
   range and never claims a player slot
   ([ADR 0020](adr/0020-announce-with-a-virtual-device-number.md)). It takes part in the network only with
   a virtual device number from 7 to 15, above every player number and below
   the numbers of rekordbox computers and mixers: it watches the network first,
   takes a free number, and goes silent at once if another device uses the
   same number.
3. **No beats, no tempo master, no sync.** The device never sends beat packets,
   never sends player or mixer status packets, never requests or accepts the
   tempo master role and never sends sync or fader-start commands. On the Pro
   DJ Link ports it sends nothing but the claim of its device number and its
   keep-alive (one every 1.5 seconds), as broadcasts to UDP port 50000, and
   nothing at all to ports 50001 and 50002.
4. **Never write to players or media.** Media are accessed read-only over NFS
   (`MNT`, `LOOKUP`, `GETATTR`, `READ`, `UMNT` only). The device never mounts
   media through the kernel.
5. **Be a quiet client.** Media reads are rate limited, serialised, and paused
   while any player is loading a track, because a second NFS client on a
   player's medium can slow down track loading on older players.
6. **No DHCP server, no router.** On Ethernet the device has a fixed link-local
   address in 169.254.0.0/16 derived from the board's serial number, as the
   players have one, or a DHCP address where a DHCP server answers (tried
   first, 15 seconds). It never hands out addresses there, never serves the web
   interface there, and never routes or bridges between Wi-Fi and Ethernet.
7. **Print nothing rather than something wrong.** If the device cannot tell
   with certainty what is playing, it prints nothing and the LED ring does not
   breathe.

Invariants 2–6 are enforced in code: the sockets that receive on the Pro DJ
Link ports belong to a receive-only listener that exposes no way to send. The
only code that sends there is the announcer (`prodj/announcer.py`): its packet
builders refuse every number outside 7–15, it sends only to the broadcast
address on port 50000, and never two datagrams within 250 milliseconds. The NFS
client implements only read procedures. Tests enumerate every packet the
announcer can emit, and a test runs the whole service and asserts that nothing
is sent to UDP ports 50001 and 50002 and that everything sent to port 50000 is a
claim or keep-alive broadcast for a number from 7 to 15.

On the device a second, independent layer sits in the kernel: the nftables
`output` chain generated from `network/firewall.py` lets through on the Ethernet
interface only broadcasts to 255.255.255.255, UDP port 50000, with exactly the
lengths of the claim and keep-alive packets. It then drops every other packet
that leaves the Ethernet interface to UDP destination ports 50000–50002 (Pro DJ
Link, invariants 2 and 3), 123 (NTP: the time comes from the RTC or from a known
Wi-Fi network, so `systemd-timesyncd` cannot use Ethernet) and 5353 (mDNS,
which Avahi is restricted from anyway), and every packet with UDP source port 67
(a DHCP server, invariant 6). The DHCP client, NFS and the portmapper are not
affected, and neither is the DHCP server of the access point, which sits on
Wi-Fi. A bug in the application, a library or a system service therefore cannot
send beats, status or anything unicast to the Pro DJ Link ports, or break the
other rules on the wire, even though the code never tries.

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
    PHONE[Phone or laptop] -.->|Wi-Fi: known network or<br/>time-limited access point| TIP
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
| `printer` | Send the raster to the printer (ESC/POS over Bluetooth RFCOMM, or a serial port as alternative), probe its reachability, or write it to PNG (simulation) | Bluetooth socket, serial port, file system |
| `hardware` | Button, LED ring (PWM), real-time clock; fake implementations for tests | GPIO, I2C |
| `setup_ui` | Web interface for settings, preview, test print and status | HTTP over Wi-Fi only |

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
isolation. Blocking I/O (Bluetooth, serial port, GPIO) runs in worker threads behind small
interfaces with fake implementations.

## Service

`track-id-printer run` starts `DeviceService` (`service.py`). It loads the
settings, initialises the hardware, starts the listener and then reports
healthy once through an injectable `report_healthy()` callback (a no-op by
default; the update mechanism of [ADR 0015](adr/0015-update-bundles.md)
supplies the real one). After that it ticks at 20 Hz until SIGTERM or SIGINT,
then closes the sockets, the fetcher and the GPIO pins and resumes the media
pacer.

| Thread | Does | Never does |
| --- | --- | --- |
| asyncio loop (main) | Tick: button gestures, `controller.observe`, track selection, LED pattern, Wi-Fi state machine, rate limit; rendering of receipts | Block on the network, the serial port or `nmcli` |
| `prodj-listener` | Receive UDP on ports 50000 and 50002, parse, hand packets to the source | Send (the sockets are wrapped and have no send method) |
| `prodj-announcer` | Claim a virtual device number and send one keep-alive every 1.5 seconds, as broadcasts through Ethernet to port 50000 | Send anything else, or send to ports 50001 and 50002 |
| `export-pdb` | Read `export.pdb` over NFS, one medium at a time, paced; paused while a deck is loading | Run more than one read at once |
| `printer` | Send receipts over Bluetooth (or the serial port) or to a PNG file, one job at a time; probe the printer's reachability between jobs | Decide what to print |
| `wifi` | Run `nmcli` actions, the profile sync and the link check, one at a time; the results are queued as events for the loop | Change the state machine directly |
| `system` | Apply the host name through the privileged action | Anything else |
| `web` (waitress, with a pool of request threads) | Serve the web interface on the Wi-Fi address; its request threads call the hooks | Touch the controller, the LED or the printer directly: settings changes are queued for the loop |
| `web-control` | Start, stop and rebind the web server when the wanted address changes | Run on the loop's behalf |
| GPIO callbacks | Turn button edges into gesture input | Anything else |

The controller is only used from the loop. It gets a printer that queues the
image and returns at once, so a slow print never delays the tick; while a
receipt is still printing, further presses are ignored and the LED ring does
not breathe. The loop starts the cooldown and counts the receipt against the
rate limit when the print worker reports the outcome, not at the press:

- **Transferred:** the regular cooldown (0–120 s, default 10 s) and one receipt
  against the rate limit.
- **Connection broke while sending:** treated like transferred, because part of
  the receipt may be on paper; the printer back end never repeats it.
- **Never reached the printer:** no quota and only a short guard (2.5 s)
  against a double press.

The LED follows the rule "breathe exactly when a press would print": a
printable selection, a printer that counts as reachable (a hint only: a press
prints anyway), no cooldown, no print running and the rate limit not reached;
an open access point shows the blink instead.

Gestures: a single press prints the track receipt; a double press prints the
tracklist (only if enabled, otherwise the recogniser does not wait for a second
press); a long press requests the access point and prints the credentials
receipt once the access point is confirmed up, with the name and password it
was started with. The rate limit (receipts per minute, from the settings) applies to
track and tracklist receipts.

Wi-Fi: the state machine of [ADR 0014](adr/0014-wifi-client-and-timed-access-point.md)
runs on the loop; its actions are executed by a `WifiManager` (`nmcli` on the
device, a fake with `--fake-hardware`) and the results are fed back as events.
A connected client link is polled every 5 seconds. Until a regulatory country is
set, the world domain `00` is used. A new country is applied through the
privileged action `regdom-XX`, which waits until the kernel has put the domain
into effect before the access point is started.

Time: the system time is loaded from the RTC at start (best effort, failures are
logged). `set_clock()` sets the system clock and writes it to the RTC, both through the
privileged actions `clock-<seconds>` and `rtc-store` (the service's sandbox
forbids setting the clock itself). All timing in the service uses the monotonic clock, so setting the clock
cannot disturb cooldowns, staleness or history.

### Web interface hosting

The service hosts the web interface itself (`--no-web` turns it off). A `WebHost`
follows the Wi-Fi state: while connected to a known network the web server is
bound to the address that network gave the Wi-Fi interface, while the access
point is open to `10.42.0.1`, otherwise it is stopped; a changed address (a
DHCP renewal, a new connection) rebinds it, and a failed bind is retried every
two seconds. Port 80 on the device, 8080 with `--fake-hardware` (where the fake
Wi-Fi manager reports `127.0.0.1`), `--web-port` overrides it. The address
passes `check_bind_host`, which refuses wildcard and link-local addresses, so
the web interface can never be served on Ethernet; the firewall does not open
its port there either. The blocking work (stopping a server, binding) happens on
the `web-control` thread, never on the loop.

Captive portal: the access point's DNS answers every name with the device
address, and the web interface redirects probe requests and foreign host names
to itself, so phones and laptops offer "Sign in to network". Once a client has
logged in or finished the first-time setup, its probes are answered like a
network with internet access (kept in memory until the service restarts), so
the web interface also works in the normal browser, with file pickers.

Log download: login users can download the log of the current start, or of the
previous start, as a text file from the Status and System pages. The previous
start comes from the tail of the journal that `tip-log-save.service` writes to
the data partition at a clean shutdown or reboot
([image/README.md](../image/README.md)); nothing is written during normal
operation.

`DeviceHooks` (`device_hooks.py`) implements the `SetupHooks` protocol of the web
interface on top of the service: `status()` (`status.to_dict` of the status: decks
with the reason of the selection rule, players and mixer from their keep-alive
packets, media read state, printer and the last ten prints, Wi-Fi and where the
web interface is served, version, device uptime from `/proc/uptime`, or the service uptime where that is unreadable), `test_print()` (a sample receipt
with the active profile, through the print worker), `note_activity()` (keeps the
access point open), `set_clock()`, `settings_changed()`, `restart()` and
`factory_reset()`; all are safe to call from another thread. `restart()` reboots
the whole device: it schedules the privileged `reboot` action (the same path the
update uses) a couple of seconds after the call, so that the web response goes
out, and a reboot is what saves the log of the previous start. `factory_reset()`
ends the main loop a second after the call and the process exits with code 75,
on which systemd restarts the service (`RestartForceExitStatus=75`); it deletes the settings file and
all assets inside one writable window of the data partition and then restarts;
the service starts as new and generates the first-start values again.

### Settings reload

The web interface saves through the settings store and then calls
`settings_changed()`. The new settings are queued and applied by the main loop
at its next tick, so the parts that only the loop touches are never changed
under its feet, and no restart is needed for any of these: the behaviour
(cooldown, rate limit, mid-track window, maximum tracks), the receipt layout and
event name, the tracklist (also in the gesture recogniser), the LED brightness
and speed, the printer options (the next job uses them; one that is printing
finishes with the old ones), the time zone, the Wi-Fi configuration (known
networks, country, and access point name, password and window for the next time
it opens) and the host name. An open access point and a connection in progress
are not interrupted. An application error while applying is logged and the
service keeps running; a restart applies the saved settings.

### Writing and privileges on the device

On the device the unit passes `--remount-data`: the settings store remounts
`/data` read-write through `tip-action@data-rw.service` before it writes and
read-only through `data-ro` afterwards (nested writers share one window). A
software update from the web interface, the host name and the reboot after an
update use the same mechanism of `tip-action@.service` and polkit
(`privileged.py`; [image/README.md](../image/README.md)). At every start and when
the known networks change, the service creates NetworkManager profiles
`tip-wifi-<SSID>` for them (autoconnect off, Wi-Fi interface only) and deletes
stale ones with that prefix; other profiles, in particular the Ethernet one, are
never touched.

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

Players (at least the CDJ-900NXS) send status packets only to devices that
have announced themselves; a device that only listens sees their keep-alives
but no deck state. The device therefore takes part with a virtual device number
under invariant 2 (`prodj/announcer.py`): once its Ethernet address is in the
network of the devices it hears, it watches for 5 seconds, sends the claim for
a free number from 7 to 15 (twelve packets, 300 milliseconds apart) and then
one keep-alive every 1.5 seconds. Its own keep-alives, which come back to the
listener, are recognised by the MAC address and ignored.

### 2. Metadata from export.pdb

Status packets contain only IDs. Title and artist come from the rekordbox
database `PIONEER/rekordbox/export.pdb` on the medium the track was loaded
from — which may be in a different player than the one playing it.

- The players export their media over NFS version 2 (ONC RPC over UDP). The
  device uses its own small user-space client with read-only procedures only.
- The database is read in pages with a strict rate limit and paused while any
  player reports that it is loading a track. Reads start as soon as a deck loads a track from a
  medium that has not been read yet (not when a stick is inserted),
  so that metadata are usually ready before the first button press. An
  interrupted read continues at the byte offset reached if size and
  modification time of the file are unchanged and the medium has not changed
  in between (see below).
- The pause applies to every datagram sent to a player, not only to `READ`:
  the loading state reaches the reader before a new read is queued, the pacer
  checks the pause again after each rate-limit wait, and every RPC retry and
  portmapper lookup goes through the pacer as well. Only `UMNT` is exempt,
  because it must follow a mount; while the pause lasts it is not sent at all.
- The parsed tables needed for printing (tracks and the artist, album, label,
  genre and key names they refer to; the year is a field of the track row)
  are kept in RAM per *version* of a medium: the medium in a slot of a
  player (source player and slot) while that player keeps announcing itself
  from the same IP and MAC address. A version ends, together with its tables,
  a running read and any result still on its way, when the player announces
  another address, when its own status packets report the slot empty after
  they had reported a mounted medium (USB byte 0x6F, SD byte 0x73: 0 mounted,
  4 empty), or when no valid keep-alive arrived for 10 seconds. A deck without
  a track is not a medium change. No request goes to a player without a
  recent valid keep-alive; the wait after failed reads belongs to the slot and
  survives the end of a version. A fingerprint of the file (size,
  modification time, a hash of the first page) is not used: checking it would
  cost requests to the player on every track load. Nothing is written to the
  device's own storage.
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
2. **Fallback.** If nothing qualifies, only decks whose title and artist are
   known are considered
   ([ADR 0023](adr/0023-fallback-prefers-on-air-with-mixer.md)):
   - *With a link-capable mixer:* a playing on-air deck, whatever its position
     in the track (tempo master first, then device number). A deck that is not
     on air is never chosen.
   - *Without a mixer:* the playing tempo master, otherwise a playing on-air
     deck, otherwise any playing deck.
3. **Nothing.** Otherwise nothing is printed and the LED ring stays off (with
   a mixer, this includes the case that no deck is on air).

The LED ring breathes when a press would print: the selection is non-empty
and the printer counts as reachable, and no cooldown, print or rate limit
blocks the press (see [Service](#service) for the exact rule). After a
transferred receipt the button rests for the configurable cooldown (default
10 seconds).

Optionally, a double press prints a tracklist of the last played tracks; see
[settings.md](settings.md#tracklist-receipt).

Why not simply "the master"? A track that has been mixed out often keeps
playing until its end and keeps the tempo-master flag; it would be exactly the
track the guest is not hearing.

## Receipt

The receipt is rendered completely as a 1-bit image of the printer width
(384 dots for 58 mm paper) and sent as a raster image. This avoids printer
code pages, so titles in any script print correctly as long as the bundled
font covers them.

Printing encodes the image as ESC/POS: initialise, optional print density
(`ESC 7`), the image as `GS v 0` raster bands of at most 255 rows, a paper
feed and an optional cut. The encoder is pure and tested byte for byte.

The bytes go to the printer over Bluetooth Classic SPP
([ADR 0019](adr/0019-print-over-bluetooth.md)): an RFCOMM socket to the
printer's address and channel, opened fresh for every receipt and always
closed. A failed connection is retried twice, after 2 and 4 seconds (worst
case 36 s), then the receipt is dropped and the error is shown on the status
page. Between receipts the printer thread probes reachability with a short
connection every 20 seconds, never next to a queued or running print. A
failed probe is repeated after 5 seconds; two failures in a row make the
printer "not reachable", one success resets it, and only these transitions are
logged. The LED ring only breathes while the printer counts as reachable, but
a press prints regardless of that state. Setting up a connection to the
reference printer takes 0.2–0.7 seconds. The socket is replaceable in tests.

`bluetoothd` forgets which devices are trusted at every reboot (the system
partition is read-only and its changes live in RAM), so the device trusts the
saved printer address again after every start, once the Bluetooth controller
is on, and after every change of the address. A failure is retried after a
minute, then at longer intervals up to five minutes; printing does not wait
for it.

A serial port (UART) remains available as an alternative back end for
printers without Bluetooth; the image is set up for Bluetooth.

Content, top to bottom: optional logo, optional header text, one block per
selected track (title, artist; the tempo master is marked when there are
several), date and time, optional QR code, optional
footer text. All of this is configured in the web interface; see
[settings.md](settings.md).

## Hardware

Details: [hardware/](../hardware/).

- Raspberry Pi 4 Model B with its built-in Ethernet port, Raspberry Pi OS Lite
  64-bit ([ADR 0018](adr/0018-platform-raspberry-pi-4.md)).
- Battery-powered 58 mm receipt printer (ESC/POS), connected over Bluetooth
  ([ADR 0019](adr/0019-print-over-bluetooth.md)); it is charged directly from
  the USB-C power socket, not from the Pi
  ([ADR 0021](adr/0021-charge-the-printer-from-the-power-socket.md)).
- Push button on a GPIO input; its LED ring is driven from the 5 V rail through
  a transistor and dimmed with PWM ("breathing").
- DS3231 real-time clock on I2C.
- Power: 5 V from a USB-C socket for everything.

## Operation and robustness

- **Read-only root file system.** The root file system runs with an overlay so
  that pulling the plug at any time cannot corrupt it
  ([ADR 0008](adr/0008-read-only-root-and-rtc.md)). Settings live on a small
  separate partition that is only written when the user saves settings, with
  atomic replace and `fsync`.
- **Time.** The DS3231 provides the time at boot. There is usually no internet
  on a DJ network; the web interface can set the clock from the browser's
  time, and NTP is used when a known Wi-Fi network has internet access.
- **Network.** On Ethernet: DHCP where a server answers, otherwise a fixed
  link-local address; no other network services, and a firewall that admits only the data path. Wi-Fi is
  used only for configuration (see below).
- **Image configuration.** Boot configuration, overlay root, fstab, network
  profiles, firewall, systemd units and the pi-gen build recipe are in
  [`image/`](../image/README.md); the firewall rules are generated from
  `network/firewall.py` at build time. What was verified on a device and what
  is still to be tested is listed there.
- **Updates.** An update is a single signed bundle (manifest, application and
  dependency wheels, Ed25519 signature), applied from a USB stick or uploaded
  in the web interface, installed into a new versioned virtual environment on
  the data partition and activated by an atomic symlink switch. The previous
  version is kept, and the device rolls back automatically if the new one is
  not healthy after reboot ([ADR 0015](adr/0015-update-bundles.md)). A
  bundle also carries an allow-listed set of the image's system files (units,
  polkit rule, network and firewall configuration, privileged actions), which
  the image verifies and installs into the RAM overlay at every boot from the
  current release ([ADR 0022](adr/0022-system-files-in-update-bundles.md)).
  The operating system is updated by re-flashing.

## Configuration over Wi-Fi

([ADR 0014](adr/0014-wifi-client-and-timed-access-point.md))

- **Known Wi-Fi:** at power-up the device looks for known Wi-Fi networks and
  connects as a client if it finds one. The web interface is then reachable on
  that network.
- **Time-limited access point:** if no known network is found, the device opens
  its own WPA2 access point for a limited window (default 15 minutes, extended
  while the interface is in use). Afterwards Wi-Fi stays off until the next
  power-up. A lost client connection never opens the access point by itself.
- **On demand:** a 5-second press of the button opens the access point at any
  time and prints network name, password and address.
- **Web interface:** admin password required; receipt design with live
  preview and test print, behaviour, printer, network and system settings
  (including software update by bundle upload), status page. It is served by
  the service itself on the Wi-Fi address only, see "Web interface hosting". The
  full list is in [settings.md](settings.md).
- The LED ring blinks briefly while the access point is open.
- The web interface is never served on Ethernet; nothing is routed or bridged
  between Wi-Fi and Ethernet.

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

- The device only parses input from the DJ network and from the web
  interface. All parsers treat input as untrusted and bound every length and
  offset.
- The web interface is reachable only over Wi-Fi (a known network or the
  WPA2-protected, time-limited access point) and requires an admin password.
  Uploads (logo, fonts, settings files, updates) are size-limited and
  validated before use.
- See [SECURITY.md](../SECURITY.md) for reporting vulnerabilities.

## Open questions

Tracked as issues ([roadmap](roadmap.md)):

- Do CDJ-2000NXS2 and CDJ-3000 send status packets to an announced device
  with a virtual device number, like the CDJ-900NXS?
- Which mixers provide usable on-air information?
- Behaviour with several media containing the same rekordbox IDs, and with
  link loads between players.
- Update process from ADR 0015 and ADR 0022 on a real device: a full rollback
  after a failed trial boot is not yet tested (the update from the web
  interface end to end has been).
- The behaviour of players other than the CDJ-900NXS, not yet tested on a
  device. (The DHCP client was verified on a network with a DHCP server on
  2026-12-16; a DJ network with players and a DHCP server was not.)
