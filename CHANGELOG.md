# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- The `detect-private-key` hook in pre-commit and in the lint job of CI.

### Changed

- README (English and German): the benefit comes first (what the device does,
  sample receipt, three direct entry points, key facts) and a new section
  "Try it without hardware" describes the simulation. The Bluetooth printer
  address is no longer called optional (without it the setup Wi-Fi access data
  cannot be printed), and the install steps say that there is no image to
  download until the first release is published.
- `.gitignore` also covers the default receipt folder, PNG receipt files,
  network captures, keys, `.env` files, settings exports, log downloads and
  update bundles.
- The bug report form and the Device log section of the System page warn that
  logs contain the printer's Bluetooth address, host names and player addresses.
- Track selection: when a link-capable mixer is present, the fallback (used
  when no deck is both audible and mid-track) only considers decks that are on
  air, whatever their position in the track. Before, a faded-out tempo master
  near its end could win over the on-air deck that had just started. If no deck
  is on air, nothing is printed and the LED ring stays off. Without a mixer the
  behaviour is unchanged (ADR 0023).

### Fixed

- Label, genre, key and year were selectable as track fields and shown in the
  preview, but the `export.pdb` parser did not read them, so they stayed empty
  on the receipt and `{label}` stayed empty in the QR link. The parser now reads
  the label, genre and key tables and the year of the track row (no additional
  reads over NFS) and the receipt uses them.
- The tracklist receipt kept entries in the order their metadata arrived. It is
  now ordered by the moment a track became audible, also when metadata arrives
  later, and the limit of 50 entries drops the oldest by that order.
- The credentials receipt of a long press shows the name and password the
  access point is actually running with, also if they were changed in the
  settings while it was open (the new values apply the next time it opens), and
  it is printed only after the access point was confirmed up. If the access
  point does not start, no receipt is printed. The status page shows the active
  name as well.
- The cooldown and the receipts-per-minute limit start when a receipt has been
  transferred to the printer, not when it is queued. A receipt that never
  reached the printer only triggers a short guard (2.5 s) against a double
  press and uses up no quota. This applies to the track receipt and the
  tracklist.
- A Bluetooth or serial connection that breaks while a receipt is being sent
  is no longer retried by itself, which could print a duplicate. Such a
  receipt counts as printed for the cooldown and the limit.
- The pause while a deck loads a track now holds back every request to the
  players: the loading state reaches the reader before a new read is queued,
  a pause that starts during the rate-limit wait is honoured, and RPC retries
  and portmapper lookups wait for the end of the pause as well. Before, a read
  could still go out while a deck was loading.
- Track data is bound to the medium it was read from. A player that announces
  itself with another IP or MAC address, a medium that its player reports
  ejected, or a player without a valid keep-alive for 10 seconds ends the
  cached database, stops a running read and discards results still on their
  way. Before, a stick with the same rekordbox ID could get the title of the
  previous stick on the same player.
- A player that has disappeared gets no more requests until it announces
  itself again, and the wait after failed reads is kept. Before, a deck that
  kept playing a track from a vanished player triggered a new read of that
  player every second after 60 seconds. The status page no longer lists media
  of players that have gone.

## [0.1.10] - 2026-12-15

First release. Versions 0.1.0 to 0.1.9 were withdrawn before publication
because they failed on the device (the first-time setup could not be saved,
setting the clock stopped the service, 0.1.7 could not reach players on a DJ
network without a DHCP server, and 0.1.8 still had no address on such a
network, the announcer could not read its own address and writes to `/data`
failed after a confirmed update) or, for 0.1.9, because a security review
before publication led to the hardening listed under Security.

### Added

- Captive portal on the setup access point: its DNS answers every name with the
  device address and the web interface redirects probe requests and foreign
  host names to itself, so phones and laptops offer "Sign in to network" and
  open the web interface. The firewall also admits DNS over TCP on Wi-Fi.
- Release workflow that builds the flashable SD card image (pi-gen, pinned
  commit, data partition with the application installed) on a GitHub-hosted
  ARM runner and attaches it to a draft GitHub release, together with the
  update bundle; the release is published after a test on a device. The bundle is signed offline with the project's release key
  (`scripts/sign-release.sh`); the image trusts that key, so later releases
  can be installed from the web interface.
- Project foundation: licensing (GPL-3.0-or-later for software,
  CERN-OHL-S-2.0 for hardware), REUSE compliance, contribution guidelines,
  code of conduct and security policy.
