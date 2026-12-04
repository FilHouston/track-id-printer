#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check that a wheelhouse fits the device image.

The wheelhouse holds the application wheel and every dependency as wheels for
the image: Raspberry Pi OS Bookworm, 64-bit ARM, CPython 3.11, glibc 2.36
(``update/target.py``, ADR 0015). ``add-data-partition.sh`` and update bundles
install it with ``--no-index --no-deps``, so nothing may be missing and nothing
may need a compiler.

Usage: check-wheelhouse.py WHEELHOUSE

Standard library only, so it runs before the package is installed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Final

PYTHON_MINOR: Final = 11
"""CPython 3.11, the system Python of Bookworm (python3-lgpio is built for it)."""

GLIBC_MINOR: Final = 36
"""glibc 2.36 on Bookworm: the newest manylinux_2_<n> a wheel may require."""

MACHINE: Final = "aarch64"

APPLICATION: Final = "track_id_printer"

PROVIDED_BY_IMAGE: Final = frozenset({"gpiozero", "lgpio", "rpi_lgpio"})
"""Packages that come from the image (python3-gpiozero, python3-lgpio)."""

_WHEEL: Final = re.compile(
    r"^(?P<name>[A-Za-z0-9_.]+)-(?P<version>[^-]+)(?:-(?P<build>\d[^-]*))?"
    r"-(?P<python>[^-]+)-(?P<abi>[^-]+)-(?P<platform>[^-]+)\.whl$"
)
_MANYLINUX: Final = re.compile(rf"^manylinux_2_(\d+)_{MACHINE}$")
_LEGACY_MANYLINUX: Final = {
    f"manylinux2014_{MACHINE}": 17,
}


def _python_ok(tag: str, abi: str) -> bool:
    if tag in {"py3", f"py3{PYTHON_MINOR}"}:
        return True
    match = re.fullmatch(r"cp3(\d+)", tag)
    if match is None:
        return False
    minor = int(match.group(1))
    if abi == "abi3":
        return minor <= PYTHON_MINOR
    return minor == PYTHON_MINOR


def _abi_ok(abi: str) -> bool:
    return abi in {"none", "abi3", f"cp3{PYTHON_MINOR}"}


def _platform_ok(platform: str) -> bool:
    if platform == "any":
        return True
    if platform in _LEGACY_MANYLINUX:
        return _LEGACY_MANYLINUX[platform] <= GLIBC_MINOR
    match = _MANYLINUX.fullmatch(platform)
    return match is not None and int(match.group(1)) <= GLIBC_MINOR


def wheel_problem(filename: str) -> str | None:
    """Return why the wheel ``filename`` does not fit the image, or ``None``."""
    match = _WHEEL.fullmatch(filename)
    if match is None:
        return f"{filename}: not a wheel file name"
    name = match.group("name").lower().replace(".", "_")
    if name in PROVIDED_BY_IMAGE:
        return f"{filename}: {name} comes from the image and must not be in the wheelhouse"
    # A compressed tag set (e.g. py2.py3-none-any) fits if one combination fits.
    for python in match.group("python").split("."):
        for abi in match.group("abi").split("."):
            for platform in match.group("platform").split("."):
                if _python_ok(python, abi) and _abi_ok(abi) and _platform_ok(platform):
                    return None
    return (
        f"{filename}: no tag fits CPython 3.{PYTHON_MINOR} on manylinux_2_{GLIBC_MINOR}_{MACHINE}"
    )


def check_wheelhouse(directory: Path) -> list[str]:
    """Return the problems of the wheelhouse ``directory``; empty means it fits."""
    if not directory.is_dir():
        return [f"{directory}: not a directory"]
    names = sorted(path.name for path in directory.iterdir() if path.is_file())
    problems = [f"{name}: not a wheel" for name in names if not name.endswith(".whl")]
    wheels = [name for name in names if name.endswith(".whl")]
    problems += [problem for name in wheels if (problem := wheel_problem(name)) is not None]
    applications = [name for name in wheels if name.lower().startswith(f"{APPLICATION}-")]
    if len(applications) != 1:
        problems.append(f"expected exactly one {APPLICATION} wheel, found {len(applications)}")
    return problems


def main(argv: list[str]) -> int:
    """Check the wheelhouse named in ``argv`` and print the result."""
    if len(argv) != 2:
        print(f"usage: {argv[0]} WHEELHOUSE", file=sys.stderr)
        return 2
    problems = check_wheelhouse(Path(argv[1]))
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"ok: {argv[1]} fits CPython 3.{PYTHON_MINOR} on {MACHINE} (glibc 2.{GLIBC_MINOR})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
