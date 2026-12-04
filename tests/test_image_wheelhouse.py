# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for image/scripts/check-wheelhouse.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from image_scripts import IMAGE_DIR, load_script

check = load_script(IMAGE_DIR / "scripts" / "check-wheelhouse.py", "check_wheelhouse")

APP = "track_id_printer-0.1.0-py3-none-any.whl"


@pytest.mark.parametrize(
    "filename",
    [
        APP,
        "flask-3.1.0-py3-none-any.whl",
        "six-1.17.0-py2.py3-none-any.whl",
        "pillow-11.0.0-cp311-cp311-manylinux_2_28_aarch64.whl",
        "markupsafe-3.0.2-cp311-cp311-manylinux_2_17_aarch64.manylinux2014_aarch64.whl",
        "cryptography-44.0.0-cp39-abi3-manylinux_2_34_aarch64.whl",
        "example-1.0-1-cp311-cp311-manylinux_2_36_aarch64.whl",
    ],
)
def test_fitting_wheels(filename: str) -> None:
    assert check.wheel_problem(filename) is None


@pytest.mark.parametrize(
    ("filename", "reason"),
    [
        ("pillow-11.0.0-cp313-cp313-manylinux_2_28_aarch64.whl", "no tag fits"),
        ("pillow-11.0.0-cp311-cp311-manylinux_2_28_x86_64.whl", "no tag fits"),
        ("pillow-11.0.0-cp311-cp311-musllinux_1_2_aarch64.whl", "no tag fits"),
        ("pillow-11.0.0-cp311-cp311-linux_aarch64.whl", "no tag fits"),
        ("example-1.0-cp311-cp311-manylinux_2_39_aarch64.whl", "no tag fits"),
        ("example-1.0-cp312-abi3-manylinux_2_28_aarch64.whl", "no tag fits"),
        ("gpiozero-2.0.1-py3-none-any.whl", "comes from the image"),
        ("lgpio-0.2.2.0-cp311-cp311-manylinux_2_34_aarch64.whl", "comes from the image"),
        ("pillow-11.0.0.tar.gz", "not a wheel file name"),
    ],
)
def test_unfitting_wheels(filename: str, reason: str) -> None:
    problem = check.wheel_problem(filename)
    assert problem is not None
    assert reason in problem


def _wheelhouse(tmp_path: Path, *names: str) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    for name in names:
        (tmp_path / name).write_bytes(b"")
    return tmp_path


def test_complete_wheelhouse(tmp_path: Path) -> None:
    directory = _wheelhouse(tmp_path, APP, "flask-3.1.0-py3-none-any.whl")
    assert check.check_wheelhouse(directory) == []
    assert check.main(["check-wheelhouse.py", str(directory)]) == 0


def test_application_wheel_required_once(tmp_path: Path) -> None:
    directory = _wheelhouse(tmp_path, "flask-3.1.0-py3-none-any.whl")
    assert check.check_wheelhouse(directory) == [
        "expected exactly one track_id_printer wheel, found 0"
    ]
    (tmp_path / APP).write_bytes(b"")
    (tmp_path / "track_id_printer-0.2.0-py3-none-any.whl").write_bytes(b"")
    assert check.check_wheelhouse(directory) == [
        "expected exactly one track_id_printer wheel, found 2"
    ]


def test_other_files_are_reported(tmp_path: Path) -> None:
    directory = _wheelhouse(tmp_path, APP, "pillow-11.0.0.tar.gz")
    problems = check.check_wheelhouse(directory)
    assert any("pillow-11.0.0.tar.gz: not a wheel" in problem for problem in problems)
    assert check.main(["check-wheelhouse.py", str(directory)]) == 1


def test_missing_directory(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    assert check.check_wheelhouse(missing) == [f"{missing}: not a directory"]


def test_usage() -> None:
    assert check.main(["check-wheelhouse.py"]) == 2


LOCK = """\
blinker==1.9.0 \\
    --hash=sha256:00
flask==3.1.3 \\
    --hash=sha256:00
markupsafe==3.0.4 \\
    --hash=sha256:00
"""


def test_lock_pins() -> None:
    assert check.lock_pins(LOCK) == {
        "blinker": "1.9.0",
        "flask": "3.1.3",
        "markupsafe": "3.0.4",
    }


def test_wheelhouse_matches_lock(tmp_path: Path) -> None:
    directory = _wheelhouse(
        tmp_path / "wheels",
        APP,
        "blinker-1.9.0-py3-none-any.whl",
        "flask-3.1.3-py3-none-any.whl",
        "MarkupSafe-3.0.4-cp311-cp311-manylinux_2_17_aarch64.whl",
    )
    lock = tmp_path / "device.txt"
    lock.write_text(LOCK)
    assert check.check_wheelhouse(directory, lock) == []
    assert check.main(["check-wheelhouse.py", str(directory), str(lock)]) == 0


def test_wheelhouse_differs_from_lock(tmp_path: Path) -> None:
    directory = _wheelhouse(
        tmp_path / "wheels",
        APP,
        "flask-3.1.2-py3-none-any.whl",
        "markupsafe-3.0.4-cp311-cp311-manylinux_2_17_aarch64.whl",
        "six-1.17.0-py2.py3-none-any.whl",
    )
    lock = tmp_path / "device.txt"
    lock.write_text(LOCK)
    assert check.check_wheelhouse(directory, lock) == [
        "blinker==1.9.0 is pinned but missing",
        "flask==3.1.3 is pinned but missing",
        "flask==3.1.2 is not pinned in the lock file",
        "six==1.17.0 is not pinned in the lock file",
    ]
