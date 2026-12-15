# 0022: System files of the image in update bundles

- Status: accepted (amends [0015](0015-update-bundles.md))
- Date: 2026-12-14

## Context

An update bundle (ADR 0015) replaces only the application on the data
partition. A handful of files that belong to the application but live on the
read-only root file system ([ADR 0008](0008-read-only-root-and-rtc.md)) can
only be changed by flashing a new image:

- the systemd units of the service, `tip-action@.service` and the other
  `tip-*` units, and their drop-ins,
- the polkit rule, the `privileged-action` script and the wrappers in
  `/usr/local/lib/track-id-printer/bin`,
- the NetworkManager and dnsmasq configuration of the access point,
- the firewall ruleset and its sysctl file.

Most fixes found while testing on a device so far were in exactly these files
(the `/data` remount, the clock action). Flashing means taking the card out,
losing the settings unless they were exported, and it does not work for a
device that is somewhere else.

The root file system stays read-only underneath: it is an overlay
(`overlayroot=tmpfs`) whose writable upper layer is in RAM and is gone at
the next boot. Any change made at runtime has to be made again at every boot.
The data partition belongs to the service user `tip`, which can remount it
read-write through a privileged action, so anything stored there can be
changed by code running as `tip`.

## Decision

### What a bundle may carry

A bundle may carry system files of the image, but only those on a fixed
allow-list. Each path has a prescribed mode; owner is always `root:root`.

| Target path | Mode |
| --- | --- |
| `/etc/systemd/system/track-id-printer.service`, `/etc/systemd/system/tip-<name>[@<instance>].service` | 0644 |
| `/etc/systemd/system/<one of these units>.d/<name>.conf` | 0644 |
| `/etc/polkit-1/rules.d/NN-track-id-printer.rules` | 0644 |
| `/etc/NetworkManager/conf.d/NN-track-id-printer.conf` | 0644 |
| `/etc/NetworkManager/dnsmasq-shared.d/NN-track-id-printer.conf` | 0644 |
| `/etc/nftables.conf`, `/etc/track-id-printer/<name>` | 0644 |
| `/etc/sysctl.d/NN-track-id-printer.conf` | 0644 |
| `/usr/local/lib/track-id-printer/privileged-action`, `/usr/local/lib/track-id-printer/save-previous-log`, `/usr/local/lib/track-id-printer/ethernet-profile`, `/usr/local/lib/track-id-printer/bin/<name>` | 0755 |

Names are lower-case letters, digits, `.`, `_` and `-`; paths are absolute,
ASCII, without empty, `.` or `..` components; regular files only, at most
256 KiB each and 64 in total.

Never on the list, whatever their name: the boot guard (`boot-guard.py`,
`tip_update_state.py`, `tip-boot-guard.service`,
`tip-boot-guard-watch.service` and drop-ins for them), the step that applies
system files (`system-files.py`, `tip_system_files.py`,
`tip-system-files.service` and its drop-ins), the update keys and the floor
(see "Floor"). These are what recovers from a bad bundle. A guard shipped in
a bundle would have to roll back its own failure, and if it were used only
after its trial, it would first run untested in the trial of the next update.
Fixes to them still need a new image; the guard is small and rarely changes
(ADR 0015).

This keeps the recovery mechanism itself out of reach; it does not make a
signed release harmless. A signed bundle can still ship units, drop-ins or a
`privileged-action` that interfere with the guard (for example a unit that
conflicts with `tip-boot-guard-watch.service` or reboots early) or with
`tip-action@`. The allow-list and the checks at boot protect against code
running as `tip`, which cannot bring in unsigned files, not against a bad
release signed with the release key. That is covered only by reviewing and
testing releases (smoke test, device test before publishing).

The allow-list is one module, `src/track_id_printer/update/system_files.py`,
and it is enforced three times: when the bundle is built (files are taken
from the assembled image tree, symbolic links and a wrong executable bit fail
the build), when a bundle is installed (the manifest parser refuses any other
path or mode), and at every boot (the same parser, plus the checks below).

### Bundle format 2

The manifest of format 2 adds the key `system`: a list of `path` (the
absolute target path), `size`, `sha256` and `mode` (`"0644"` or `"0755"`).
The archive carries the files as members `system/<path without the leading
slash>` after the wheels, in the order of the list. The signature covers the
manifest and the manifest covers every file by SHA-256, as for the wheels.

Format 1 (wheels only) stays valid. `track-id-printer-bundle build` writes
format 2 when it gets `--system-root` (the assembled image tree), format 1
otherwise. The release workflow always passes it.

### Installation

