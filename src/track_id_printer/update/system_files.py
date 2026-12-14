# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""System files of the image carried by update bundles (ADR 0022).

A bundle of format 2 carries, besides the wheels, those files of the image
that are on the allow-list below: the service's units and drop-ins, the polkit
rule, the NetworkManager and firewall configuration, the privileged-action
script and its wrappers, the scripts that keep the log of the previous
start and write the Ethernet profile. An update stores them with the release
on the data partition. At every boot, before the firewall, polkit, NetworkManager and the
service start, the image's ``system-files.py`` verifies the release's signed
manifest again and copies the files of the current release over the image's
files in the RAM overlay of the root file system. A rollback restores the
previous release's files because the next boot applies the files of whatever
release is current then.

One allow-list, used in three places:

- the bundle builder (:func:`collect_system_files`),
- the manifest parser, and with it the installation of a bundle
  (:func:`parse_system_entries`),
- the boot step on the read-only root (:func:`load_release_files`,
  :func:`install_files`).

The boot step runs as root and must not import code from the data partition,
so the image build copies this file verbatim to
``/usr/local/lib/track-id-printer/tip_system_files.py``. It therefore uses the
standard library only and imports nothing from this package. The boot guard,
this module, the boot step and the update keys are never on the allow-list: a
bundle cannot replace what recovers from a bad bundle.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

SYSTEM_DIR: Final = "system"
"""Directory of the system files in the archive and in a release directory."""
MANIFEST_FILE: Final = "manifest.json"
SIGNATURE_FILE: Final = "manifest.sig"

MAX_SYSTEM_FILES: Final = 64
MAX_SYSTEM_FILE_BYTES: Final = 256 * 1024
MAX_PATH_CHARS: Final = 200
MAX_MANIFEST_BYTES: Final = 64 * 1024
SIGNATURE_BYTES: Final = 64
MAX_PUBLIC_KEYS: Final = 8
OPENSSL_TIMEOUT_S: Final = 20.0

FILE_MODE: Final = 0o644
EXEC_MODE: Final = 0o755
SYSTEMD_UNIT_DIR: Final = "/etc/systemd/system/"
SYSCTL_DIR: Final = "/etc/sysctl.d/"

_NAME: Final = r"[a-z0-9][a-z0-9._-]{0,63}"
_UNIT: Final = r"(?:track-id-printer|tip-[a-z0-9]+(?:-[a-z0-9]+)*)(?:@[a-z0-9-]{0,64})?\.service"
_RULES: Final[tuple[tuple[re.Pattern[str], int], ...]] = (
    (re.compile(rf"/etc/systemd/system/{_UNIT}"), FILE_MODE),
    (re.compile(rf"/etc/systemd/system/{_UNIT}\.d/{_NAME}\.conf"), FILE_MODE),
    (re.compile(r"/etc/polkit-1/rules\.d/[0-9]{2}-track-id-printer\.rules"), FILE_MODE),
    (re.compile(r"/etc/NetworkManager/conf\.d/[0-9]{2}-track-id-printer\.conf"), FILE_MODE),
    (
        re.compile(r"/etc/NetworkManager/dnsmasq-shared\.d/[0-9]{2}-track-id-printer\.conf"),
        FILE_MODE,
    ),
    (re.compile(r"/etc/nftables\.conf"), FILE_MODE),
    (re.compile(rf"/etc/track-id-printer/{_NAME}"), FILE_MODE),
    (re.compile(r"/etc/sysctl\.d/[0-9]{2}-track-id-printer\.conf"), FILE_MODE),
    (re.compile(r"/usr/local/lib/track-id-printer/privileged-action"), EXEC_MODE),
    (re.compile(r"/usr/local/lib/track-id-printer/save-previous-log"), EXEC_MODE),
    (re.compile(r"/usr/local/lib/track-id-printer/ethernet-profile"), EXEC_MODE),
    (re.compile(r"/usr/local/lib/track-id-printer/bin/[a-z0-9][a-z0-9-]{0,63}"), EXEC_MODE),
)
"""Target paths a bundle may carry, and the mode each gets."""