- Architecture documentation, architecture decision records and roadmap.
- Python package skeleton with smoke tests, strict type checking and CI.
- Hardware bill of materials, wiring plan and enclosure placeholder.
- License review of planned third-party components.
- Parser for Pro DJ Link keep-alive, player status and mixer status packets.
- Deck state tracking: latest status per player, mixer presence, playing time per
  loaded track and position estimate from the beat number.
- Track selection rule (ADR 0013): audible, mid-track decks with tempo master
  first, a fallback to the playing master and a reason for every deck.
- Parser for rekordbox `export.pdb` databases that resolves a track ID to
  title, artist, album, BPM and duration, tested with synthetic databases.
- Read-only NFSv2 client (with minimal ONC RPC over UDP) that fetches
  `export.pdb` from a player's USB or SD export, rate limited and with stale
  handle recovery.
- `TrackSource` interface with a Pro DJ Link source that combines deck state with
  `export.pdb` metadata per medium (serialised, paused while a deck loads,
  retried with backoff) and maps decks to selection inputs.
- Receipt renderer: logo, header, track blocks, date and time, QR code and
  footer are drawn as a 1-bit image of the printer width with the bundled IBM
  Plex Sans font (OFL-1.1); `PngPrinter` writes it to PNG files for the
  simulation. New dependencies: Pillow and segno.
- Print controller for button, cooldown and LED state: it selects the tracks,
  renders the receipt, sends it to a printer and ignores the button during the
  cooldown after a print.
- `track-id-printer simulate <scenario.toml>`: replays a scenario (players,
  mixer, media, timeline) through the whole pipeline without network or
  hardware and writes the receipts as PNG files; `--interactive` turns the
  Enter key into the button. Example scenarios for single deck, transition,
  mixed-out master with and without mixer, track just started and no metadata
  in `examples/scenarios/`.
- ESC/POS printer back end that sends the receipt image as raster bands over the
  UART, with chunked writing and optional flow control. New dependency: pyserial.
- Button gestures (single, double, 5-second long press), LED ring patterns
  (breathing, access-point blink, paper-out) and RTC access via `hwclock`, with
  fake implementations; GPIO back end via gpiozero as optional extra `pi`.
- Played-track history and an optional tracklist receipt on double press, also
  available in the simulation (`press_double`).
- Test protocol proving that the device does not disturb a running DJ set, and
  ADR 0015 on signed, atomically applied update bundles.
- Wi-Fi state machine for configuration (known networks, time-limited access
  point, long press), NetworkManager adapter and firewall rules that keep Wi-Fi
  and the DJ network apart.
- Settings storage: validated schema for all settings, atomic JSON storage with
  schema migration, password hashing, export and import.
- Signed update bundles: build, sign, verify and apply with atomic switch and
  rollback after a failed trial boot; maintainer CLI `track-id-printer-bundle`.
- Device service `track-id-printer run` with a receive-only Pro DJ Link
  listener, gestures, LED, Wi-Fi, printing and health reporting; `--self-check`.
- Web interface (ADR 0016): first-run setup, login with CSRF protection and rate
  limiting, settings pages for behaviour, printer, network and system. New
  dependencies: Flask, waitress.
- Image configuration (`image/`): pi-gen stage, read-only root, data partition,
  networking, generated firewall, hardened systemd units and the update boot
  guard.
- Receipt designer with profiles, logo and font uploads and live preview, and a
  status page for troubleshooting on site.
- The service hosts the web interface on the Wi-Fi address, reloads saved
  settings, manages Wi-Fi profiles, host name and data partition writes, and
  accepts signed updates; an nftables guard drops forbidden traffic on Ethernet.
- Build guide from parts to first receipt (`docs/build-guide.md`) and German
  translations of the README and the build guide.
- `image/scripts/build-wheelhouse.sh` and `check-wheelhouse.py` build and check
  the wheels for the device; the workflow `wheelhouse.yml` builds them on
  GitHub-hosted ARM runners, tests an offline install and publishes them as an
  artifact. CI reminds about German translations when only the English
  document changed.
- Lock file `requirements/device.txt` with exact versions and hashes of the
  runtime dependencies; the wheelhouse is built only from it, so builds of the
  same commit get the same dependency files.