The update keeps, next to the virtual environment in
`/data/releases/<version>/`, the manifest, its signature (`manifest.sig`,
new) and, for format 2, the files below `system/`, all before `COMPLETE` is
written. Nothing else changes in the process of ADR 0015.

### Applying at boot

`tip-system-files.service` (`DefaultDependencies=no`,
`RequiresMountsFor=/data`, `Before=sysinit.target nftables.service`,
`WantedBy=sysinit.target`) runs `system-files.py apply` from the read-only
root at every boot:

1. **Which release.** `current`, unless the boot guard is going to roll back
   at this boot (a trial whose boot counter is used up): then `previous`, so
   that the application that starts gets its own files. The step computes the
   guard's own decision function (`decide_boot`) and writes nothing.
2. **Floor.** A release older than the image's floor gets no system files;
   the image's own stay, and the journal says why (see "Floor").
3. **Verify again.** `manifest.json` is checked against `manifest.sig` with the
   keys on the read-only root (OpenSSL, as at installation) before it is
   parsed. The manifest must name that release's version and the key that
   verified it. Every file is read, not through a symbolic link, into memory
   and compared with size and SHA-256; what is installed is exactly what was
   checked. Files are opened with `O_NONBLOCK`, so a FIFO that `tip` puts in
   place of a file is refused at once instead of blocking the boot until the
   unit's timeout; the boot guard's state file is read the same way. A
   release without a signed manifest or with format 1 carries no system
   files: the image's own files stay.
4. **Install.** All files are written first, as temporary files beside their
   targets with the prescribed mode and owner; then each is renamed over its
   target. Files that are already identical are left alone. A target that is
   a symbolic link is replaced, not followed; a directory on the way that is
   a link is refused. Any failure before the renames leaves the image's files.
   The renames themselves are not atomic across files: a failure in the
   middle of them (in practice only an I/O error of the RAM overlay) leaves a
   mix of new and image files until the next boot. The step then fails, and
   if the mix keeps the service from reporting healthy, the trial boot rolls
   back.
5. **Take effect.** Everything with default dependencies (polkit,
   NetworkManager, the boot guard, the service, the other `tip-*` units)
   starts after `sysinit.target` and reads the new files. `nftables.service`
   is ordered explicitly. If a unit file changed, the step runs `systemctl
   daemon-reload` and queues `default.target` again: jobs queued before the
   reload keep the dependencies they had, so this is what makes a new `Wants=`
   take effect in the same boot. If a sysctl file changed, the step applies
   it with `systemd-sysctl`, so the unit needs no ordering against
   `systemd-sysctl.service` (which could create an ordering cycle with the
   mount of `/data`).

Nothing requires the unit. If it fails, or `/data` is missing, the image's
own files stay and the boot goes on.

**Why verify at every boot.** The data partition belongs to `tip`. Without a
second check, anyone who can run code as `tip` (a bug in the web interface)
could put a unit file into a release directory and have root install it at
the next boot. With the check, `tip` can only choose among system files that
the release key signed.

### Floor

The signature alone does not stop a downgrade: every old signed bundle is
public, and `tip` can unpack one into `/data/releases/<old version>/` and
point `current` at it (`min_version` is only checked when a bundle is
installed). Root would then install that release's old, possibly vulnerable
`privileged-action`, polkit rule or wrappers at the next boot.

The image therefore carries a floor:
`/usr/local/share/track-id-printer/system-files-floor`, the oldest release
version whose system files it accepts. `image/scripts/assemble-rootfs.sh`
writes it; it is the image's own version unless `TIP_SYSTEM_FILES_FLOOR` sets
another. The file is not on the allow-list, so no bundle can lower it. A
release below the floor, and every release if the file is missing or
invalid, gets no system files; the image's own stay (they are at least as new
as the floor). The version the floor is compared with is the one the signed
manifest names, which must equal the release directory's name.

Versions are compared with the same PEP 440 subset as everywhere else in the
update code (`system_files.version_key`, which `manifest.Version` uses too).

### Rollback

The system files are part of the release. A rollback, by the guard at boot,
by the guard after the 120 s deadline (followed by its reboot) or manually
(ADR 0015, step 8),
points `current` at the previous release, and the next boot applies that
release's files; a release without system files, or below the floor, gets
the image's. The trial
boot of ADR 0015 therefore covers the system files as well: a file that keeps
the service from starting or from reporting healthy (a broken unit, a
firewall ruleset that does not load, a wrong `ExecStart`) is rolled back like
broken application code.

### What a bundle cannot do

- **Remove a file.** The step only adds and replaces. To switch a drop-in
  off, a bundle ships it empty or with comments only.
