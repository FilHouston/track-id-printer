# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for reading, building and signing bundles, including malicious archives."""

from __future__ import annotations

import io
import json
import tarfile
from collections.abc import Sequence
from pathlib import Path

import pytest

from conftest import KeyPair
from track_id_printer.update.bundle import (
    BundleError,
    BundleReader,
    SignatureError,
    build_bundle,
    sign_bundle,
    verify_signature,
    verify_with_keys,
)
from track_id_printer.update.commands import CommandResult
from track_id_printer.update.manifest import MAX_MANIFEST_BYTES, Manifest, parse_manifest
from update_builders import TARGET, make_wheel, manifest_document, raw_archive, raw_bundle

WHEEL = "payload/app-1.0-py3-none-any.whl"
FILES = {WHEEL: b"wheel bytes" * 100}


def _read(tmp_path: Path, data: bytes, *, max_bytes: int = 10**6) -> Manifest:
    """Run the full reader (signed part, then payload) over ``data``."""
    path = tmp_path / "x.tipbundle"
    path.write_bytes(data)
    destination = tmp_path / "out"
    destination.mkdir()
    with BundleReader.open(path, max_bytes=max_bytes) as reader:
        manifest_bytes, _ = reader.read_signed_part()
        manifest = parse_manifest(manifest_bytes)
        reader.read_payload(manifest, destination)
    return manifest


def _manifest_bytes(files: dict[str, bytes] = FILES) -> bytes:
    return json.dumps(manifest_document(files)).encode()


def test_well_formed_bundle_is_read_and_payload_written(tmp_path: Path) -> None:
    manifest = _read(tmp_path, raw_bundle(FILES))
    assert manifest.files[0].path == WHEEL
    assert (tmp_path / "out" / "app-1.0-py3-none-any.whl").read_bytes() == FILES[WHEEL]


def test_trailing_zero_padding_is_accepted(tmp_path: Path) -> None:
    _read(tmp_path, raw_bundle(FILES) + bytes(10240))


@pytest.mark.parametrize(
    ("label", "data", "message"),
    [
        (
            "extra member",
            raw_archive(
                [
                    ("manifest.json", _manifest_bytes()),
                    ("manifest.sig", bytes(64)),
                    *FILES.items(),
                    ("payload/extra.whl", b"x"),
                ]
            ),
            "extra member",
        ),
        (
            "wrong order: signature first",
            raw_archive(
                [("manifest.sig", bytes(64)), ("manifest.json", _manifest_bytes()), *FILES.items()]
            ),
            "expected member manifest.json",
        ),
        (
            "wrong order: payload before signature",
            raw_archive(
                [("manifest.json", _manifest_bytes()), *FILES.items(), ("manifest.sig", bytes(64))]
            ),
            "expected member manifest.sig",
        ),
        (
            "missing payload",
            raw_archive([("manifest.json", _manifest_bytes()), ("manifest.sig", bytes(64))]),
            "archive ends before member",
        ),
        (
            "symlink instead of payload",
            raw_archive(
                [("manifest.json", _manifest_bytes()), ("manifest.sig", bytes(64))],
                links={WHEEL: "/etc/passwd"},
            ),
            "not a regular file",
        ),
        (
            "symlink as extra member",
            raw_archive(
                [("manifest.json", _manifest_bytes()), ("manifest.sig", bytes(64)), *FILES.items()],
                links={"payload/link.whl": "x"},
            ),
            "not a regular file",
        ),
        (
            "path traversal as first member",
            raw_archive([("../manifest.json", _manifest_bytes()), ("manifest.sig", bytes(64))]),
            "expected member manifest.json",
        ),
        (
            "absolute path as payload",
            raw_archive(
                [
                    ("manifest.json", _manifest_bytes({"payload/x.whl": b"x"})),
                    ("manifest.sig", bytes(64)),
                    ("/payload/x.whl", b"x"),
                ]
            ),
            "expected member payload/x.whl",
        ),
        (
            "oversize manifest",
            raw_archive(
                [("manifest.json", b" " * (MAX_MANIFEST_BYTES + 1)), ("manifest.sig", bytes(64))]
            ),
            "invalid size",
        ),
        (
            "signature of wrong length",
            raw_archive([("manifest.json", _manifest_bytes()), ("manifest.sig", bytes(63))]),
            "invalid size",
        ),
        (
            "payload larger than listed",
            raw_bundle({WHEEL: FILES[WHEEL] + b"!"}, manifest=manifest_document(FILES)),
            "invalid size",
        ),
        (
            "hash mismatch",
            raw_bundle({WHEEL: b"X" * len(FILES[WHEEL])}, manifest=manifest_document(FILES)),
            "SHA-256 mismatch",
        ),
        ("garbage", b"\x01" * 2048, "ustar"),
        ("empty", b"", "truncated"),
        ("truncated payload", raw_bundle(FILES)[:1700], "truncated"),
        (
            "data after end marker",
            raw_bundle(FILES) + b"trailing",
            "after its end marker",
        ),
    ],
)
def test_malicious_archives_are_rejected(
    tmp_path: Path, label: str, data: bytes, message: str
) -> None:
    with pytest.raises(BundleError, match=message):
        _read(tmp_path, data)