- Enclosure design 1 in `hardware/enclosure/`: base, magnetic lid and an
  optional clamp bracket as STL (print orientation) and STEP (editable
  source), an assembly with all purchased parts, print settings, hardware list
  and the dimensions that are still estimates.
- The status page warns when the clock is not set: the time could not be
  loaded from the real-time clock at start (for example because the DS3231
  stopped while its coin cell was flat), so receipts would show a wrong date
  and time. Setting the clock on the System page clears the warning.
- A 100 nF capacitor between the button input and GND in the wiring, the
  bill of materials and the build guide.
- The credentials receipt of the access point carries a QR code that phone
  cameras use to join the network directly.
- A software update can be installed from the first-time setup page, before
  an admin password exists. Only signed bundles are accepted, as before, and
  the web interface is only reachable over the device's own Wi-Fi.
- Log download on the Status and System pages (login required): the journal of
  the application, the boot checks, NetworkManager and the kernel for the
  current start, or for the previous start if the device kept it, as a text
  file for troubleshooting (including the Ethernet profile and system files
  steps). The service user joins the group `systemd-journal`
  to read it.
- Release from the captive portal after login: once a client has logged in or
  finished the first-time setup, its connectivity probes are answered like a
  network with internet access, so Android no longer sends the browser over
  mobile data and the web interface works in the normal browser (file pickers
  for logo and font upload). The page after the login shows a hint. The
  release lasts until the service restarts and is not undone by logging out.
