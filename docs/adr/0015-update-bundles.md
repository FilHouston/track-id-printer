# 0015: Software updates as signed bundles applied atomically

- Status: accepted, amended by [0022](0022-system-files-in-update-bundles.md)
  (system files of the image in bundles)
- Date: 2026-12-04

## Context

The root file system is read-only with an overlay
([ADR 0008](0008-read-only-root-and-rtc.md)), so the application cannot be
updated with a package manager or by copying files over the running system.
At the same time:

- The device is unplugged at random moments, also during an update.
- It has no internet access on the DJ network and no display. Updates arrive
  on a USB stick or as an upload in the web interface, which is reachable only
  over Wi-Fi ([ADR 0014](0014-wifi-client-and-timed-access-point.md)).
- A broken update at a gig is worse than no update. The device must always
  boot into a working application, or into the previous one.
- The web interface accepts uploads from a Wi-Fi client. An update is code
  that runs on the device, so it must be authentic, not only intact.
- Invariant 1 applies: an update must never run while a set is running.

Scope: this ADR covers the application and its Python dependencies. The
operating system, kernel, boot configuration and partition layout are part of
the image and are changed by re-flashing it (out of scope here). [ADR 0022](0022-system-files-in-update-bundles.md) adds
an allow-listed set of the image's system files (units, polkit rule,
NetworkManager and firewall configuration, privileged actions) to the bundle
(format 2).

## Decision

### Bundle format

An update is one file, `track-id-printer-<version>.tipbundle`: an
uncompressed tar archive (ustar) with exactly these members, in this order:

| Member | Content |
| --- | --- |
| `manifest.json` | UTF-8 JSON; the signature covers its exact bytes |
| `manifest.sig` | Raw Ed25519 signature (64 bytes) over `manifest.json` |
| `payload/<name>.whl` | The application wheel and every dependency as a wheel, built for the target |

The manifest contains:

- `format`: integer, the bundle format version. Unknown values are rejected.
- `name` and `version`: application name and version (PEP 440).
- `target`: Python tag, platform tag and `image_api`, an integer that the image
  build raises when the application needs something from the image that older
  images do not provide (a system package, a kernel feature). A bundle whose
  target does not match the running device is rejected.
- `key_id`: which of the embedded public keys signed the bundle.
- `files`: a list of `path`, `size` and `sha256` for every payload member.
- `min_version`: the oldest installed version this bundle may replace, for
  updates that change on-disk data in a way older versions cannot read.

The signature covers the manifest and the manifest covers every file by
SHA-256, so one signature protects the whole bundle. The archive is not
compressed (wheels already are), which keeps parsing trivial.

Dependencies are pinned and built for the target (CPython tag, manylinux
aarch64 wheels) by the release build. The device never builds anything, never
contacts a package index and never installs a source distribution.

### Signature

- Algorithm: **Ed25519**: small keys and signatures, no parameters to get
  wrong, deterministic.
- The maintainer signs offline (for GitHub releases:
  `scripts/sign-release.sh`, key id `tip-release-1`, whose public key is
  committed in `image/files/usr/local/share/track-id-printer/keys/`). The private key is never stored in CI; the
  release build produces the unsigned bundle and signing is a separate manual
  step.
- The public key (and a second one for rotation, if needed) is part of the
  image, in a keys directory on the read-only root, selected by `key_id`. A
  key change reaches existing devices through a new image, or through a bundle
  signed with the old key that carries the new key (details when the first
  rotation is needed).
- **Verification uses the OpenSSL command line**:
  `openssl pkeyutl -verify -pubin -inkey <key> -rawin -in manifest.json -sigfile manifest.sig`
  (OpenSSL 3.0 or newer), started without a shell, with a timeout and fixed
  key paths. The image build installs the `openssl` package explicitly. OpenSSL
  is a separate program and, since version 3.0, licensed under Apache-2.0,
  which is compatible with GPL-3.0-or-later (entry in
  [docs/licenses.md](../licenses.md)). The application gains no Python
  dependency for this.

### What is checked before anything is installed

All checks run on the uploaded or copied file in a staging area, before the
installed version is touched:

1. Size limit of the file (default 100 MiB), free space on the data partition
   for the new version, and no players seen on the DJ network recently (see
   "Process").
2. Read only the first two members; reject anything other than `manifest.json`
   and `manifest.sig`, with a size limit on the manifest.
