# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the maintainer command line tool."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import KeyPair
from track_id_printer.update.cli import main
from update_builders import make_wheel


def test_build_sign_verify_inspect(
    tmp_path: Path, signing_keys: KeyPair, other_keys: KeyPair, capsys: pytest.CaptureFixture[str]
) -> None:
    wheel = make_wheel(tmp_path)
    bundle = tmp_path / "x.tipbundle"
    build = [
        "build", str(wheel), "--version", "1.0", "--python-tag", "cp312",
        "--platform-tag", "manylinux_2_28_aarch64", "--image-api", "1",
        "--key-id", "test", "--out", str(bundle),
    ]  # fmt: skip
    assert main(build) == 0
    verify = ["verify", str(bundle), "--keys-dir", str(signing_keys.keys_dir)]
    assert main(verify) == 1  # still unsigned
    assert main(["sign", str(bundle), "--key", str(signing_keys.private)]) == 0
    assert main(verify) == 0
    assert main(["verify", str(bundle), "--keys-dir", str(other_keys.keys_dir)]) == 1
    capsys.readouterr()
    assert main(["inspect", str(bundle)]) == 0
    output = capsys.readouterr().out
    assert "version:     1.0" in output
    assert "image_api=1" in output


def test_errors_exit_nonzero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", str(tmp_path / "missing.tipbundle")]) == 1
    assert "error:" in capsys.readouterr().err


def test_build_with_system_root_and_inspect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wheel = make_wheel(tmp_path)
    tree = tmp_path / "rootfs"
    action = tree / "usr/local/lib/track-id-printer/privileged-action"
    action.parent.mkdir(parents=True)
    action.write_bytes(b"#!/bin/sh\n")
    action.chmod(0o755)
    bundle = tmp_path / "x.tipbundle"
    build = [
        "build", str(wheel), "--version", "1.0", "--python-tag", "cp312",
        "--platform-tag", "manylinux_2_28_aarch64", "--image-api", "1",
        "--key-id", "test", "--out", str(bundle), "--system-root", str(tree),
    ]  # fmt: skip
    assert main(build) == 0
    assert "1 system files" in capsys.readouterr().out
    assert main(["inspect", str(bundle)]) == 0
    output = capsys.readouterr().out
    assert "format:      2" in output
    assert "  0755 /usr/local/lib/track-id-printer/privileged-action  10 bytes" in output