def _tar(format_: int, name: str = "manifest.json", data: bytes = b"{}") -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=format_) as archive:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (_tar(tarfile.GNU_FORMAT), "ustar"),
        (_tar(tarfile.PAX_FORMAT, name="manifest.jsön"), "regular file"),
        (_tar(tarfile.GNU_FORMAT, name="manifest.json" + "x" * 120), "ustar"),
    ],
)
def test_only_plain_ustar_is_accepted(tmp_path: Path, data: bytes, message: str) -> None:
    with pytest.raises(BundleError, match=message):
        _read(tmp_path, data)


def test_corrupt_header_checksum_is_rejected(tmp_path: Path) -> None:
    data = bytearray(raw_bundle(FILES))
    data[0] ^= 0x01  # first name byte; the stored checksum no longer matches
    with pytest.raises(BundleError, match="checksum"):
        _read(tmp_path, bytes(data))


def test_oversize_bundle_is_rejected_before_reading(tmp_path: Path) -> None:
    with pytest.raises(BundleError, match="larger than"):
        _read(tmp_path, raw_bundle(FILES), max_bytes=1000)


def test_bundle_must_be_a_regular_file(tmp_path: Path) -> None:
    with pytest.raises(BundleError, match="regular file"), BundleReader.open(Path("/dev/null")):
        pass


# --- Build, sign, verify -----------------------------------------------------------------------


def _build(tmp_path: Path, key_id: str = "test", version: str = "1.0") -> Path:
    wheels = tmp_path / "wheels"
    wheels.mkdir(exist_ok=True)
    out = tmp_path / f"track-id-printer-{version}.tipbundle"
    build_bundle(
        [make_wheel(wheels, "tinypkg", version), make_wheel(wheels, "another", "2.0")],
        version,
        TARGET,
        key_id,
        out,
    )
    return out


def test_build_produces_a_readable_unsigned_bundle(tmp_path: Path) -> None:
    bundle = _build(tmp_path)
    with BundleReader.open(bundle) as reader:
        manifest_bytes, signature = reader.read_signed_part()
        manifest = parse_manifest(manifest_bytes)
        reader.read_payload(manifest, None)
    assert signature == bytes(64)
    assert [item.name for item in manifest.files] == sorted(item.name for item in manifest.files)
    assert manifest.target == TARGET


def test_long_wheel_name_with_several_platform_tags_round_trips(tmp_path: Path) -> None:
    # Real wheels such as MarkupSafe carry several platform tags; the member
    # name "payload/<wheel>" no longer fits the 100-byte ustar name field.
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    long_name = (
        "markupsafe-3.0.4-cp311-cp311-manylinux2014_aarch64."
        "manylinux_2_17_aarch64.manylinux_2_28_aarch64.whl"
    )
    wheel = make_wheel(wheels).rename(wheels / long_name)
    out = tmp_path / "long.tipbundle"
    build_bundle([wheel], "1.0", TARGET, "test", out)
    destination = tmp_path / "staging"
    destination.mkdir()
    with BundleReader.open(out) as reader:
        manifest_bytes, _ = reader.read_signed_part()
        manifest = parse_manifest(manifest_bytes)
        reader.read_payload(manifest, destination)
    assert (destination / long_name).read_bytes() == wheel.read_bytes()