3. Verify the signature. On failure stop; the manifest is not even parsed.
4. Parse the manifest strictly: known `format`, matching `target`, version
   newer than the installed one (a bundle never downgrades; going back is the
   rollback below), `min_version` satisfied.
5. Read the remaining members: only regular files, names exactly as listed in
   `files` (flat `payload/` names, no paths, no links), sizes and SHA-256 as
   listed, no extra members. Anything else rejects the bundle.

### Layout on the data partition

The data partition is the writable partition from ADR 0008. It is mounted
read-only in normal operation and writable only for the short moment of an
update step. It must allow executing files and is sized for settings plus
three versions (current, previous, one being installed).

```text
/data/releases/<version>/venv/        virtual environment with the wheels
/data/releases/<version>/COMPLETE     written and synced last
/data/current  -> releases/<version>  the version that starts at boot
/data/previous -> releases/<version>  the version to roll back to
/data/update-state.json               state machine, see below
```

The service always starts `/data/current/venv/bin/python -m track_id_printer`.
The image contains a tiny, rarely changing boot guard (standard library only,
on the read-only root). Neither the guard nor the state machine can be changed
by a bundle.

### Process

1. **Trigger.** The user starts an update in the web interface, either by
   uploading a bundle or by choosing one found on a USB stick (the stick is
   read, never written). Nothing is applied automatically, and there is no
   update path on the DJ network. An update is refused while Pro DJ Link
   devices were seen on Ethernet within the last 60 seconds, so a set is never
   interrupted; installation runs with low CPU and I/O priority.
2. **Verify** as above.
3. **Install** into a new directory `releases/<version>/`: create the virtual
   environment, install exactly the listed wheels with
   `pip install --no-index --no-deps`, run a self-check
   (`python -m track_id_printer --self-check`: imports, settings load, no
   hardware access), write `COMPLETE`, then `fsync` file and directory. A
   release without `COMPLETE` is ignored and deleted at the next update or
   boot. Virtual environments contain absolute paths, so they are built at
   their final location and never moved.
4. **Switch.** Point `previous` at the old release, then replace `current` by
   a new symlink created beside it and moved over it with `rename(2)` (atomic),
   and `fsync` the directory. At every moment `current` points to a complete
   release. Then write the state `trial` with old and new version and a boot
   counter of 0.
5. **Reboot.** A reboot also covers failures that show up only at boot.
6. **Trial boot.** The guard increments the boot counter. The application
   reports healthy when it has loaded its settings, initialised hardware and
   web interface and run its main loop for 30 seconds without error. It does
   not need players to be present. It signals this by creating a file in
   `/run`; the guard then sets the state to `confirmed` and removes all
   releases except `current` and `previous`.
7. **Rollback.** If healthy is not reported within **N = 120 seconds** after
   boot, the guard switches `current` back to `previous` (same atomic
   replacement), records the reason in the state file and reboots once. If the
   state is `trial` and the counter is already 2 at boot (a crash loop, or
   power loss during the trial), it rolls back before starting the
   application. A rolled-back version is not retried automatically; the status
   page shows the reason.
8. **Manual rollback.** The web interface can switch to `previous` the same
   way for a version that runs but misbehaves, until the next update replaces
   `previous`.

"Never partially applied" follows from three properties: nothing outside
`releases/<version>/` changes until that directory is complete, the switch is
one atomic rename, and every state change is written as temporary file,
`fsync`, rename (as in ADR 0008). Power loss at any point leaves either the old
or the new version in `current`, and the guard resolves a half-finished trial
at the next boot.

### Settings and downgrades

Settings files carry a schema version. A new version reads older schemas, keeps
unknown fields and does not rewrite the settings file until the user saves, so
a rollback can still read it. A migration that older versions cannot read
raises `min_version` in the manifest.

## Consequences

- Updates are authentic and intact, work offline and can be tested without
  hardware: the process runs against a directory tree in tests, with the boot
  guard as a plain function.
- The release process needs an offline signing step. Losing the private key
  means a re-flash for all devices.
- The data partition must hold several versions (a few hundred MB with
  Pillow) and be mounted executable; the image build (M5) has to provide this.
- Bundles are larger than a source update, because all dependency wheels are
  included every time.
- A broken bundle cannot brick the device: guard and image are outside what a
  bundle can change. A bug in the guard itself needs a new image, so it stays
  small and has its own tests. (ADR 0022 lets a bundle replace allow-listed
  system files of the image, never the guard; its limits are listed there.)