- **Enable or disable a unit.** No `.wants` links are created. A new unit is
  started through `Wants=` in a unit that is already enabled (the service).
- **Change anything else in the image:** the operating system, packages,
  kernel, boot configuration, `cmdline.txt`, `fstab`, avahi, journald, the
  Ethernet profile. These still need a new image.

### Compatibility

A device can only install a format 2 bundle if its installed application
understands format 2, and it can only apply the system files if its image has
the boot step. Devices with a pre-release build before 0.1.9 need one flash of an
image with this change; after that, both come with every update.

The allow-list is part of the installed application (for installing) and of
the image (at boot), and both are frozen at the version that built them. A
newer bundle that carries a path an older allow-list does not know is refused
as a whole by an older application. If the application already understands
the new path but the image's step does not, the release is installed but its
system files fail the check at every boot: the step stays fail-closed, the
image's own files stay, and the application runs with them. Widening the
allow-list therefore only works for devices whose image has the wider list;
a change that depends on a new path needs a new image, or has to stay
usable without that file.

### Build

`image/scripts/assemble-rootfs.sh` assembles the tree that the image build
copies into the image: `image/files`, the generated firewall files, the
vendored update modules and the floor. The release workflow builds the bundle from the same
tree, so a release's bundle carries exactly the image's files, and the
container smoke test, which boots that image, has run them. The script lists
the allow-listed files of the tree and fails the build if one of them breaks
the rules. The smoke test also gives the installed release a signed drop-in
(signed with a key that only the test's copy of the image trusts) and checks
that the service started with it.

## Consequences

- Fixes to the service's units, the polkit rule, the privileged actions, the
  wrappers, the NetworkManager and firewall configuration reach a device as a
  normal update, with the same signature, atomic switch and rollback as the
  application.
- The root file system is never made writable in normal operation; the files
  live in the RAM overlay and are applied again at every boot.
- Every boot runs one more Python process and one OpenSSL verification before
  `sysinit.target` (well under a second on a Raspberry Pi 4).
- The trial boot only catches what keeps the application from reporting
  healthy. A system file that breaks, for example, the Wi-Fi access point or
  polkit while the application's main loop runs would be confirmed, and
  without a web interface there is no manual rollback: the card has to be
  flashed. Releases are therefore tested on a device before they are published
  (CONTRIBUTING), and their files have passed the container smoke test as part
  of the image.
- Code running as `tip` can switch `current` to another release at or above
  the floor and thereby choose an older signed set of system files (as it can
  choose the application version). It cannot bring in unsigned files, nor
  any below the floor.
- A security fix to a system file that must never be downgraded to the
  vulnerable version needs the floor raised above the vulnerable releases,
  and the floor is part of the image: such a fix needs a new image. Until a
  device is flashed with it, releases between its old floor and the fix stay
  selectable by code running as `tip`.
- A unit that breaks the boot before the boot guard runs (for example one
  that reboots the device early) could still loop. Units come only from
  signed releases that have passed the smoke test; the allow-list keeps them
  to the application's own.
- Reloading systemd during early boot and queueing `default.target` again
  are only checked in the container smoke test so far; they have to be
  confirmed on a device.
- Devices with a pre-release build before 0.1.9 need one more flash.

## Alternatives considered

- **Bind-mounting each file over the image's file** instead of copying:
  needs an existing file to mount over (new drop-ins would need placeholders
  in the image), one mount per file, and the mounts are harder to inspect.
  The overlay is in RAM anyway, so copying has the same "gone at reboot"
  property with less machinery.
- **Applying the files in the initramfs**, before systemd loads any unit:
  no reload would be needed and new dependencies would work naturally. But
  the initramfs has no Python, would need its own mount of `/data` and its
  own OpenSSL, interacts with the overlayroot hook, is not covered by the
  container smoke test, and a failure there can stop the boot entirely.
- **A systemd generator:** runs before units are loaded, but before `/data`
  is mounted; it would have to mount the partition itself.
- **Writing into the read-only lower layer** (remounting the root file
  system read-write for an update): persistent changes on the root file
  system contradict ADR 0008, are not protected against power loss and are
  not undone by a rollback.
- **Verifying only at installation and trusting the files at boot:** turns
  write access to `/data` as `tip` into root access at the next boot.
- **Packing the system files into a wheel**, so that format 1 and devices
  with a pre-release build accept the bundle: those devices keep no signature with the
  release, so the boot step could not verify the files, and they have no boot
  step anyway.
- **Letting a bundle replace the boot guard** (with or without a trial for
  it): see "What a bundle may carry".