def test_build_is_reproducible(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert _build(tmp_path / "a").read_bytes() == _build(tmp_path / "b").read_bytes()


def test_build_rejects_bad_input(tmp_path: Path) -> None:
    wheel = make_wheel(tmp_path)
    out = tmp_path / "x.tipbundle"
    with pytest.raises(BundleError):
        build_bundle([], "1.0", TARGET, "test", out)
    with pytest.raises(BundleError, match="key id"):
        build_bundle([wheel], "1.0", TARGET, "../k", out)
    with pytest.raises(BundleError, match="wheel file name"):
        build_bundle([tmp_path / "a.txt"], "1.0", TARGET, "test", out)
    assert not out.exists()


def test_sign_and_verify_round_trip(tmp_path: Path, signing_keys: KeyPair) -> None:
    bundle = _build(tmp_path)
    sign_bundle(bundle, signing_keys.private)
    with BundleReader.open(bundle) as reader:
        manifest_bytes, signature = reader.read_signed_part()
        assert signature != bytes(64)
        key_id = verify_with_keys(manifest_bytes, signature, signing_keys.keys_dir)
        reader.read_payload(parse_manifest(manifest_bytes), None)
    assert key_id == "test"


def test_signature_does_not_verify_after_tampering(tmp_path: Path, signing_keys: KeyPair) -> None:
    bundle = _build(tmp_path)
    sign_bundle(bundle, signing_keys.private)
    with BundleReader.open(bundle) as reader:
        manifest_bytes, signature = reader.read_signed_part()
    public = signing_keys.keys_dir / "test.pem"
    verify_signature(manifest_bytes, signature, public)
    with pytest.raises(SignatureError):
        verify_signature(manifest_bytes + b" ", signature, public)
    flipped = bytes([signature[0] ^ 1]) + signature[1:]
    with pytest.raises(SignatureError):
        verify_signature(manifest_bytes, flipped, public)
    with pytest.raises(SignatureError, match="length"):
        verify_signature(manifest_bytes, signature[:-1], public)


def test_signature_of_another_key_is_rejected(
    tmp_path: Path, signing_keys: KeyPair, other_keys: KeyPair
) -> None:
    bundle = _build(tmp_path)
    sign_bundle(bundle, other_keys.private)
    with BundleReader.open(bundle) as reader:
        manifest_bytes, signature = reader.read_signed_part()
    with pytest.raises(SignatureError, match="no installed key"):
        verify_with_keys(manifest_bytes, signature, signing_keys.keys_dir)
    assert verify_with_keys(manifest_bytes, signature, other_keys.keys_dir) == "other"


def test_empty_keys_directory_verifies_nothing(tmp_path: Path) -> None:
    with pytest.raises(SignatureError):
        verify_with_keys(b"{}", bytes(64), tmp_path)


def test_openssl_is_started_as_documented_without_shell(tmp_path: Path) -> None:
    calls: list[tuple[Sequence[str], float]] = []

    def runner(args: Sequence[str], timeout_s: float) -> CommandResult:
        calls.append((args, timeout_s))
        return CommandResult(0, stdout="Signature Verified Successfully\n")

    key = tmp_path / "k.pem"
    verify_signature(b"manifest", bytes(64), key, runner=runner)
    args, timeout = calls[0]
    assert args[:6] == ["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(key)]
    assert "-rawin" in args
    assert "-sigfile" in args
    assert 0 < timeout <= 60


@pytest.mark.parametrize(
    "result",
    [
        CommandResult(1, stdout="Signature Verification Failure\n"),
        CommandResult(0, stdout="something else\n"),
        CommandResult(-1, stderr="openssl timed out"),
    ],
)
def test_runner_failures_count_as_bad_signature(tmp_path: Path, result: CommandResult) -> None:
    with pytest.raises(SignatureError):
        verify_signature(b"m", bytes(64), tmp_path / "k.pem", runner=lambda _a, _t: result)