- Without Wi-Fi there is no way to confirm a USB update. A button gesture for
  that case is possible later and needs its own decision.
- Rollback restores the application, not the settings; settings written by a
  newer version must stay readable (see above).

## Alternatives considered

- **RAUC or another A/B partition scheme (whole-system images):** the most
  complete answer, including OS updates. It needs two root partitions, boot
  loader integration that Raspberry Pi OS does not provide out of the box, and
  a larger image build and SD card. The OS rarely changes here and can be
  re-flashed, so the effort does not pay off. May be reconsidered if OS updates
  become frequent; the bundle manifest is not in its way.
- **Mender:** same trade-off as RAUC, plus a workflow built around a server and
  network access. Not suitable for an offline device.
- **apt with an own repository:** needs network access and a writable root
  file system, and runs maintainer scripts as root on the device. Contradicts
  ADR 0008.
- **Plain zip with checksums only:** detects corruption, not tampering, while
  the upload endpoint is reachable by every Wi-Fi client. A zip also has more
  parsing pitfalls (paths, links, duplicate names) than a flat tar with a fixed
  member list.
- **Verification with a Python library:** [cryptography](https://cryptography.io/)
  (Apache-2.0 OR BSD-3-Clause) and [PyNaCl](https://pynacl.readthedocs.io/)
  (Apache-2.0, bundles libsodium under ISC) are GPL-compatible and maintained,
  but they are compiled extensions that must be built into the bundle for the
  target, enlarge the image and add attack surface for no gain. Pure-Python
  Ed25519 implementations are poorly maintained and not constant-time.
  Rejected in favour of OpenSSL, which is already part of the system; revisit if
  OpenSSL leaves the image.
- **minisign or signify:** small, auditable, permissively licensed, but one
  more package and key format to ship while OpenSSL does the same job.
- **Checksums first, signatures later:** would ship devices that cannot tell an
  authentic bundle from a forged one. The format carries the signature from
  the start.
- **Installing wheels into the running environment:** impossible on a
  read-only root, and not atomic on the data partition.

## Implementation notes

The prototype (`src/track_id_printer/update/`) follows the decision. Where the
text left a gap or could not be followed literally:

- **Key selection.** The signature must be verified before the manifest is
  parsed, but `key_id` is inside the manifest. The verifier therefore tries
  every key in the keys directory (`<key_id>.pem`, at most eight) and then
  requires that the manifest names the key that verified.
- **Order of the size and space checks.** The free-space check needs the
  sizes from the manifest, so it runs after the signature and manifest
  checks and before the payload is read.
- **State before the switch.** The update writes `previous`, then the state
  `trial` (counter 0), then replaces `current`. A crash in between leaves a
  harmless trial of the old release instead of an untracked new one. Releases
  other than `current` and `previous` are removed right after the switch, so
  at most three exist while an update runs and two afterwards.
- **First installation.** Without a `current` release there is nothing to fall
  back to, so no trial is started; the state is `confirmed`.
- **Guard.** `update/state.py` holds the decision functions and the file
  handling in the standard library only. The guard on the read-only root has
  to carry its own copy (vendored or mirrored), because it must not import
  code from the data partition.
- **Self-check.** `apply` runs `python -m track_id_printer --self-check` by
  default; the option itself is not part of the application yet.
- **Python environment.** A release's virtual environment is created with
  `--system-site-packages` (in `update/apply.py` and in the image script that
  installs the first release). `gpiozero` and `lgpio` come from the Raspberry
  Pi OS packages `python3-gpiozero` and `python3-lgpio` that the image
  installs, and are not part of a bundle; `lgpio` has no aarch64 wheel on PyPI,
  and the system package matches the system Python, which is what the virtual
  environment is based on. The listed wheels are installed with
  `--ignore-installed`, so they win over a system package of the same version.
  The cost is that a bundle depends on these two packages being present in the
  image; if a future version needs a different interface, the manifest's
  `image_api` is raised.

- **Size limit lowered to 32 MiB.** The web server buffers an uploaded request
  body before the application can reject it, and the device has 512 MB RAM
  with `/tmp` in RAM. A complete bundle is about 7 MB, so the default limit is
  32 MiB instead of 100 MiB; the web server's request body limit follows it.
- **Data partition writable during installation.** `/data` stays read-write
  for the whole installation (minutes, not seconds). This does not weaken the
  power-loss guarantee: `current` is switched atomically only after `COMPLETE`
  has been written and synced, and an incomplete release is deleted at the next
  update or boot.