PROTECTED_UNIT_PREFIXES: Final = ("tip-boot-guard", "tip-system-files")
"""Units (and their drop-ins) of the boot guard and of the boot step itself: never replaced."""

VERSION_PATTERN: Final = re.compile(
    r"(?P<release>\d{1,9}(?:\.\d{1,9}){0,7})"
    r"(?:(?P<pre_kind>a|b|rc)(?P<pre_number>\d{1,9}))?"
    r"(?:\.post(?P<post>\d{1,9}))?"
    r"(?:\.dev(?P<dev>\d{1,9}))?"
)
"""The subset of PEP 440 that release versions use (see ``manifest.Version``)."""
VersionKey = tuple[tuple[int, ...], tuple[int, int], int, int]

_PRE_RANK: Final = {"a": 0, "b": 1, "rc": 2}
_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_KEY_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
_MODES: Final = {"0644": FILE_MODE, "0755": EXEC_MODE}
_VERIFIED: Final = "Signature Verified Successfully"


class SystemFilesError(ValueError):
    """A system file, its manifest entry or its signature violates the rules."""


# --- Versions --------------------------------------------------------------------------------


def version_key(text: object) -> VersionKey | None:
    """Return a key that orders versions as PEP 440 does, or ``None`` if ``text`` is not one.

    The single implementation of the version order: ``manifest.Version`` uses
    it, and the boot step compares a release with the image's floor with it.
    """
    match = VERSION_PATTERN.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        return None
    release = tuple(int(part) for part in match["release"].split("."))
    while len(release) > 1 and release[-1] == 0:
        release = release[:-1]
    if match["pre_kind"] is not None:
        pre = (_PRE_RANK[match["pre_kind"]], int(match["pre_number"]))
    elif match["post"] is None and match["dev"] is not None:
        pre = (-1, 0)  # a dev release of a final sorts before its pre-releases
    else:
        pre = (3, 0)  # final releases sort after pre-releases
    post = -1 if match["post"] is None else int(match["post"])
    dev = 1 << 62 if match["dev"] is None else int(match["dev"])
    return (release, pre, post, dev)


def is_at_least(version: str, floor: str) -> bool:
    """Tell whether ``version`` is ``floor`` or newer; ``False`` if either is not a version."""
    version_order, floor_order = version_key(version), version_key(floor)
    return version_order is not None and floor_order is not None and version_order >= floor_order


# --- Allow-list ------------------------------------------------------------------------------


def _is_clean(path: str) -> bool:
    """Absolute, ASCII, bounded, no empty, ``.`` or ``..`` component."""
    if len(path) > MAX_PATH_CHARS or not path.isascii() or not path.startswith("/"):
        return False
    return all(part not in ("", ".", "..") for part in path[1:].split("/"))


def _is_protected(path: str) -> bool:
    if not path.startswith(SYSTEMD_UNIT_DIR):
        return False
    unit = path.removeprefix(SYSTEMD_UNIT_DIR).split("/")[0]
    return unit.startswith(PROTECTED_UNIT_PREFIXES)


def allowed_mode(path: object) -> int | None:
    """Return the mode for an allow-listed absolute target ``path``, else ``None``."""
    if not isinstance(path, str) or not _is_clean(path) or _is_protected(path):
        return None
    for pattern, mode in _RULES:
        if pattern.fullmatch(path):
            return mode
    return None


