# Settings

This is the catalogue of settings that the web interface offers
([ADR 0014](adr/0014-wifi-client-and-timed-access-point.md)).

Settings are stored on the settings partition and written only when the user
saves ([ADR 0008](adr/0008-read-only-root-and-rtc.md)).
Saved settings take effect without a restart, except that an open access point
and a print that is already running keep their old values (see
[architecture](architecture.md#settings-reload)). Every change is
validated before it is stored; invalid input never replaces a working
configuration.

## Receipt content and layout

| Setting | Values | Default |
| --- | --- | --- |
| Logo | Upload (PNG, JPEG); conversion to black and white by threshold or dithering, with preview; width; invert | none |
| Header text | Multi-line text with placeholders (`{date}`, `{time}`, `{event}`) | empty |
| Footer text | Multi-line text with placeholders | empty |
| Event name | Text, used by the `{event}` placeholder | empty |
| Track fields | Title and artist always; optionally album, label, genre, BPM, key, year (from `export.pdb`) | title, artist |
| Master mark | Mark the tempo-master track when two tracks are printed | on |
| Fonts | Choice of bundled fonts; optional font upload (TTF or OTF, replaces the bundled font for the profile); separate sizes for title, artist and other text | bundled default |
| Date and time | Format, 24-hour clock, language of fixed labels | ISO date, 24 h, English |
| QR code | Off, fixed URL, or URL template with track placeholders (`{artist}`, `{title}`, `{album}`, `{label}`), for example a search on a music store or video platform | off |
| QR code size | Small, medium, large | medium |
| URL as text | Print the QR target as text below the code | on |
| Profiles | Several named layouts; one is active | one profile |

Tools in the same area:

- **Live preview** of the receipt in the browser, rendered by the same code as
  the print, with invented sample tracks (two tracks, one with the master
  mark) at the paper width of the printer. It follows the form fields before
  they are saved. A tracklist preview is shown when the tracklist receipt is
  on.
- **Test print** of the saved active profile (save and activate first).

SVG logos are not accepted: Pillow cannot draw SVG, and no pure-Python SVG
renderer that is safe against hostile files and GPL-compatible is available
for the device. The designer says so and asks for a PNG export instead.
Profiles can be created, renamed, duplicated, deleted and activated; the
active profile cannot be deleted.

## Behaviour

| Setting | Values | Default |
| --- | --- | --- |
| Cooldown after a print (starts when the receipt was sent to the printer) | 0–120 s | 10 s |
| Maximum tracks per receipt | 1–2 | 2 |
| Mid-track window | Minimum and maximum percent of the track ([ADR 0013](adr/0013-track-selection-audible-and-mid-track.md)); advanced | 10–90 % |
| Rate limit | Maximum receipts per minute | 4 |
| LED ring brightness | 10–100 % | 80 % |
| LED ring breathing speed | Slow, normal, fast | normal |
| Tracklist receipt | Double press prints the last tracks that were played; on or off | off |
| Tracklist length | 3–20 tracks | 10 |

## Printer

| Setting | Values | Default |
| --- | --- | --- |
| Connection | Bluetooth (RFCOMM) or serial port | Bluetooth |
| Bluetooth address | `AA:BB:CC:DD:EE:FF`; found with the search on the printer page | not set |
| RFCOMM channel | 1–30 | 1 |
| Paper width | 58 mm (384 dots), 80 mm (576 dots) | 58 mm |
| Print density | Heating time and heating dots, with test pattern | printer default |
| Serial speed | 9600, 19200, 38400, 115200 baud (serial port only) | 9600 |
| Paper feed at end | 0–10 lines | 4 |
| Cutter | Present or not | not present |
| Paper-out indication | On the LED ring, if the printer reports it | on |

The printer page can search for Bluetooth devices nearby (about ten seconds)
and use one of them: that saves its address, selects Bluetooth and trusts the
device in `bluetoothd`. `bluetoothd` forgets the trust at every reboot (the
system partition is read-only and its changes live in RAM), so the device
trusts the saved address again after every start, once the Bluetooth controller
is on, and after every change of the address; the status page shows how that
went. A failure is retried after a minute, then at longer intervals up to five
minutes; printing does not wait for it. Every receipt opens a fresh connection to the address
and channel; a failed attempt is retried up to two more times, after two and
then four seconds (only for errors that usually pass, such as "Host is down" or
a busy channel). While the device is idle it checks every 20 seconds whether
the printer accepts a connection, and every print counts as such a check. A
single failed check changes nothing (it is repeated after 5 seconds); the
printer counts as not reachable after two failed checks in a row, and one
success makes it reachable again. The LED ring breathes while the printer
counts as reachable. The state is a hint: a press always tries to print when
there is something to print, even if the last checks failed, and so does the
test print in the web interface. The
serial port is `/dev/serial0` unless `--serial-port` names another one; the
image is set up for Bluetooth only.

A new device has no printer address, so it cannot print the credentials
receipt of its access point either. Before the first start, the address can
be written to `track-id-printer.txt` on the boot partition of the microSD card
(FAT, editable on any computer; the image ships the file with every line
commented out):

```text
printer_bluetooth_address=AA:BB:CC:DD:EE:FF
printer_bluetooth_channel=1
```

The channel line is optional. At start the device copies these values into
its settings, but only while the settings have no Bluetooth address; the
printer page stays authoritative. Lines starting with `#` and empty lines are
ignored, lower case and `-` in the address are accepted, invalid values are
logged and ignored, and the file may be at most 4 KiB.

## Network

| Setting | Values | Default |
| --- | --- | --- |
| Known Wi-Fi networks | Several SSIDs with passwords and priority | none |
| Wi-Fi country | Regulatory domain (required for correct channels and power) | must be set on first use |
| Access point name | Text, up to 32 characters | `track-id-printer-` plus 4 random lower-case letters or digits, e.g. `track-id-printer-k3mq`, generated at first start |
| Access point password | Text, at least 12 characters | random, 16 characters of letters and digits without look-alikes (no 0 O 1 l I), generated at first start |
| Access point window | 5–60 min | 15 min |
| Host name | Name on the Wi-Fi network (`<name>.local`); one lower-case label of letters, digits and hyphens (RFC 1123), applied to the system when saved | `track-id-printer` |

The access point is a captive portal: phones and laptops that join it offer
"Sign in to network" and open the web interface. After a login or the
first-time setup the device treats that client as online until the service
restarts, so the interface also works in the normal browser.

## System

| Setting | Values | Default |
| --- | --- | --- |
| Admin password | Text, at least 10 characters | must be set on first use |
| Time zone | IANA time zone | `UTC` |
| Clock | Set from the browser's time (applied through a privileged action); automatic via NTP when the Wi-Fi has internet; the status page warns while the time was lost and not yet set | — |

Tools:

- Software update by upload of a signed `.tipbundle` (up to 32 MiB; format and
  process in [ADR 0015](adr/0015-update-bundles.md)): the file is verified,
  installed beside the running version and activated by a reboot with a trial
  boot. It is refused while Pro DJ Link devices were seen on the DJ network
  within the last 60 seconds. Version information.
- Export and import of all settings as a file (backup, cloning a second
  device). Passwords are not exported.
- Log download (login required, also on the Status page): the messages of the
  device software, the boot checks, NetworkManager and the kernel, for the
  current start or for the previous start. The previous start is the tail the
  device saved at its last clean shutdown or reboot; after a power cut there is
  none, and an older file is marked with its save time.
- Restart (the service process, a few seconds), factory reset (needs typing RESET and the admin password; deletes all
  settings and assets, then restarts).

## Status page

Read-only information for troubleshooting on site:

- Detected players and mixer, with model and device number.
- The device's own announcement: state, virtual device number, address and
  collisions ([ADR 0020](adr/0020-announce-with-a-virtual-device-number.md)).
- Per medium: whether `export.pdb` was found and how much of it has been read.
- What a button press would print right now, and why (selection result).
- Printer: connection (address and channel, or port), whether the printer was
  reachable at the last check and when, last receipts with time.
- Software version, uptime, network state, whether the service reports itself
  healthy.

The page refreshes itself every two seconds from `/status.json` (login
required): the JSON contains the raw status and the rendered page body. The
script that polls does not extend the session, so an open status page does not
keep a login alive. Without JavaScript a `<noscript>` meta refresh reloads the
page every five seconds; the content security policy limits scripts, styles,
images, frames and form targets, not this kind of navigation.

The status is the dictionary returned by `SetupHooks.status()`, which is
`track_id_printer.status.to_dict` of a `ServiceStatus`: `version`, `uptime_s`,
`decks` (device number, selection `reason`, `selected`, `playing`, `on_air`,
`tempo_master`, `title`, `artist`), `mixer_present`, `printable`,
`cooldown_running`, `rate_limited`, `media` (source player, slot, `state`
`reading`, `ready` or `failed`, `error`, `bytes_read` and `total_bytes` while
reading), `media_paused`, `printer` (`backend`
`bluetooth`, `serial` or `png`, `busy`, `last`, `target`, `checked`,
`reachable`, `reachability_at`, `reachability_detail`, `ready`, `trust`
(`pending`, `waiting`, `trusted`, `failed` or empty), `trust_detail`), `wifi`,
`healthy_reported`, `players` (device number, model name, `kind`, address),
`announcer` (`state`, `device_number`, `address`, `collisions`,
`last_collision_number`, `last_error`) and `recent_prints`. Missing keys only
make the page show less.

## Limits and storage

Validation is implemented in `src/track_id_printer/settings/schema.py`.
Limits that the tables above do not state:

- Rate limit: 1–60 receipts per minute.
- Print density: heating time 3–255 and heating dots 1–255, set together.
- Bluetooth address: empty or six upper-case hex pairs separated by colons (the
  form also accepts lower case and `-`).
- Language of fixed labels: English or German.
- Known Wi-Fi networks: at most 16, priority 0–100 (higher wins); password
  empty (open network) or 8–63 characters.
- Access point name 1–32 characters; access point password 12–63 printable
  ASCII characters; admin password 10–128 characters, stored only as a salted
  scrypt hash.
- Profiles: at most 20, names 1–40 characters; font sizes 6–64.
- Wi-Fi country: two-letter ISO 3166 code.
- Uploads: logo (PNG or JPEG) up to 1 MiB and 4 million pixels, font (TTF or
  OTF) up to 2 MiB, all assets together up to 6 MiB. A file is checked
  completely (decoded, or loaded as a font) before anything is written; the
  stored name is generated from the content type and never taken from the
  upload, and files that no profile refers to any more are deleted.

Settings are stored as JSON with a schema version (`{"schema_version": 2,
"settings": {…}}`), file mode 0600. Older files are migrated when they are
read; a file of schema version 1 keeps the serial printer it was written for. An export contains everything except
passwords; on import, passwords of networks that are already known are kept,
and nothing is written unless the whole import is valid.

## Fixed, not configurable

These follow from the [invariants](architecture.md#invariants) and are
deliberately not exposed as settings:

- Device number and whether the device announces itself on Pro DJ Link.
- Read rate and pauses for media access over NFS.
- Network configuration of the Ethernet side (DHCP where a server answers,
  otherwise a fixed link-local address derived from the board's serial number;
  no configurable address on the DJ network).
- Printing a receipt without a recognised track.
- Serving the web interface on Ethernet, routing or bridging between Wi-Fi and
  Ethernet.

## Tracklist receipt

A double press of the button prints the tracks that were played most
recently, newest first, when the setting is on. The order follows the moment a
track became audible, also if its metadata arrived later. A track counts as played once
it has been audible long enough: 10 seconds on air when a link-capable mixer is
present, otherwise 60 seconds of playing time. The history is kept in RAM only
and starts empty after power-up. The long press stays reserved for the access
point.

## Ideas for later

- **Receipt counter:** a running number on the receipt; it would only count
  until power-off, because the device does not write during operation.
