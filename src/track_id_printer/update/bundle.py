# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reading, building and signing ``.tipbundle`` files (ADR 0015, ADR 0022).

A bundle is an uncompressed ustar archive with the members ``manifest.json``,
``manifest.sig``, then ``payload/<name>.whl`` in the order of the manifest's
``files`` and, in format 2, ``system/<target path>`` in the order of its
``system`` list, nothing else. The reader is a small ustar parser of its own instead of
:mod:`tarfile`: it accepts exactly this shape (regular files only, plain
ustar headers, no long names, no links, no extensions) and streams every
payload file through SHA-256 without holding it in memory.

Signatures use the OpenSSL command line (Ed25519, ``pkeyutl -rawin``), started
without a shell through an injectable runner.
"""

from __future__ import annotations

import hashlib
import os
import stat
import tarfile
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final

from track_id_printer.update.commands import CommandRunner, run_command
from track_id_printer.update.manifest import (
    FORMAT_VERSION,
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_MANIFEST_BYTES,
    PAYLOAD_PREFIX,
    SYSTEM_FORMAT_VERSION,
    FileEntry,
    Manifest,
    Target,
    Version,
    is_valid_key_id,
    is_valid_name,
    is_valid_payload_name,
    parse_manifest,
)
from track_id_printer.update.system_files import (
    SYSTEM_DIR,
    SystemFilesError,
    collect_system_files,
)

BUNDLE_SUFFIX: Final = ".tipbundle"
MAX_BUNDLE_BYTES: Final = 32 * 1024 * 1024
"""Upper size limit of a bundle.