@dataclass(frozen=True, slots=True)
class SystemFile:
    """One system file: absolute target path, size, SHA-256 and mode."""

    path: str
    size: int
    sha256: str
    mode: int

    def __post_init__(self) -> None:
        """Enforce the allow-list, the mode it prescribes and the limits."""
        mode = allowed_mode(self.path)
        if mode is None:
            raise SystemFilesError(f"{self.path!r} is not an allowed system file")
        if self.mode != mode:
            raise SystemFilesError(f"{self.path} must have mode {mode:04o}, not {self.mode:04o}")
        if isinstance(self.size, bool) or not 0 <= self.size <= MAX_SYSTEM_FILE_BYTES:
            raise SystemFilesError(f"{self.path} has an invalid size")
        if not _SHA256.fullmatch(self.sha256):
            raise SystemFilesError(f"{self.path} has an invalid sha256")

    @property
    def relative(self) -> str:
        """The target path without the leading slash."""
        return self.path.removeprefix("/")

    @property
    def member(self) -> str:
        """Name of the archive member: ``system/<relative path>``."""
        return f"{SYSTEM_DIR}/{self.relative}"

    def to_json(self) -> dict[str, object]:
        """Return the manifest entry."""
        return {
            "path": self.path,
            "size": self.size,
            "sha256": self.sha256,
            "mode": f"{self.mode:04o}",
        }


def parse_system_entries(raw: object) -> tuple[SystemFile, ...]:
    """Parse the ``system`` list of a manifest strictly or raise :class:`SystemFilesError`."""
    if not isinstance(raw, list) or len(raw) > MAX_SYSTEM_FILES:
        raise SystemFilesError(f"system must be a list of at most {MAX_SYSTEM_FILES} entries")
    entries = []
    for index, item in enumerate(raw):
        where = f"system[{index}]"
        if not isinstance(item, dict) or set(item) != {"path", "size", "sha256", "mode"}:
            raise SystemFilesError(f"{where} must have exactly path, size, sha256 and mode")
        size, mode = item["size"], item["mode"]
        if isinstance(size, bool) or not isinstance(size, int):
            raise SystemFilesError(f"{where}.size must be an integer")
        if not isinstance(mode, str) or mode not in _MODES:
            raise SystemFilesError(f'{where}.mode must be "0644" or "0755"')
        if not isinstance(item["path"], str) or not isinstance(item["sha256"], str):
            raise SystemFilesError(f"{where}.path and sha256 must be strings")
        entries.append(SystemFile(item["path"], size, item["sha256"], _MODES[mode]))
    if len({entry.path for entry in entries}) != len(entries):
        raise SystemFilesError("system contains a path twice")
    return tuple(entries)


# --- Build side ------------------------------------------------------------------------------


def collect_system_files(root: Path) -> list[tuple[SystemFile, Path]]:
    """Return the allow-listed files below ``root`` (an image tree), sorted by target path.

    Files that are not on the allow-list are skipped. A symbolic link anywhere
    in the tree, an allow-listed path that is not a regular file, an executable
    bit that does not match the prescribed mode or a file above the size limit
    fails the build.
    """
    found: list[tuple[SystemFile, Path]] = []
    for directory, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted([*dirnames, *filenames]):
            source = Path(directory) / name
            status = source.lstat()
            target = "/" + source.relative_to(root).as_posix()
            if stat.S_ISLNK(status.st_mode):
                raise SystemFilesError(f"{target} is a symbolic link; the tree must have none")
            mode = allowed_mode(target)
            if mode is None or stat.S_ISDIR(status.st_mode):
                continue
            if not stat.S_ISREG(status.st_mode):
                raise SystemFilesError(f"{target} is not a regular file")
            if bool(status.st_mode & stat.S_IXUSR) != (mode == EXEC_MODE):
                raise SystemFilesError(
                    f"{target}: executable bit does not match the prescribed mode {mode:04o}"
                )
            data = source.read_bytes()
            if len(data) > MAX_SYSTEM_FILE_BYTES:
                raise SystemFilesError(f"{target} is larger than {MAX_SYSTEM_FILE_BYTES} bytes")
            entry = SystemFile(target, len(data), hashlib.sha256(data).hexdigest(), mode)
            found.append((entry, source))
    if not found:
        raise SystemFilesError(f"no allow-listed system files below {root}")
    if len(found) > MAX_SYSTEM_FILES:
        raise SystemFilesError(f"more than {MAX_SYSTEM_FILES} system files below {root}")
    return sorted(found, key=lambda item: item[0].path)