- The log of the previous start survives a reboot: at shutdown and reboot
  (including the boot guard's), `tip-log-save.service` writes the tail of the
  journal (at most 1 MiB) to `/data/log/previous-start.txt`, and the log
  download of the previous start serves it. Nothing is written to the SD card
  during normal operation; a power cut cannot be covered.
- Update bundles carry the image's own system files (format 2, ADR 0022): the
  service's units and drop-ins, the polkit rule, the NetworkManager and
  firewall configuration, the privileged-action script and its wrappers, from
  a fixed allow-list. The new boot step `tip-system-files.service` verifies the
  signed manifest of the current release again at every boot and installs its
  files into the RAM overlay before the firewall, polkit, NetworkManager and
  the service start, so fixes to these files no longer need a new SD card
  image and a rollback restores the previous release's files. The boot guard,
  the boot step and the update keys stay in the image, and so does a floor
  version (by default the image's own) below which a release's system files
  are never installed. Devices with 0.1.7 or older need one flash of a newer
  image before they accept these bundles.

### Changed

- Hardware: a battery-powered 58 mm receipt printer on USB (reference model
  Netum NT-1809DD) replaces the panel-mount TTL printer; the device runs on
  5 V from a USB-C socket, without PD trigger, step-down converter, level
  divider and buffer capacitor (ADR 0017). Bill of materials, wiring and build
  guide updated; the software's USB transport follows in milestone M2.
- Platform: a Raspberry Pi 4 Model B with its built-in Ethernet and USB ports
  replaces the Raspberry Pi Zero 2 W with the Ethernet/USB hub HAT, so that
  the reference build can be tested on available hardware (ADR 0018,
  supersedes ADR 0004). Bill of materials, wiring, build guide and the
  enclosure's electronics compartment updated.
- Printing: receipts go to the printer over Bluetooth Classic SPP (RFCOMM),
  with a fresh connection per receipt and up to three attempts (pauses of 2 s,
  then 4 s; only errors that usually pass are retried, worst case 36 s), and a
  reachability check every 20 seconds; the LED ring only breathes while the
  printer is reachable. The printer counts as not reachable only after two
  failed checks in a row (a failed probe is repeated after 5 s, one success
  resets at once; only the transitions are logged), a probe is skipped when a
  receipt is queued and does not follow a print right away. A press prints
  whenever there is something to print, even if the printer was not reachable
  at the last check: that state is only a hint for the LED ring and the status
  page. The printer is chosen in the web interface; its USB cable only
  charges it. New settings `printer.transport`, `printer.bluetooth_address`
  and `printer.bluetooth_channel` (settings schema 2). The image switches
  Bluetooth on and no longer reserves the UART (ADR 0019).
- Pro DJ Link: the device announces itself with a virtual device number from
  7 to 15 (claim, then one keep-alive every 1.5 seconds, broadcast through
  Ethernet only) instead of only listening, and goes silent on a collision.
  The status page shows the number; the Ethernet firewall lets exactly these
  broadcasts out (ADR 0020, supersedes ADR 0005).
- Hardware: the printer is no longer plugged into the Pi. Its USB cable, with
  the USB-A plug cut off, is soldered with plus and minus directly to the
  USB-C panel socket, so the printer charges whenever the device is powered
  without loading the Pi's USB ports (ADR 0021). Wiring, bill of materials,
  build guide and enclosure notes updated.
- The button is polled every 10 ms in its own thread, and a level change
  needs three equal samples in a row, instead of using edge callbacks.
  Interference on an unshielded button line can otherwise flood the edge
  detection and swallow real presses.
- If the first-time setup cannot be saved, the error page shows the reason
  and the service logs it. Before the first save nobody can log in to the
  status page, so this is the only place to see it on the device.
- The time zone is chosen from a select instead of a suggestion list, which
  does not open on many phones. Without a time zone database the field falls
  back to text input.
- The status page says that track data is read when a track from a USB stick or
  SD card is loaded on a player, not when the medium is inserted (ADR 0006
  and the architecture document are worded the same way).
- The log now names the players (first status packet, lost and back), each
  track data download (start, progress in steps of 25 %, size and duration,
  failures with the error) and the address the announcer uses or lacks.

### Fixed

- On a DJ network without a DHCP server, Ethernet never got an address. The
  device now has two Ethernet profiles: `tip-ethernet-dhcp` is tried first
  (15 s) and a lease is taken whenever a server answers; if it fails,
  NetworkManager falls back to `tip-ethernet` (method manual) with a fixed
  link-local address (169.254.x.y/16, derived from the board's serial number).
  `tip-ethernet-profile.service` writes both at every boot. Needs a new SD
  card image or an update bundle.
- The announcer reads the addresses of eth0 with `ip`; the service's system
  call filter now allows what `ip` needs (it drops its capabilities with
  `capset`), so the device announces itself on the DJ network.
- Writes to `/data` failed with "Read-only file system" after a trial boot
  was confirmed: the boot guard's `remount,ro` also set the read-only flag of
  the mount point, which reached the running service's mount namespace. The
  guard now follows it with `remount,bind,rw`, like the `data-ro` action. The
  boot guard is protected from update bundles (ADR 0022), so this fix only
  reaches devices that get a new image.
- An interrupted `export.pdb` download continues at the byte offset reached
  instead of starting over, if size and modification time of the file are
  unchanged (at most two partial downloads are kept in memory).
- The ONC RPC credentials sent to players carry the machine name
  `track-id-printer` instead of an empty one.

### Security

- Web interface: fewer simultaneous connections, a shorter idle timeout and a
  smaller header limit, so that an unauthenticated client on the Wi-Fi can tie
  up much less memory with large uploads. Uploaded update bundles are no longer
  copied a second time in memory-backed storage.
- Login: failed attempts from all clients together now lock the login for a
  growing time, in addition to the lock per client.
- Sessions are registered on the device: logging out, changing the admin
  password and a factory reset invalidate copied session cookies.
- A factory reset now also asks for the current admin password.
- Logos are only decoded as PNG or JPEG when they are imported or loaded.
- The firewall admits mDNS (UDP 5353) on Wi-Fi so that the `.local` host name
  works; Ethernet is unchanged.
- SECURITY.md describes the threat model of the web interface.
- The `export.pdb` parser is bounded against crafted files: strings are
  truncated to 1024 bytes before decoding, rows are walked lazily and capped
  per table, the track index is capped at 200,000 tracks, and pages whose row
  index cannot fit into the page are skipped. Many row offsets pointing at one
  long string no longer multiply memory use.
- The service unit sets `MemoryHigh=384M`, `MemoryMax=512M` and `TasksMax=128`,
  so a runaway process is restarted instead of taking the device down.
- The address in a keep-alive packet is only used as a player's NFS host if it
  equals the datagram's source address, is a unicast IPv4 address on a network
  of the DJ interface and is not one of the device's own addresses. Other
  addresses are ignored with a rate-limited warning.
- The shutdown log save refuses to write if `/data/log` is a symbolic link, not
  a directory, not owned by root or writable by others. It creates the
  directory without following links and writes its temporary file inside it.

[Unreleased]: https://github.com/FilHouston/track-id-printer/compare/v0.1.10...HEAD
[0.1.10]: https://github.com/FilHouston/track-id-printer/releases/tag/v0.1.10