The web server buffers an upload before the application sees it, with ``/tmp``
in RAM; a complete bundle (application and dependency wheels) is about 7 MB.
The limit was set for 512 MB RAM and is kept for the Raspberry Pi 4 (ADR 0018).
"""
SIGNATURE_BYTES: Final = 64
MAX_PUBLIC_KEYS: Final = 8
"""At most this many keys in the keys directory are tried."""
OPENSSL_TIMEOUT_S: Final = 20.0
APPLICATION_NAME: Final = "track-id-printer"

MANIFEST_MEMBER: Final = "manifest.json"
SIGNATURE_MEMBER: Final = "manifest.sig"

_BLOCK: Final = 512
_CHUNK: Final = 64 * 1024
_ZERO_BLOCK: Final = bytes(_BLOCK)
_VERIFIED: Final = "Signature Verified Successfully"


class BundleError(ValueError):
    """The bundle file is malformed, forged or violates a limit."""


class SignatureError(BundleError):
    """The signature is missing, malformed or does not verify."""


# --- Reading ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Header:
    name: str
    size: int


def _field(field: bytes, what: str) -> str:
    """Decode a NUL-terminated ASCII header field; raise :class:`BundleError`."""
    raw, _, rest = field.partition(b"\0")
    if any(rest):
        raise BundleError(f"archive member {what} is malformed")
    try:
        return raw.decode("ascii")
    except UnicodeDecodeError as error:
        raise BundleError(f"archive member {what} is not ASCII") from error


def _octal(field: bytes, what: str) -> int:
    text = field.rstrip(b"\0 ")
    if not text or any(byte not in b"01234567" for byte in text):
        raise BundleError(f"invalid {what} in archive header")
    return int(text, 8)


class BundleReader:
    """Streams the members of one bundle in the fixed order of the format."""

    def __init__(self, handle: BinaryIO, total_size: int) -> None:
        """Wrap an open file of ``total_size`` bytes (already checked against the limit)."""
        self._handle = handle
        self._remaining = total_size

    @classmethod
    @contextmanager
    def open(cls, path: Path, *, max_bytes: int = MAX_BUNDLE_BYTES) -> Iterator[BundleReader]:
        """Open ``path``; refuses files above ``max_bytes`` or that are not regular files."""
        with path.open("rb") as handle:
            status = os.fstat(handle.fileno())
            if not stat.S_ISREG(status.st_mode):
                raise BundleError("bundle is not a regular file")
            if status.st_size > max_bytes:
                raise BundleError(f"bundle is larger than {max_bytes} bytes")
            yield cls(handle, status.st_size)

    def _read(self, count: int) -> bytes:
        data = self._handle.read(count)
        if len(data) != count:
            raise BundleError("archive is truncated")
        self._remaining -= count
        return data

    def _header(self) -> _Header | None:
        block = self._read(_BLOCK)
        if block == _ZERO_BLOCK:
            return None
        if block[257:265] != b"ustar\x0000":
            raise BundleError("archive member is not a plain ustar entry")
        stored = _octal(block[148:156], "checksum")
        if stored != sum(block[:148]) + 8 * 32 + sum(block[156:]):
            raise BundleError("archive header checksum mismatch")
        if block[156:157] not in (b"0", b"\0"):
            raise BundleError("archive member is not a regular file")
        if any(block[157:257]):
            raise BundleError("archive member has a link target")
        # ustar stores names longer than 100 bytes split at a slash: the part
        # before it in the prefix field. Long wheel names (several platform
        # tags) end up there as "payload" + "<wheel>".
        name = _field(block[:100], "name")
        prefix = _field(block[345:500], "path prefix")
        if prefix:
            name = f"{prefix}/{name}"
        return _Header(name, _octal(block[124:136], "size"))

    def _expect(self, name: str, *, max_size: int, exact: int | None = None) -> _Header:
        header = self._header()
        if header is None:
            raise BundleError(f"archive ends before member {name}")
        if header.name != name:
            raise BundleError(f"expected member {name}, found {header.name!r}")
        limit = exact if exact is not None else max_size
        if header.size > limit or (exact is not None and header.size != exact):
            raise BundleError(f"member {name} has an invalid size")
        if header.size > self._remaining:
            raise BundleError("archive is truncated")
        return header

    def _padding(self, size: int) -> None:
        pad = -size % _BLOCK
        if pad and any(self._read(pad)):
            raise BundleError("archive padding is not zero")

    def read_signed_part(self) -> tuple[bytes, bytes]:
        """Read exactly the first two members and return manifest bytes and signature."""
        header = self._expect(MANIFEST_MEMBER, max_size=MAX_MANIFEST_BYTES)
        manifest = self._read(header.size)
        self._padding(header.size)
        header = self._expect(SIGNATURE_MEMBER, max_size=SIGNATURE_BYTES, exact=SIGNATURE_BYTES)
        signature = self._read(header.size)
        self._padding(header.size)
        return manifest, signature

    def read_payload(self, manifest: Manifest, destination: Path | None) -> None:
        """Read the remaining members, check them against ``manifest`` and end of archive.

        Wheels are written to ``destination`` (which must exist) under their flat
        names, system files below ``destination/system/`` under their target
        paths (allow-listed by the manifest parser); with ``None`` they are only
        hashed.
        """
        for entry in manifest.files:
            header = self._expect(entry.path, max_size=entry.size, exact=entry.size)
            sink = None if destination is None else destination / entry.name
            self._copy(header, entry.path, entry.sha256, sink)
            self._padding(header.size)
        for item in manifest.system:
            header = self._expect(item.member, max_size=item.size, exact=item.size)
            sink = None
            if destination is not None:
                sink = destination / SYSTEM_DIR / item.relative
                sink.parent.mkdir(parents=True, exist_ok=True)
            self._copy(header, item.member, item.sha256, sink)
            self._padding(header.size)
        if self._header() is not None:
            raise BundleError("archive contains an extra member")
        if self._header() is not None:
            raise BundleError("archive end marker is incomplete")
        while self._remaining:
            if any(self._read(min(_CHUNK, self._remaining))):
                raise BundleError("archive has data after its end marker")

    def _copy(self, header: _Header, name: str, sha256: str, target: Path | None) -> None:
        digest = hashlib.sha256()
        sink = None if target is None else target.open("xb")
        try:
            left = header.size
            while left:
                chunk = self._read(min(_CHUNK, left))
                digest.update(chunk)
                if sink is not None:
                    sink.write(chunk)
                left -= len(chunk)
        finally:
            if sink is not None:
                sink.close()
        if digest.hexdigest() != sha256:
            raise BundleError(f"SHA-256 mismatch for {name}")


# --- Signatures ------------------------------------------------------------------------------


def _openssl(runner: CommandRunner, args: Sequence[str], what: str) -> str:
    result = runner(["openssl", *args], OPENSSL_TIMEOUT_S)
    if result.returncode != 0:
        raise SignatureError(f"{what} failed: {result.tail()}")
    return result.stdout


def sign_manifest(manifest_bytes: bytes, private_key: Path, *, runner: CommandRunner) -> bytes:
    """Sign ``manifest_bytes`` with an Ed25519 private key (PEM) and return 64 bytes."""
    with tempfile.TemporaryDirectory(prefix="tipbundle-") as scratch:
        message = Path(scratch) / MANIFEST_MEMBER
        signature = Path(scratch) / SIGNATURE_MEMBER
        message.write_bytes(manifest_bytes)
        _openssl(
            runner,
            [
                "pkeyutl", "-sign", "-inkey", str(private_key),
                "-rawin", "-in", str(message), "-out", str(signature),
            ],
            "signing",
        )  # fmt: skip
        data = signature.read_bytes()
    if len(data) != SIGNATURE_BYTES:
        raise SignatureError(f"signature has {len(data)} bytes, expected {SIGNATURE_BYTES}")
    return data


def verify_signature(
    manifest_bytes: bytes,
    signature: bytes,
    public_key: Path,
    *,
    runner: CommandRunner = run_command,
) -> None:
    """Verify with ``openssl pkeyutl -verify -pubin ... -rawin``; raise :class:`SignatureError`."""
    if len(signature) != SIGNATURE_BYTES:
        raise SignatureError("signature has the wrong length")
    with tempfile.TemporaryDirectory(prefix="tipbundle-") as scratch:
        message = Path(scratch) / MANIFEST_MEMBER
        sigfile = Path(scratch) / SIGNATURE_MEMBER
        message.write_bytes(manifest_bytes)
        sigfile.write_bytes(signature)
        output = _openssl(
            runner,
            [
                "pkeyutl", "-verify", "-pubin", "-inkey", str(public_key),
                "-rawin", "-in", str(message), "-sigfile", str(sigfile),
            ],
            "signature verification",
        )  # fmt: skip
    if _VERIFIED not in output:
        raise SignatureError("signature verification did not confirm the signature")


def verify_with_keys(
    manifest_bytes: bytes,
    signature: bytes,
    keys_dir: Path,
    *,
    runner: CommandRunner = run_command,
) -> str:
    """Verify against every ``<key_id>.pem`` in ``keys_dir`` and return the matching key id.

    The key id is inside the manifest, which must not be parsed before the
    signature is verified, so every installed key is tried. The caller then
    checks that the manifest names the key that verified.
    """
    keys = sorted(path for path in keys_dir.glob("*.pem") if path.is_file())[:MAX_PUBLIC_KEYS]
    for key in keys:
        if not is_valid_key_id(key.stem):
            continue
        try:
            verify_signature(manifest_bytes, signature, key, runner=runner)
        except SignatureError:
            continue
        return key.stem
    raise SignatureError("no installed key verifies the signature")


# --- Building --------------------------------------------------------------------------------


def _write_archive(
    out: Path,
    manifest_bytes: bytes,
    signature: bytes,
    payload: Sequence[Path],
    system: Sequence[tuple[str, Path]] = (),
) -> None:
    """Write the archive atomically with reproducible headers.

    ``system`` lists the system file members as archive name and source file.
    """
    temp = out.with_name(f".{out.name}.tmp")
    try:
        with tarfile.open(temp, "w", format=tarfile.USTAR_FORMAT) as archive:
            members = [
                (MANIFEST_MEMBER, manifest_bytes),
                (SIGNATURE_MEMBER, signature),
            ]
            for name, data in members:
                _add_member(archive, name, len(data), _BytesSource(data))
            sources = [(PAYLOAD_PREFIX + path.name, path) for path in payload]
            for member, path in [*sources, *system]:
                with path.open("rb") as handle:
                    size = os.fstat(handle.fileno()).st_size
                    _add_member(archive, member, size, handle)
        temp.replace(out)
    finally:
        temp.unlink(missing_ok=True)


class _BytesSource:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._offset = 0

    def read(self, count: int = -1) -> bytes:
        end = len(self._data) if count < 0 else self._offset + count
        chunk = self._data[self._offset : end]
        self._offset += len(chunk)
        return chunk


def _add_member(archive: tarfile.TarFile, name: str, size: int, source: object) -> None:
    info = tarfile.TarInfo(name)
    info.size = size
    info.mode = 0o644
    info.mtime = 0
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    archive.addfile(info, source)  # type: ignore[arg-type]


def _hash_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def build_bundle(
    wheels: Sequence[Path],
    version: str,
    target: Target,
    key_id: str,
    out: Path,
    *,
    name: str = APPLICATION_NAME,
    min_version: str = "0",
    system_root: Path | None = None,
) -> Manifest:
    """Build the unsigned bundle ``out`` from wheel files (the release tooling calls this).

    The signature member holds 64 zero bytes as a placeholder until
    :func:`sign_bundle` replaces it. Payload files are sorted by name so the
    result is reproducible. With ``system_root`` (the assembled image tree)
    the bundle has format 2 and carries the tree's allow-listed system files
    (ADR 0022); without it, format 1.
    """
    if not wheels or len(wheels) > MAX_FILES:
        raise BundleError(f"a bundle needs 1 to {MAX_FILES} wheels")
    if not is_valid_key_id(key_id) or not is_valid_name(name):
        raise BundleError("invalid key id or application name")
    ordered = sorted(wheels, key=lambda path: path.name)
    entries = []
    for path in ordered:
        if not is_valid_payload_name(path.name):
            raise BundleError(f"not a usable wheel file name: {path.name!r}")
        size, sha256 = _hash_file(path)
        if not 0 < size <= MAX_FILE_BYTES:
            raise BundleError(f"{path.name} has an unusable size")
        entries.append(FileEntry(PAYLOAD_PREFIX + path.name, size, sha256))
    if len({entry.path for entry in entries}) != len(entries):
        raise BundleError("two wheels have the same file name")
    system = []
    if system_root is not None:
        try:
            system = collect_system_files(system_root)
        except (SystemFilesError, OSError) as error:
            raise BundleError(f"system files: {error}") from error
    manifest = Manifest(
        format=FORMAT_VERSION if system_root is None else SYSTEM_FORMAT_VERSION,
        name=name,
        version=Version.parse(version),
        target=target,
        key_id=key_id,
        files=tuple(entries),
        min_version=Version.parse(min_version),
        system=tuple(entry for entry, _ in system),
    )
    manifest_bytes = manifest.to_json()
    parse_manifest(manifest_bytes)  # never write what the reader would refuse
    members = [(entry.member, source) for entry, source in system]
    _write_archive(out, manifest_bytes, bytes(SIGNATURE_BYTES), ordered, members)
    return manifest


def sign_bundle(
    bundle: Path,
    private_key: Path,
    *,
    runner: CommandRunner = run_command,
    max_bytes: int = MAX_BUNDLE_BYTES,
) -> Manifest:
    """Replace the signature of ``bundle`` in place; the payload is verified first."""
    with BundleReader.open(bundle, max_bytes=max_bytes) as reader:
        manifest_bytes, _ = reader.read_signed_part()
        manifest = parse_manifest(manifest_bytes)
        with tempfile.TemporaryDirectory(prefix="tipbundle-") as scratch:
            payload_dir = Path(scratch)
            reader.read_payload(manifest, payload_dir)
            signature = sign_manifest(manifest_bytes, private_key, runner=runner)
            payload = [payload_dir / entry.name for entry in manifest.files]
            system = [
                (item.member, payload_dir / SYSTEM_DIR / item.relative) for item in manifest.system
            ]
            _write_archive(bundle, manifest_bytes, signature, payload, system)
    return manifest