# --- Boot side: verify a release's files -----------------------------------------------------

Verifier = Callable[[bytes, bytes], str]
"""Verifies manifest bytes and signature; returns the key id that verified or raises."""


def openssl_verifier(
    keys_dir: Path,
    *,
    openssl: str = "/usr/bin/openssl",
    scratch_dir: Path | None = None,
    timeout_s: float = OPENSSL_TIMEOUT_S,
) -> Verifier:
    """Return a verifier that tries every ``<key_id>.pem`` in ``keys_dir`` with OpenSSL.

    Same command as the installation (ADR 0015): ``openssl pkeyutl -verify
    -pubin -inkey <key> -rawin``, without a shell. The bytes are written to a
    private temporary directory first, so what is verified is exactly what is
    parsed afterwards.
    """

    def verify(manifest: bytes, signature: bytes) -> str:
        keys = sorted(path for path in keys_dir.glob("*.pem") if path.is_file())
        with tempfile.TemporaryDirectory(prefix="tip-system-files-", dir=scratch_dir) as scratch:
            message = Path(scratch) / MANIFEST_FILE
            sigfile = Path(scratch) / SIGNATURE_FILE
            message.write_bytes(manifest)
            sigfile.write_bytes(signature)
            for key in keys[:MAX_PUBLIC_KEYS]:
                if not _KEY_ID.fullmatch(key.stem):
                    continue
                args = [
                    openssl, "pkeyutl", "-verify", "-pubin", "-inkey", str(key),
                    "-rawin", "-in", str(message), "-sigfile", str(sigfile),
                ]  # fmt: skip
                try:
                    result = subprocess.run(  # noqa: S603  # fixed arguments, no shell
                        args, capture_output=True, text=True, timeout=timeout_s, check=False
                    )
                except (OSError, subprocess.TimeoutExpired):
                    continue
                if result.returncode == 0 and _VERIFIED in result.stdout:
                    return key.stem
        raise SystemFilesError("no installed key verifies the release manifest")

    return verify


