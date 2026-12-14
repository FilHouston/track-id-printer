<!--
SPDX-FileCopyrightText: 2026 Fil Houston
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Image

Configuration of the Raspberry Pi OS Lite image (64-bit, Bookworm) as
reviewable files, plus a [pi-gen](https://github.com/RPi-Distro/pi-gen) recipe
that applies it. Decisions: [ADR 0018](../docs/adr/0018-platform-raspberry-pi-4.md),
[0020](../docs/adr/0020-announce-with-a-virtual-device-number.md),
[0008](../docs/adr/0008-read-only-root-and-rtc.md),
[0014](../docs/adr/0014-wifi-client-and-timed-access-point.md),
[0015](../docs/adr/0015-update-bundles.md),
[0022](../docs/adr/0022-system-files-in-update-bundles.md). Pins: [hardware/wiring.md](../hardware/wiring.md).

**Status: nothing here has been run on a device.** The image is built by the
release workflow (`.github/workflows/release.yml`) on a GitHub-hosted ARM
runner, including the data partition with the application. What CI can check is
listed under "Checks"; everything else is marked
**UNTESTED (M5)** below and has to be confirmed when milestone M5 is run on
hardware.

## Layout

| Path | Content |
| --- | --- |
| `config/config.txt` | Appended to `/boot/firmware/config.txt`: Bluetooth stays on, I2C, DS3231 |
| `config/cmdline.txt` | Replaces `cmdline.txt`: no serial console, overlay root, `eth0`/`wlan0` names |
| `config/fstab` | Appended to `/etc/fstab`: the data partition |
| `files/` | Copied to `/` in the image (units, NetworkManager, polkit, nftables, guard, wrappers) |
| `scripts/assemble-rootfs.sh` | Assembles `files/`, the generated firewall files and the vendored update modules into the tree the image and the update bundle are built from |
| `scripts/generate-firewall.py` | Writes the nftables ruleset and the sysctl file from `network/firewall.py` |
| `scripts/add-data-partition.sh` | Appends the `tipdata` partition to the built image, optionally installs a first release |
| `scripts/build-wheelhouse.sh` | Builds the wheelhouse (application and dependencies as aarch64 wheels for CPython 3.11) |
| `scripts/check-wheelhouse.py` | Checks that every wheel of a wheelhouse fits the image |
| `pi-gen/config`, `pi-gen/stage-tip/` | pi-gen configuration and the custom stage |
| `build.sh` | Prepares pi-gen and runs the Docker build |

## What the image contains

- **Boot** (`config/config.txt`, `config/cmdline.txt`): no `enable_uart` and
  no `disable-bt` overlay, so the on-board Bluetooth controller keeps the PL011
  UART (`ttyAMA0`) and the GPIO14/15 UART stays unused; the serial console is
  removed from the kernel command line and the getty units for `ttyAMA0` and
  `ttyS0` are masked.
  `dtparam=i2c_arm=on` and `dtoverlay=i2c-rtc,ds3231` bring up the RTC with
  the kernel driver (`/dev/rtc0`). No PWM overlay: the LED ring on GPIO18 is
  driven by gpiozero with lgpio; `dtparam=audio=off` keeps the on-board PWM
  audio away from that pin. `net.ifnames=0` keeps the names `eth0` and `wlan0`
  that the firewall and `network/manager.py` assume.
- **Bluetooth** (the receipt printer). `bluez` and `pi-bluetooth` (which brings
  up the on-board controller and depends on its firmware) are installed and
  `bluetooth.service` is enabled; `bluetoothd` powers the controller itself
  (`AutoEnable=true` in Bookworm). `tip-bluetooth-on.service` runs
  `privileged-action bluetooth-on` at every boot before the application: it
  waits up to 10 s for the controller, runs `rfkill unblock bluetooth` (the
  rfkill state lives in RAM on this image) and `bluetoothctl power on`. The
  application prints over a plain RFCOMM socket to the printer's address
  (`AF_BLUETOOTH` in the unit's `RestrictAddressFamilies`), without `rfcomm
  bind`, a device node or `bluetoothd`. The web interface's printer search and
  trust step run `bluetoothctl` as `tip`, which `bluetoothd`'s D-Bus policy
  admits through the group `bluetooth`. `bluetoothd` keeps its device list,
  and with it a trust, in `/var/lib/bluetooth` in the RAM overlay: it is gone
  after a reboot. Printing does not depend on it. The application therefore
  trusts the configured printer again after every start, once `bluetoothctl
  show` reports the controller powered, and after every change of the
  address: `trust`, and if `bluetoothd` does not know the device yet, a search
  and `trust` again. A failure is logged and shown on the status page and
  retried after 60 s, doubling up to 5 minutes. `/var/lib/bluetooth` is not
  moved to `/data`: that partition is read-only outside short write windows
  (power-loss safety), while `bluetoothd` writes its cache and keys whenever it
  likes.
- **Printer address on the boot partition.** A new device has no printer
  address and so cannot print the credentials receipt of its access point,
  which is the only way into the web interface. The image therefore ships
  `/boot/firmware/track-id-printer.txt` (from `files/boot/firmware/`), with
  every line commented out. Anyone can edit it on the FAT partition of the
  microSD card from any computer before the first start:
  `printer_bluetooth_address=AA:BB:CC:DD:EE:FF` and optionally
  `printer_bluetooth_channel=1`. The unit passes `--boot-file` with that path;
  at start the service copies the address (and a valid channel) into the
  settings while they have no address, and saves them like the other
  first-start values. Invalid lines are logged and ignored. The partition is
  mounted read-only (`defaults,ro`, vfat files readable by everyone), and
  `ProtectSystem=strict` keeps it readable for the service; it is mounted by
  `local-fs.target`, long before the service starts. Once the web interface
  has an address, the file is ignored; clearing the address there makes the
  file count again at the next start.
- **Read-only root.** The stock Raspberry Pi OS mechanism is the `overlayroot`
  package plus `overlayroot=tmpfs` on the command line (this is what
  `raspi-config nonint enable_overlayfs` does in Bookworm; the interactive
  `do_overlayfs` has no non-interactive form). The build does the same two steps
  directly instead of calling raspi-config in a chroot, with one deliberate
  difference: `overlayroot=tmpfs:recurse=0`. With the default (`recurse=1`)
  every other file system from `/etc/fstab` would be overlaid as well, and
  writes to `/data` would silently end up in RAM. The overlay lives in RAM
  and is discarded at power-off; `/boot/firmware` is mounted read-only
  (`defaults,ro` in `/etc/fstab`). The journal is volatile and limited to 16 MiB.
- **Data partition.** ext4, label `tipdata`, mounted at `/data` with
  `ro,noatime,nodev,nosuid,exec,nofail` (`exec` because the application runs
  from `/data/current`). Layout per ADR 0015: `/data/releases/<version>/`,
  `/data/current`, `/data/previous`, `/data/update-state.json`, plus
  `/data/settings/settings.json` and `/data/settings/assets`. `/data` belongs to
  `tip` so the application can switch symlinks; `settings/` is mode 0700.
- **Clock.** `/etc/adjtime` is `UTC`; `fake-hwclock` is purged. At boot
  `tip-rtc-load.service` runs `hwclock --hctosys` once (it waits up to 10 s for
  `/dev/rtc0`, because the driver is loaded asynchronously). The application's
  `hwclock --hctosys` and `--systohc` calls reach the same root action through a
  wrapper (see "Privileges").
- **Ethernet.** One NetworkManager keyfile, `tip-ethernet.nmconnection`, bound to
  `eth0`: `ipv4.method auto` with a fixed link-local address (written at every
  boot by `ethernet-profile`, see "Ethernet and link-local"), no DHCP timeout,
  IPv6 disabled, no mDNS or LLMNR, no hostname sent. NetworkManager's connectivity check is off and no
  automatic default connection is created. Avahi is restricted to `wlan0`.
- **Wi-Fi.** The radio is off at boot (NetworkManager's persisted state, which
  pi-gen writes when `WPA_COUNTRY` is unset, plus `tip-wifi-off.service` as a
  safeguard). Known networks and the access point profile are created by the
  application through `nmcli` (autoconnect off). `iw` is installed for the
  regulatory domain; `dnsmasq-base` provides DHCP/DNS for the access point
  (the dnsmasq service is not installed). Captive portal: the file
  `/etc/NetworkManager/dnsmasq-shared.d/10-track-id-printer.conf` makes the
  access point's DNS answer every name with `10.42.0.1` (no upstream) and
  announces the interface as captive portal URI (DHCP option 114). The web
  interface redirects probe paths and foreign `Host` headers to the address it
  is bound to, so phones offer to sign in. Once a client has logged in (or
  finished the first-time setup), the web interface answers that client's
  probes (by address, kept in memory until the service restarts, not undone by
  logging out) like a network with internet access (204 or the expected
  success page). Android then stops treating the network as captive and uses it
  for normal apps, so the web interface also works in the browser, with file
  pickers (logo and font upload), not only in the small sign-in window. The
  page after the login tells the user so. The firewall admits DNS (UDP and
  TCP 53) on Wi-Fi only.
- **Firewall.** `firewall.nft` and `90-track-id-printer.conf` are generated by
  `scripts/generate-firewall.py` from `network/firewall.py` and installed to
  `/etc/track-id-printer/firewall.nft` and `/etc/sysctl.d/`. `/etc/nftables.conf`
  only declares and deletes the table (so a reload replaces it) and includes the
  generated file. `tests/test_image_firewall.py` checks that the generated files
  equal the Python output.
  An `output` chain (policy accept) accepts, on `eth0`, only the announcer's
  broadcasts to 255.255.255.255, UDP port 50000, with the exact lengths of the
  claim and keep-alive packets, and then drops, on `eth0` only, every packet to
  UDP destination ports 50000-50002, 123 and 5353 and every packet from UDP
  source port 67, as a second line of defence for the invariants (architecture,
  "Invariants"). This is also what keeps `systemd-timesyncd` (part of the image,
  needed for NTP on a known Wi-Fi network) off the DJ network: its NTP requests
  on Ethernet are dropped. A DNS lookup of the time server's name could still
  leave on Ethernet if the DHCP server hands out a DNS server; it carries no
  Pro DJ Link or NTP traffic and is not blocked. Avahi is restricted to `wlan0`
  and `eth0` is denied (`avahi-daemon.conf`; `tests/test_image_firewall.py`
  checks both). **UNTESTED (M5):** that `nft -c` accepts the ruleset (CI checks
  this) and that nothing the data path needs is caught by the drops.
- **Service.** `track-id-printer.service` runs
  `/data/current/venv/bin/python -m track_id_printer run --interface eth0 --remount-data --set-host-name --updates --health-dir /run/track-id-printer --settings /data/settings/settings.json --assets /data/settings/assets --boot-file /boot/firmware/track-id-printer.txt`
  as user `tip`. `--remount-data`, `--set-host-name` and `--updates` switch on the
  parts that need the privileged actions below; without them (a development
  machine) the service never touches the system. The process exits with code 75
  after a restart from the web interface; `Restart=on-failure` and
  `RestartForceExitStatus=75` start it again.
- **Python environment** (ADR 0015). The release virtual environments are created
  with `--system-site-packages` (by `update/apply.py` and by
  `add-data-partition.sh`), so `gpiozero` and `lgpio` come from the packages
  `python3-gpiozero` and `python3-lgpio` (Raspberry Pi archive, Bookworm
  versions 2.0 and 0.2.2; `lgpio` has no aarch64 wheel on PyPI). Bundles and the
  wheelhouse carry the application and its other dependencies, not these two;
  pip installs with `--ignore-installed`, so a package with the same version on
  the system never replaces a listed wheel. The Debian package `python3-lgpio`
  is built for the system Python of the image (3.11), so bundles must be built
  for that interpreter.
- **Boot guard** (ADR 0015). `boot-guard.py`, a standard-library wrapper around the
  application's `update/state.py` (see "Boot guard"), on the
  read-only root, with the units `tip-boot-guard.service` (decides before the
  application starts) and `tip-boot-guard-watch.service` (waits for
  `/run/track-id-printer/healthy`). Tests: `tests/test_image_boot_guard.py`.
- **System files from updates** (ADR 0022). `system-files.py` with
  `tip-system-files.service` installs the system files the current release
  carries over the image's files at every boot (see "System files from
  updates"). Tests: `tests/test_image_system_files.py`.
- **Removed or off:** SSH, first-boot root resize, swap, `nfs-common`,
  `triggerhappy`, apt and fstrim timers. The build user is
  locked; there is no login at all.

### Ethernet and link-local

NetworkManager 1.42 (Bookworm) has no "DHCP first, link-local only after a
timeout" mode for `ipv4.method auto`. With `ipv4.link-local=enabled` and the
default DHCP timeout (45 s) the activation fails on a network without a DHCP
server (`ip-config-unavailable`; `ipv4.may-fail` only helps when another IP
family succeeds, and IPv6 is disabled), the connection is torn down and tried
again, and the link-local address never stays. The image therefore gives the
device a fixed link-local address, like the players on an unmanaged switch:

- `tip-ethernet-profile.service` runs `ethernet-profile` at every boot before
  NetworkManager starts and writes the complete keyfile
  `/etc/NetworkManager/system-connections/tip-ethernet.nmconnection` (atomically,
  mode 0600; the root file system is a RAM overlay, so the file is new at every
  boot). Nothing requires the unit: if it fails, the keyfile of the image
  stays (same settings, no fixed address: DHCP only).
- The address is `169.254.A.B/16`, `address1` of `ipv4`. A and B are the first
  two bytes of the SHA-256 of the board's serial number
  (`/sys/firmware/devicetree/base/serial-number`; else `/etc/machine-id`, else the
  MAC address of `eth0`, else a fixed string with a warning), each mapped to
  1..254. The address is the same at every boot, never in 169.254.0.0/24 or
  169.254.255.0/24 (reserved by RFC 3927), and differs between devices except
  for a chance of 1 in 64516; a collision is reported by NetworkManager's
  address conflict detection. The script prints the address and the kind of
  identity it used (not the serial number) to the journal.
- `ipv4.method=auto` keeps the DHCP client: for `auto`, static addresses are added
  to the automatic configuration. `ipv4.dhcp-timeout=2147483647` (infinity)
  means the activation never fails for lack of a server, and a lease is taken
  whenever a server answers; the fixed address stays alongside.
  `ipv4.link-local=disabled` (value 1) because the fixed address replaces the
  random one, so the device has one predictable link-local source address.
  `connection.autoconnect-retries=0` retries forever if an activation fails.
  `ipv4.may-fail=true` stays, but it is not what keeps the connection up.

The settings are those of
[NetworkManager 1.42](https://networkmanager.dev/docs/api/1.42.4/nm-settings-nmcli.html).
The script and the unit are on the allow-list of update bundles
([ADR 0022](../docs/adr/0022-system-files-in-update-bundles.md)); the keyfile
is not (it is written at boot). Tests: `tests/test_image_ethernet_profile.py`.

**UNTESTED (M5):** on a real device, whether NetworkManager 1.42 applies the
fixed address immediately while DHCP is still pending, that the connection
stays up for a long time on a network without a DHCP server, and that a late
DHCP lease is applied next to the fixed address.

### Privileges

The service runs as `tip` (groups `gpio`, `i2c`, `bluetooth`, `systemd-journal`), not as root, with
`NoNewPrivileges=yes` and these capabilities only:

- `CAP_NET_RAW`: `SO_BINDTODEVICE` to bind the receive-only UDP sockets and
  the announcer's broadcast socket to `eth0`. Without it the listener falls
  back to an unbound socket and logs a warning; the announcer still binds to
  the address of `eth0`, so its broadcasts leave there.
- `CAP_NET_BIND_SERVICE`: the web interface listens on port 80 on Wi-Fi
  (`ACCESS_POINT_ADDRESS` is printed without a port). Remove it and change
  `web_port` in `network/firewall.py` if the port ever moves above 1023.

Binding UDP ports 50000 and above needs nothing, and neither does an RFCOMM
connection to the printer. The group `bluetooth` lets `tip` talk to
`bluetoothd` over D-Bus (search for devices, trust one); it grants no
capability and no device node. The group `systemd-journal` lets `tip` read the
system journal: the web interface's log download (Status and System page, for
login users only) runs `journalctl` for the application's units, the boot
checks, NetworkManager and the kernel messages. It is read access only; the
journal is volatile (`Storage=volatile`), so the log of the previous start
would be gone after a reboot; `tip-log-save.service` keeps it (next
paragraph). Nothing else in the
sandbox blocks it: `ProtectSystem=strict` only makes paths read-only, and
`journalctl` needs no network and no capability.

**Log of the previous start.** `tip-log-save.service` (oneshot,
`RemainAfterExit=yes`, enabled, ordered `After=` the journal, `local-fs.target`
and the service, `RequiresMountsFor=/data`) does nothing at boot; its
`ExecStop` runs `save-previous-log` at shutdown, reboot and the boot guard's
reboot, while the journal and `/data` are still there. The script writes the
last 2000 lines of the journal for the units of the download plus 500 kernel
lines to `/data/log/previous-start.txt` (root:tip, 0640, at most 1 MiB, the
oldest lines are dropped; a header names the save time and boot id). It builds
the text in `/run`, remounts `/data` through `privileged-action data-rw`,
writes a temporary file, renames it and always calls `data-ro` afterwards
(file system read-only, mount point writable). So the SD card is written once
per shutdown, never in normal operation. The download of the previous start
serves this file and falls back to `journalctl --boot=-1` only if there is no
file. Not covered: a power cut or a kernel crash without a clean shutdown (no
file is written, and the download then shows the file of an earlier shutdown,
recognisable by the save time in its header), and a service that fails
without a reboot (it restarts by itself, and its messages stay in the current
log). An `OnFailure=` save was left out on purpose: the service restarts
endlessly (`Restart=on-failure`, no start limit), so it would write to the SD
card on every failure.

Three things need more than that, and all three go through **polkit**, not
sudo:

| Need | Mechanism |
| --- | --- |
| `nmcli` (scan, radio, profiles, connect, access point) | polkit rule: user `tip` may use five NetworkManager actions |
| `hwclock --hctosys/--systohc`, remount `/data`, `iw reg set`, host name, reboot | polkit rule: user `tip` may start exactly `tip-action@{rtc-load,rtc-store,data-rw,data-ro,reboot,regdom-XX,hostname-<label>}.service`; `privileged-action` runs the fixed command as root |

Why polkit and not a sudoers rule: `NoNewPrivileges=yes` makes setuid programs
such as `sudo` ineffective, so a sudoers rule would force the service to give up
that hardening for everything it runs. With polkit the service stays fully
unprivileged; the root part is a template unit that accepts five fixed action
names and two with one argument (checked by polkit by regular expression and
again by the script), has a capability bound of `CAP_SYS_ADMIN`, `CAP_SYS_TIME`
and `CAP_NET_ADMIN`, and takes no arguments except the two-letter country and a
host name label (lower case, 1 to 63 characters of `a-z`, `0-9` and `-`, not
starting or ending with `-`; RFC 1123). The script also knows `bluetooth-on`,
which only `tip-bluetooth-on.service` runs at boot; polkit does not let `tip`
start it. The service finds
`hwclock` and `iw` through wrappers first on its `PATH`
(`files/usr/local/lib/track-id-printer/bin`), so `rtc.py` and `manager.py` need
no change: the wrappers accept exactly the calls those modules make and pass
everything else to the real `iw`.

Limits of this design: polkit cannot restrict the NetworkManager actions to one
device, so `tip` could in principle also take Ethernet down; the code only ever
names the Wi-Fi interface and its own access point profile
(`network/manager.py`). Anyone who can run code as `tip` can start the five
actions.

### Known networks and host name

At every start, and whenever the settings change, the service creates one
NetworkManager profile per known network (`tip-wifi-<SSID>`: Wi-Fi interface
only, autoconnect off, WPA-PSK or open) and deletes stale profiles with that
prefix; other profiles, in particular the Ethernet profile and the access point
profile, are never touched (`NmcliWifiManager.sync_known_networks`). NetworkManager's
profiles live in RAM on this image, so they are gone after a reboot and
recreated at the next start.

The host name from the settings is applied at every start and when it changes,
through `tip-action@hostname-<name>.service`: the script validates the label,
runs `hostnamectl set-hostname` and restarts `avahi-daemon` so that the new
`<name>.local` is announced. `/etc` is an overlay in RAM, so the name has to be
applied again after every boot. The service starts this action only with
`--set-host-name`, which the unit passes.

### Web interface

The service itself serves the web interface (waitress on a worker thread) on
port 80, bound only to the address of the Wi-Fi interface: the address the known
network gave `wlan0` while connected as a client, `10.42.0.1` while the access
point is open, nothing otherwise. It stops and rebinds when the Wi-Fi state or
the address changes (the address is polled every 5 s while connected) and never
binds a wildcard or link-local address (`check_bind_host`); the firewall does not
open the port on Ethernet either. `--web-port` changes the port (the firewall
generator's `web_port` must match) and `--no-web` turns the interface off.
Settings saved in it are applied to the running service without a restart; the
list is in the architecture document.

### Software update

The System page accepts a `.tipbundle` (32 MiB at most) when the service runs
with `--updates`. It is verified with the public keys in
`/usr/local/share/track-id-printer/keys` (`--update-keys-dir`; the directory is
on the read-only root; it holds the project's release key `tip-release-1.pem`,
and `image/build.sh` adds the keys from `TIP_UPDATE_KEYS`), and installed
by `update/apply.py` below `/data` (`--update-root`) with `/data` writable only
while it runs. It is refused while any Pro DJ Link device was heard on Ethernet
within the last 60 seconds. After success the service starts
`tip-action@reboot.service` (`systemctl reboot`) two seconds later, and the trial
boot of ADR 0015 follows. The target the device accepts is `cp<python>`
(`cp311` on Bookworm), `manylinux_2_28_<machine>` and `image_api` 1
(`update/target.py`); the release build must produce bundles for it.
The upload is buffered twice by the web server and once more as a file in
`/tmp`, which is RAM on this image; a typical bundle is a few MiB, but the
largest accepted one needs several times its size in memory.

### Writing to /data

`/data` is read-only. The application writes in two steps: it runs
`systemctl start --wait tip-action@data-rw.service`, writes (temporary file,
`fsync`, rename), then runs `systemctl start --wait tip-action@data-ro.service`,
which does `sync` and `mount -o remount,ro /data`. This is the `before_write` /
`after_write` pair of the settings store (`privileged.py`), enabled by `--remount-data`
in the unit; writers nest, so the partition goes read-only again when the last one
is done. A factory reset and the application of an update (see "Software update")
use the same window. The service's mount namespace marks
`/data` as writable (`ReadWritePaths=/data`), so only the remount of the
partition itself changes what it can do. The remount to read-only fails with
`EBUSY` while a file is still open for writing; the caller must have closed it.
The boot guard does the same remount itself (it runs as root) and restores the
previous mode.

## Boot guard

There is exactly one implementation of the trial, health and rollback logic
(ADR 0015): `src/track_id_printer/update/state.py`. `build.sh` copies that file
verbatim to `/usr/local/lib/track-id-printer/tip_update_state.py` on the
read-only root (the file imports nothing from the package;
`tests/test_image_boot_guard.py` checks the copy rule and that property).
`boot-guard.py` is a thin standard-library wrapper that imports the copy from its
own directory, never from `/data`, so a bundle cannot replace it. It adds only
what needs root:

- `boot` (before the application): in a trial, remount `/data` read-write, run
  `guard_boot` (count the boot, or roll back at a counter of 2), restore
  read-only. Outside a trial nothing is written; a stale health flag is removed.
- `watch` (next to the application): poll while a trial runs; when the flag
  appears or the 120 s deadline passes, remount read-write, run `guard_poll`
  (confirm and prune, or roll back) and reboot once after a rollback.

The health flag path matches on all sides: the service is started with
`--health-dir /run/track-id-printer`, `report_healthy` writes
`/run/track-id-printer/healthy`, the guard reads the same file, and
`RuntimeDirectory=track-id-printer` makes the directory writable for `tip`.
If there is no complete previous release, `update/state.py` stops the trial
instead of rolling back; the wrapper adds no state of its own.

## System files from updates

An update bundle of format 2 carries the allow-listed system files of the
image ([ADR 0022](../docs/adr/0022-system-files-in-update-bundles.md)): the
units of the service and the other `tip-*` units with their drop-ins, the
polkit rule, the NetworkManager and dnsmasq configuration, `nftables.conf`,
`/etc/track-id-printer/`, the sysctl file, `privileged-action`,
`save-previous-log`, `ethernet-profile` and the wrappers in `bin/`. Never: the boot guard, the
system files step, the modules next to them, their units, the update keys and
the floor. The allow-list, the modes and
the checks are in `src/track_id_printer/update/system_files.py`; the build
copies that file verbatim to
`/usr/local/lib/track-id-printer/tip_system_files.py`, and `system-files.py`
imports it from there, never from `/data`.

The update stores the files with the release, below
`/data/releases/<version>/system/`, next to `manifest.json` and
`manifest.sig`. At every boot `tip-system-files.service` (no default
dependencies, after `/data` is mounted, before `sysinit.target` and
`nftables.service`) runs `system-files.py apply`:

- It takes the release `current` points to, or `previous` if the boot guard
  is going to roll back at this boot.
- It skips a release older than the image's floor,
  `/usr/local/share/track-id-printer/system-files-floor` (written by
  `scripts/assemble-rootfs.sh`, by default the image's own version,
  `TIP_SYSTEM_FILES_FLOOR` overrides it; not on the allow-list), so an old
  signed release that code running as `tip` puts on `/data` cannot bring its
  system files back. Without a valid floor nothing is installed.
- It verifies `manifest.json` against `manifest.sig` with the keys in
  `/usr/local/share/track-id-printer/keys`, checks every file against the
  manifest and installs them `root:root` with mode 0644 or 0755 into the RAM
  overlay (temporary files first, then renames). The data partition belongs to
  `tip`, so the check is repeated at every boot.
- After a change to a unit file it runs `systemctl daemon-reload` and
  `systemctl start --no-block default.target`; after a change to a sysctl
  file, `systemd-sysctl` with that file.
- The journal shows each installed file (`journalctl -u tip-system-files`).
  A release without system files (the first release of an image, format 1)
  leaves the image's files. Any failure leaves them as well, and the boot goes
  on.

Nothing is written to the read-only root: the files are gone at the next boot
and installed again from the release that is current then, so a rollback
restores the previous release's files. A bundle cannot delete a file (ship an
empty drop-in instead) or enable a unit (start it through `Wants=` of the
service).

`scripts/assemble-rootfs.sh` lists the files a bundle carries from a tree and
fails on a wrong executable bit or a symbolic link; the release workflow
builds the bundle with `track-id-printer-bundle build --system-root` from the
same tree as the image.

## How the image is built

On a Linux host with Docker, git and Python 3.11 or newer:

```sh
image/build.sh                  # pi-gen checkout in build/pi-gen, result in build/pi-gen/deploy
```

pi-gen is taken from the branch `bookworm-arm64` (`PI_GEN_REF` overrides it;
pin a commit for releases). pi-gen's `master` builds Trixie, for which none of
this has been checked. The script copies `pi-gen/stage-tip`, the tree from
`scripts/assemble-rootfs.sh` (`files/`, the generated firewall files, the
vendored update modules) and `config/` into the checkout and runs
`build-docker.sh`. The stage then:

1. installs the packages (`stage-tip/00-packages/00-packages`),
2. copies the file tree, appends `config/config.txt` and `config/fstab`, makes
   `/boot/firmware` read-only and replaces `cmdline.txt`
   (`01-files/00-run.sh`; it fails the build if the fstab edit does not match),
3. creates the user `tip`, purges packages, disables and masks services, enables
   the units and locks the build user (`02-system/00-run-chroot.sh`).

Then add the data partition and, if available, the first release (as root):

```sh
sudo image/scripts/add-data-partition.sh build/pi-gen/deploy/<image>.img [WHEELHOUSE VERSION]
```

`WHEELHOUSE` is a directory with the application and all dependencies as
aarch64 wheels; the script creates the virtual environment at its final place
inside the image (through `qemu-user-static` on a non-ARM host), installs the
wheels with `pip install --no-index --no-deps`, writes `COMPLETE` and points
`current` at it. The pi-gen output must be decompressed first
(`DEPLOY_COMPRESSION=none` or unpack the `.xz`).

The wheelhouse is built with

```sh
image/scripts/build-wheelhouse.sh            # result in build/wheelhouse
```

On a 64-bit ARM host with Python 3.11 pip runs directly; on any other host it
runs in the public container image `python:3.11-slim-bookworm` for
`linux/arm64` (Docker, plus `qemu-user-static` with binfmt support on a non-ARM
host). The dependencies are exactly the versions pinned in
`requirements/device.txt`, verified against their SHA-256 hashes and taken only
as ready-built wheels, so two builds of the same commit contain the same
dependency files; the application wheel is built from the checkout. `gpiozero`
and `lgpio` are left out because the image provides them.
`check-wheelhouse.py` then checks every wheel against the image (CPython 3.11,
`aarch64`, glibc 2.36 at most, nothing that the image provides, exactly one
application wheel) and against the lock file (every pinned version present,
nothing else).

`requirements/device.in` lists the runtime dependencies of `pyproject.toml`
(a test keeps both equal); `requirements/device.txt` is generated from it with
pip-compile under Python 3.11, the command is in its header. Dependabot updates
it like any pip-compile file. The same wheels go into an update bundle
(`track-id-printer-bundle build`).

The workflow `.github/workflows/wheelhouse.yml` builds the wheelhouse on a
GitHub-hosted ARM runner for every change to the application, both natively and
in the container, installs it offline into a fresh environment, runs
`--self-check`, and publishes it as the artifact `wheelhouse-aarch64-cp311`.
Everything needed to build and flash the device is in this repository and in
public sources (pi-gen, PyPI, the container image).

## Flashing

Write the `.img` to a microSD card with Raspberry Pi Imager ("Use custom") or
`dd`, e.g. `sudo dd if=<image>.img of=/dev/<card> bs=4M conv=fsync status=progress`
(check the device name first). There is no first-boot step: the card boots into
the application directly. Updating the operating system means flashing again
(ADR 0015); the application and the allow-listed system files are updated by
bundle (ADR 0022).

## Checks

CI (`.github/workflows/image-config.yml`, not a required check) runs
`shellcheck` on the shell scripts, generates the firewall files, runs
`nft -c -f` on the ruleset (with the same preamble as `/etc/nftables.conf`), and
`systemd-analyze verify` on the units (missing programs and `/data` are expected
on the runner and ignored). The test suite covers the generator
(`tests/test_image_firewall.py`), the decision logic and file handling of the
boot guard (`tests/test_image_boot_guard.py`) and the system files step, its
unit ordering and the allow-list of the assembled tree
(`tests/test_image_system_files.py`).

## Smoke test in a container

`scripts/boot-image-in-container.sh IMAGE.img` (as root) boots the root file
system of a built image in a `systemd-nspawn` container, with the data
partition mounted as on the device (file system read-only, mount point
writable). Drop-ins start the service with `--fake-hardware` (web interface on
127.0.0.1 port 8080, no interface) and replace `nftables.service` with a no-op,
since the container has no netlink access to nftables. The script then runs the
first-time setup and a time-zone change through the real web interface, restarts
the service, checks that the values are in `settings.json` and that `/data` is
read-only again. Before the boot it gives the installed release a drop-in for
the service as a signed system file (with a throw-away key that only the
copy of the image trusts) and checks that `tip-system-files.service`
installed it, `root:root` 0644, before the service started with it. The image is copied first; `--keep` leaves the container
running for inspection. Requires `systemd-container`; on a host that is not
arm64, `qemu-user-static` with the binfmt `F` flag (the boot then takes a few
minutes).

CI runs it in `release.yml` on the arm64 runner after the image is built and
before anything is uploaded to a release.

It covers: the units and their ordering, the sandbox of the service, the
privileged actions, saving settings to `/data`, the web interface and applying
a release's system files at boot, including the reload of systemd. It does
not cover: GPIO and I2C hardware, Wi-Fi and the access point, Bluetooth and the
printer, the firewall rules, the real network and the boot loader. The host name
action, NetworkManager, Bluetooth, the real-time clock and the EEPROM update
fail in the container; that is expected.

## Untested until M5 is run on a device

Everything below is **UNTESTED (M5)**. The files exist and pass the checks
above; none of these behaviours has been observed.

- `add-data-partition.sh` on a non-ARM host (qemu chroot). The pi-gen build
  and the script on an ARM host run in the release workflow; whether the
  resulting `fstab`, `cmdline.txt` and partitions boot is checked on a device.
- That the Raspberry Pi kernel and initramfs honour `overlayroot=tmpfs:recurse=0`
  with `auto_initramfs=1`, that the initramfs gets the overlayroot hooks during
  the build, and that `/data` is mounted normally (not as overlay) afterwards.
- Bluetooth: the controller comes up on `ttyAMA0` (through `pi-bluetooth` or the
  kernel), `tip-bluetooth-on.service` finds it within 10 s and it is powered and
  unblocked before the application starts; no serial console is started on
  `ttyAMA0`. The RFCOMM socket works from inside the unit's sandbox
  (`AF_BLUETOOTH`, `ProtectKernelModules`: the kernel loads `rfcomm` on the
  first socket); `bluetoothctl --timeout 8 scan on`, `devices` and `trust`
  work as `tip` through the group `bluetooth` and print the lines the parser
  in `printer/bluetooth_setup.py` expects; `bluetoothctl show` prints
  `Powered: yes` once the controller is on. Whether the reference printer needs
  the trust at all, whether it shows up in a search while it is idle (the
  renewal after a reboot needs that), and how a search affects a print or a
  probe running at the same time, is checked in M2.
- RTC: the DS3231 appears as `/dev/rtc0` (I2C address 0x68); `tip-rtc-load.service`
  sets the clock; `hwclock --systohc` works through the polkit path.
- Ethernet profile: the fixed link-local address with and without a DHCP
  server, the connection stays up for minutes on a network without one, and a
  late lease is applied (see above); interface name `eth0` (the Pi 4's built-in
  port).
- Wi-Fi: radio off at boot, `iw reg set` through the wrapper, rfkill state before
  the country is set, scan, client connection, access point with
  `ipv4.method shared` and its dnsmasq, mDNS on `wlan0` only.
- Firewall in operation: no forwarding between Wi-Fi and Ethernet while the access
  point is active (NetworkManager adds its own sharing rules; the `forward` drop at
  priority -10 is meant to win), web interface unreachable on Ethernet, data path
  not blocked, and the output drops leave the DHCP client, NFS and the access point's
  DHCP server alone.
- polkit rules: the five NetworkManager actions are sufficient for every `nmcli`
  call in `manager.py` (in particular activating the shared access point), and
  the rule file is loaded for a process outside a login session.
- The unit's sandbox with GPIO access: `DeviceAllow` node
  (`/dev/gpiochip0`), `SystemCallFilter=~@privileged`,
  `lgpio` working directory, `ProtectClock`; `RestrictAddressFamilies` without
  `AF_INET6` (the web server must bind IPv4 only).
- Remounting `/data` read-write from the host namespace while the service runs
  with `ReadWritePaths=/data`. Observed on a device with 0.1.1 and 0.1.2:
  saving failed with "Read-only file system". Two causes, both fixed in 0.1.4
  and checked by booting the image root in a container (systemd, polkit and
  the service sandbox as on the device, no hardware): `mount` merged the `ro`
  of the fstab entry into every remount, so `remount,rw` stayed read-only
  (now `--options-source=disable`); and the service's copy of the mount keeps
  the mount point flag it was created with (now `data-ro` leaves the mount
  point writable and the file system read-only, and runs before every start).
  In 0.1.4 and 0.1.5 `data-ro` ran as `ExecStartPre=+`, which reports success
  but does not reach the system's mount, so the first start after boot kept a
  read-only copy; the container test missed it because it mounted the
  partition with a writable mount point. Now the service pulls in
  `tip-action@data-ro.service`, and the container test mounts `/data`
  read-only as the device does. Not yet run on a device.
- The web interface on the device: waitress binding the client address of `wlan0`
  and `10.42.0.1` (with `CAP_NET_BIND_SERVICE`, IPv4 only), the rebind after a DHCP
  renewal, and reachability from a phone on both networks.
- The boot partition file: pi-gen's export step copies
  `/boot/firmware/track-id-printer.txt` to the FAT partition, the service
  reads it there, and a file saved by common editors on Windows and macOS
  (byte order mark, CRLF line ends) is accepted.
- The privileged actions through polkit: `hostnamectl set-hostname` (and
  `avahi-daemon` announcing the new name after the restart), `systemctl reboot`
  from `tip-action@reboot.service`, `nmcli connection add/delete` for the
  `tip-wifi-` profiles, and the `RestartForceExitStatus=75` restart.
- System files from an update (ADR 0022) on real boots: `tip-system-files.service`
  runs after `/data` is mounted and before `nftables.service` and
  `sysinit.target` without an ordering cycle; a changed unit, drop-in, polkit
  rule, NetworkManager file, firewall file and wrapper take effect in the same
  boot (in particular a `Wants=` added to the service, through the reload and
  the queued `default.target`); the boot takes no noticeably longer; after a
  rollback the previous release's files (or the image's) are in place.
- An update from the web interface end to end: upload, verification with the real
  key, `pip install` into a `--system-site-packages` environment on `/data`,
  `gpiozero` and `lgpio` found from the system packages, reboot and trial boot.
- The boot guard's timing on real boots: 120 s deadline against the real boot
  time, the reboot after a rollback, `mount` and `systemctl reboot` from the unit.

## Open points

- None in the software. Everything marked UNTESTED above is verified when
  milestone M5 is run on a device.

The image deliberately targets Raspberry Pi OS Bookworm (pi-gen branch
`bookworm-arm64`). Trixie is not supported until the Bookworm image has passed
M5; package names (`python3-lgpio`) and the overlay mechanism were only
checked for Bookworm.
