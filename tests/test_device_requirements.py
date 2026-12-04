# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The device lock file (requirements/device.txt) matches pyproject.toml."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = Path(__file__).resolve().parent.parent
DEVICE_IN = ROOT / "requirements" / "device.in"
DEVICE_TXT = ROOT / "requirements" / "device.txt"


def _requirements(lines: list[str]) -> dict[str, Requirement]:
    parsed = (Requirement(line) for line in lines)
    return {canonicalize_name(requirement.name): requirement for requirement in parsed}


def _device_in() -> dict[str, Requirement]:
    lines = [line.strip() for line in DEVICE_IN.read_text(encoding="utf-8").splitlines()]
    return _requirements([line for line in lines if line and not line.startswith("#")])


def _pins() -> dict[str, tuple[Version, int]]:
    """``{name: (version, number of hashes)}`` of device.txt."""
    pins: dict[str, tuple[Version, int]] = {}
    blocks = re.split(r"\n(?=[A-Za-z0-9])", DEVICE_TXT.read_text(encoding="utf-8"))
    for block in blocks:
        match = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)", block)
        if match is not None:
            name, version = match.groups()
            pins[canonicalize_name(name)] = (Version(version), block.count("--hash=sha256:"))
    return pins


def test_device_in_equals_pyproject_dependencies() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    expected = _requirements(pyproject["project"]["dependencies"])
    assert {name: str(req) for name, req in _device_in().items()} == {
        name: str(req) for name, req in expected.items()
    }


def test_lock_satisfies_device_in() -> None:
    pins = _pins()
    for name, requirement in _device_in().items():
        assert name in pins, f"{name} is not pinned in requirements/device.txt"
        version, _ = pins[name]
        assert requirement.specifier.contains(version, prereleases=True), (
            f"{name}=={version} does not satisfy {requirement}; run pip-compile again"
        )


def test_every_pin_has_hashes() -> None:
    pins = _pins()
    assert pins
    assert all(hashes > 0 for _, hashes in pins.values())


def test_image_packages_are_not_locked() -> None:
    assert not {"gpiozero", "lgpio", "rpi-lgpio"} & set(_pins())
