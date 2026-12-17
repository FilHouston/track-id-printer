# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

Changes since the last release are collected as fragments in
[changelog.d/](changelog.d/) and moved here at the next release.

<!-- towncrier release notes start -->

## [0.1.11] - 2026-12-16

First published release. Earlier version numbers were test builds that were
never published.

### Added

- **Track IDs at the push of a button:** prints artist and title of the track
  that is playing on a Pro DJ Link network on a 58 mm receipt. Optional
  fields: date and time, album, label, genre, key, year, BPM, a logo, header
  and footer texts and a QR code (fixed URL or a template with track
  placeholders).
- **Track selection** ([ADR 0013](docs/adr/0013-track-selection-audible-and-mid-track.md),
  [ADR 0023](docs/adr/0023-fallback-prefers-on-air-with-mixer.md)): decks that
  are playing, on air (with a link-capable mixer) and between 10 % and 90 % of
  the track, tempo master first, at most two tracks. With a mixer, a deck that
  is not on air is never printed; without one, the playing tempo master is the
  fallback. Nothing is printed when no deck qualifies, and the LED ring then
  does not breathe.
- **Tracklist receipt** on a double press (off by default): the last 3 to 20
  tracks that were audible, in the order they became audible.
- **Pro DJ Link:** the device listens to player and mixer status and announces
  itself with a virtual device number from 7 to 15, above every player number,
  and goes silent on a collision ([ADR 0020](docs/adr/0020-announce-with-a-virtual-device-number.md)).
- **Metadata from `export.pdb`:** a read-only NFSv2 client reads the rekordbox
  database from the player's USB stick or SD card when a track from it is
  loaded. Reads are rate limited, held back completely while a deck loads a
  track, continue after an interruption and are bound to the medium they came
  from (a changed stick or a player that disappears discards the data). The
  status page shows the progress per medium.
- **Printing over Bluetooth** to a battery-powered ESC/POS printer (reference
  model Netum NT-1809DD, [ADR 0019](docs/adr/0019-print-over-bluetooth.md)),
  with a reachability check for the LED ring. The cooldown and the
  receipts-per-minute limit count only receipts that reached the printer; a
  receipt interrupted while sending is not repeated automatically.
- **Setup from a phone:** the device joins a known Wi-Fi network or opens its
  own password-protected access point for 15 minutes after power-up or a long
  button press, with a captive portal. A long press prints the access data,
  with a QR code to join the network.
- **Web interface** with first-time setup, login, receipt designer with
  profiles, live preview and test print, printer, network and system pages,
  status page (with the device uptime since boot), log download, settings
  export and import, and a factory reset. The Restart button reboots the whole
  device, so the log of the previous start is saved and can be downloaded
  afterwards.
- **Network safety on the DJ side:** DHCP where a server answers, otherwise a
  fixed link-local address after 15 seconds; no DHCP server, no web interface
  and no routing on Ethernet, enforced by an nftables firewall.
- **Raspberry Pi OS image:** read-only root file system, separate data
  partition, hardened systemd units, real-time clock support (DS3231), and a
  warning on the status page when the clock is not set.
- **Signed updates** from the web interface ([ADR 0015](docs/adr/0015-update-bundles.md),
  [ADR 0022](docs/adr/0022-system-files-in-update-bundles.md)): bundles are
  verified against the project's release key, applied atomically, and rolled
  back automatically if the new version does not start. Updates are refused
  while Pro DJ Link devices are active.
- **Hardware:** bill of materials (about 160 EUR), wiring for a Raspberry Pi 4
  with an illuminated button, LED ring and RTC, a 3D-printed enclosure with a
  magnetic lid (STL and STEP), and a step-by-step build guide in English and
  German.
- **Simulation without hardware:** `track-id-printer simulate` replays
  scenarios through the whole pipeline and writes the receipts as PNG files;
  the device service also runs on a computer with fake hardware.

### Security

- The web interface is only reachable over the device's own Wi-Fi, with CSRF
  protection, per-client and global login limits, server-side sessions that
  end on logout, password change and factory reset, and limits on connections,
  headers and uploads. The threat model is described in
  [SECURITY.md](SECURITY.md).
- Parsers of network packets and `export.pdb` are bounded against crafted
  input; player addresses are only used if they match the sender and the DJ
  network.
- The service runs unprivileged with a system call filter and memory and task
  limits; privileged actions go through a fixed set of polkit-controlled
  units.

### Known limitations

- Tested with a CDJ-900NXS on a network without a DHCP server. Ethernet with a
  DHCP server, Wi-Fi client mode and the Bluetooth printer search have been
  verified on a device. Other players, the rollback after a failed update, the
  "Restart device" button, the log of the previous start and the no-disturbance measurement on real players
  are not verified yet (see the [test list](image/README.md#to-be-tested)).
- Metadata comes only from `export.pdb`; rekordbox Link, laptops, CDs and
  streaming are not supported.
- The reference printer reports no paper status, so the device cannot warn
  when the paper runs out.
- The Bluetooth connection to the printer occasionally drops and recovers by
  itself, usually within a minute, once after about 10 minutes (see the
  [build guide](docs/build-guide.md#known-limitations)).

[Unreleased]: https://github.com/FilHouston/track-id-printer/compare/v0.1.11...HEAD
[0.1.11]: https://github.com/FilHouston/track-id-printer/releases/tag/v0.1.11
