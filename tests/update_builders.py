# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Builders for update tests: tiny wheels, raw (also malicious) archives, a fake runner."""

from __future__ import annotations

import hashlib
import io
import json
import signal
import tarfile
import zipfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import FrameType

from track_id_printer.update.bundle import build_bundle, sign_bundle
from track_id_printer.update.commands import CommandResult, CommandRunner, run_command
from track_id_printer.update.manifest import Target

TARGET = Target("cp312", "manylinux_2_28_aarch64", 1)


def make_wheel(directory: Path, name: str = "tinypkg", version: str = "1.0") -> Path:
    """Write a minimal pure-Python wheel that pip can install."""
    dist_info = f"{name}-{version}.dist-info"
    files = {
        f"{name}/__init__.py": f'VERSION = "{version}"\n'.encode(),
        f"{dist_info}/METADATA": (
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n".encode()
        ),
        f"{dist_info}/WHEEL": (
            b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        ),
    }
    record = "".join(f"{path},,\n" for path in files) + f"{dist_info}/RECORD,,\n"
    files[f"{dist_info}/RECORD"] = record.encode()
    path = directory / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for member, data in files.items():
            archive.writestr(member, data)
    return path


def manifest_document(
    files: dict[str, bytes], *, version: str = "1.0", key_id: str = "test", **overrides: object
) -> dict[str, object]:
    """Return a valid manifest document for ``files`` (path to content)."""
    document: dict[str, object] = {
        "format": 1,
        "name": "track-id-printer",
        "version": version,
        "target": {
            "python_tag": TARGET.python_tag,
            "platform_tag": TARGET.platform_tag,
            "image_api": TARGET.image_api,
        },
        "key_id": key_id,
        "files": [
            {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for path, data in files.items()
        ],
        "min_version": "0",
    }
    document.update(overrides)
    return document


@contextmanager
def within(seconds: int = 5) -> Iterator[None]:
    """Fail instead of hanging if the block blocks (for example on a FIFO) longer than this."""

    def expire(signum: int, frame: FrameType | None) -> None:
        raise TimeoutError(f"blocked for more than {seconds} s")

    previous = signal.signal(signal.SIGALRM, expire)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def system_entry(path: str, data: bytes, mode: str = "0644") -> dict[str, object]:
    """Return a manifest entry of the ``system`` list (format 2) for ``data``."""
    return {
        "path": path,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "mode": mode,
    }


def raw_archive(
    members: Sequence[tuple[str, bytes]],
    *,
    links: dict[str, str] | None = None,
    pad_to: int | None = None,
) -> bytes:
    """Write a ustar archive with exactly the given members (and optional symlinks)."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            archive.addfile(info)
    return buffer.getvalue()


def raw_bundle(
    files: dict[str, bytes],
    *,
    signature: bytes = bytes(64),
    manifest: dict[str, object] | None = None,
) -> bytes:
    """Write a well-formed bundle; ``manifest`` overrides the generated document."""
    document = manifest if manifest is not None else manifest_document(files)
    manifest_bytes = json.dumps(document).encode()
    return raw_archive(
        [("manifest.json", manifest_bytes), ("manifest.sig", signature), *files.items()]
    )


class FakeRunner:
    """Runs OpenSSL for real; fakes venv creation, pip and the self-check (fast tests).

    ``fail_on`` names a step (``venv``, ``pip``, ``check``) that returns an error.
    """

    def __init__(self, *, fail_on: str | None = None, real: CommandRunner = run_command) -> None:
        self.fail_on = fail_on
        self.calls: list[list[str]] = []
        self._real = real

    def __call__(self, args: Sequence[str], timeout_s: float) -> CommandResult:
        command = list(args)
        self.calls.append(command)
        if "openssl" in command:
            return self._real(command, timeout_s)
        step = "venv" if "venv" in command else "pip" if "pip" in command else "check"
        if step == self.fail_on:
            return CommandResult(1, stderr=f"{step} exploded")
        if step == "venv":
            interpreter = Path(command[-1]) / "bin" / "python"
            interpreter.parent.mkdir(parents=True)
            interpreter.write_text("fake")
        return CommandResult(0)


def signed_bundle(
    directory: Path,
    private_key: Path,
    version: str,
    *,
    key_id: str = "test",
    target: Target = TARGET,
    min_version: str = "0",
    name: str = "track-id-printer",
    system_root: Path | None = None,
) -> Path:
    """Build and sign a bundle containing one tiny wheel (and the system files of a tree)."""
    wheels = directory / f"wheels-{version}"
    wheels.mkdir(parents=True, exist_ok=True)
    out = directory / f"track-id-printer-{version}.tipbundle"
    build_bundle(
        [make_wheel(wheels, "tinypkg", version)],
        version,
        target,
        key_id,
        out,
        name=name,
        min_version=min_version,
        system_root=system_root,
    )
    sign_bundle(out, private_key)
    return out