def _read_file(path: Path, limit: int) -> bytes | None:
    """Read a regular file (not through a symbolic link) of at most ``limit`` bytes.

    ``O_NONBLOCK``: the data partition belongs to ``tip``, and opening a FIFO
    placed there would otherwise block the boot until the unit's timeout. With
    it the open returns at once and the type check refuses the FIFO.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise SystemFilesError(f"cannot open {path}: {error}") from error
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise SystemFilesError(f"{path} is not a regular file")
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise SystemFilesError(f"{path} is larger than {limit} bytes")
    return data


def load_release_files(
    release: Path, version: str, verify: Verifier
) -> tuple[tuple[SystemFile, bytes], ...] | None:
    """Verify and read the system files of the release directory ``release``.

    Returns ``None`` if the release carries none: no signed manifest (the
    first release of an image, or one installed by an older version) or a
    manifest of format 1. Otherwise the signature is verified before the
    manifest is parsed, the manifest must name ``version`` and the key that
    verified, and every file must match its entry. All content is read into
    memory, so what is installed is exactly what was checked.
    """
    manifest = _read_file(release / MANIFEST_FILE, MAX_MANIFEST_BYTES)
    signature = _read_file(release / SIGNATURE_FILE, SIGNATURE_BYTES)
    if manifest is None or signature is None:
        return None
    if len(signature) != SIGNATURE_BYTES:
        raise SystemFilesError("release signature has the wrong length")
    key_id = verify(manifest, signature)
    try:
        document: Any = json.loads(manifest.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise SystemFilesError(f"release manifest is not valid JSON: {error}") from error
    if not isinstance(document, dict):
        raise SystemFilesError("release manifest must be an object")
    format_version = document.get("format")
    if format_version == 1:
        return None
    if format_version != 2:
        raise SystemFilesError(f"unsupported manifest format {format_version!r}")
    if document.get("version") != version:
        raise SystemFilesError(f"manifest is for {document.get('version')!r}, not {version!r}")
    if document.get("key_id") != key_id:
        raise SystemFilesError(f"manifest names a key other than {key_id!r}, which signed it")
    files = []
    for entry in parse_system_entries(document.get("system")):
        data = _read_file(release / SYSTEM_DIR / entry.relative, entry.size)
        if data is None:
            raise SystemFilesError(f"{entry.path} is missing in the release")
        if len(data) != entry.size or hashlib.sha256(data).hexdigest() != entry.sha256:
            raise SystemFilesError(f"{entry.path} in the release does not match its manifest")
        files.append((entry, data))
    return tuple(files)


# --- Boot side: install into the root file system --------------------------------------------


def _ensure_directory(root: Path, directory: Path, owner: tuple[int, int] | None) -> None:
    """Create missing directories from ``root`` down to ``directory``; refuse links."""
    current = root
    for part in directory.relative_to(root).parts:
        current = current / part
        try:
            status = current.lstat()
        except FileNotFoundError:
            current.mkdir(mode=0o755)
            current.chmod(0o755)
            if owner is not None:
                os.chown(current, *owner)
            continue
        if not stat.S_ISDIR(status.st_mode):
            raise SystemFilesError(f"{current} is not a directory")


def _unchanged(path: Path, data: bytes, mode: int, owner: tuple[int, int] | None) -> bool:
    try:
        status = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISDIR(status.st_mode):
        raise SystemFilesError(f"{path} is a directory")
    if not stat.S_ISREG(status.st_mode) or stat.S_IMODE(status.st_mode) != mode:
        return False
    if owner is not None and (status.st_uid, status.st_gid) != owner:
        return False
    return status.st_size == len(data) and path.read_bytes() == data


def install_files(
    files: Sequence[tuple[SystemFile, bytes]],
    target_root: Path,
    *,
    owner: tuple[int, int] | None = (0, 0),
) -> tuple[str, ...]:
    """Install ``files`` below ``target_root`` and return the target paths that changed.

    All new files are written first, as temporary files beside their targets
    with the prescribed mode and owner; only then are they renamed over the
    targets. A failure while writing leaves every target untouched. A target
    that is a symbolic link is replaced, never followed; a directory on the
    way that is a link is refused. ``owner`` is ``None`` in tests (no root).
    """
    prepared: list[tuple[Path, Path, str]] = []
    try:
        for entry, data in files:
            if allowed_mode(entry.path) != entry.mode:
                raise SystemFilesError(f"{entry.path} is not an allowed system file")
            target = target_root / entry.relative
            _ensure_directory(target_root, target.parent, owner)
            if _unchanged(target, data, entry.mode, owner):
                continue
            fd, temp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
            temp = Path(temp_name)
            prepared.append((temp, target, entry.path))
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                os.fchmod(handle.fileno(), entry.mode)
                if owner is not None:
                    os.fchown(handle.fileno(), *owner)
        for temp, target, _ in prepared:
            temp.replace(target)
    except BaseException:
        for temp, _, _ in prepared:
            temp.unlink(missing_ok=True)
        raise
    return tuple(path for _, _, path in prepared)


# --- Command line (image build) --------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """List the allow-listed files of an image tree; fails on a violation (image build)."""
    parser = argparse.ArgumentParser(
        description="List the system files an update bundle carries from an image tree."
    )
    parser.add_argument("command", choices=("list",))
    parser.add_argument("root", type=Path, help="the assembled image tree")
    args = parser.parse_args(argv)
    try:
        for entry, _ in collect_system_files(args.root):
            print(f"{entry.mode:04o} {entry.path}")
    except (SystemFilesError, OSError) as error:
        print(f"system files: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
