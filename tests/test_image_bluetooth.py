# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The image switches Bluetooth on for the receipt printer and lets the service use it."""

from __future__ import annotations

import re

from image_scripts import IMAGE_DIR

UNITS = IMAGE_DIR / "files" / "etc" / "systemd" / "system"
STAGE = IMAGE_DIR / "pi-gen" / "stage-tip"


def _settings(text: str) -> list[str]:
    """Lines that are not comments or empty."""
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def _unit_values(name: str, key: str) -> list[str]:
    text = (UNITS / name).read_text(encoding="utf-8")
    return [line.split("=", 1)[1] for line in _settings(text) if line.startswith(f"{key}=")]


def test_boot_config_leaves_bluetooth_on_the_uart() -> None:
    lines = _settings((IMAGE_DIR / "config" / "config.txt").read_text(encoding="utf-8"))
    assert "dtoverlay=disable-bt" not in lines
    assert not any(line.startswith("enable_uart") for line in lines)
    assert not any("miniuart-bt" in line for line in lines)


def test_boot_config_is_appended_once_by_a_line_it_contains() -> None:
    script = (STAGE / "01-files" / "00-run.sh").read_text(encoding="utf-8")
    match = re.search(r"grep -q '\^(.+)\$' \"\$\{config_txt\}\"", script)
    assert match, "the append-once check is missing"
    lines = _settings((IMAGE_DIR / "config" / "config.txt").read_text(encoding="utf-8"))
    assert match.group(1) in lines


def test_bluetooth_packages_are_installed_and_kept() -> None:
    packages = _settings((STAGE / "00-packages" / "00-packages").read_text(encoding="utf-8"))
    assert {"bluez", "pi-bluetooth"} <= set(packages)
    chroot = (STAGE / "02-system" / "00-run-chroot.sh").read_text(encoding="utf-8")
    purge = re.search(r"for package in ([^;]+); do", chroot)
    assert purge
    assert "pi-bluetooth" not in purge.group(1).split()
    assert "bluez" not in purge.group(1).split()


def test_bluetooth_units_are_enabled() -> None:
    chroot = (STAGE / "02-system" / "00-run-chroot.sh").read_text(encoding="utf-8")
    enable = re.search(r"systemctl enable ((?:\\\n|[^\n])+)", chroot)
    assert enable
    units = enable.group(1).replace("\\\n", " ").split()
    assert {"bluetooth.service", "tip-bluetooth-on.service"} <= set(units)
    assert (UNITS / "tip-bluetooth-on.service").exists()


def test_service_may_open_rfcomm_sockets_but_not_the_bluetooth_uart() -> None:
    unit = "track-id-printer.service"
    (families,) = _unit_values(unit, "RestrictAddressFamilies")
    assert "AF_BLUETOOTH" in families.split()
    assert not any("ttyAMA0" in value for value in _unit_values(unit, "DeviceAllow"))
    wants = " ".join(_unit_values(unit, "Wants")).split()
    after = " ".join(_unit_values(unit, "After")).split()
    for dependency in ("bluetooth.service", "tip-bluetooth-on.service"):
        assert dependency in wants
        assert dependency in after
    assert "tip-bluetooth-on.service" not in _unit_values(unit, "Requires")


def test_service_user_is_in_the_bluetooth_group_in_both_places() -> None:
    (groups,) = _unit_values("track-id-printer.service", "SupplementaryGroups")
    chroot = (STAGE / "02-system" / "00-run-chroot.sh").read_text(encoding="utf-8")
    created = re.search(r"useradd --system --gid tip --groups (\S+)", chroot)
    assert created
    assert set(groups.split()) == set(created.group(1).split(","))
    assert "bluetooth" in groups.split()
    assert "systemd-journal" in groups.split()  # the log download reads the journal
    assert "dialout" not in groups.split()  # no serial port is configured on the image


def test_bluetooth_on_runs_the_root_action_before_the_service() -> None:
    unit = "tip-bluetooth-on.service"
    assert _unit_values(unit, "ExecStart") == [
        "/usr/local/lib/track-id-printer/privileged-action bluetooth-on"
    ]
    assert "track-id-printer.service" in _unit_values(unit, "Before")
    assert "bluetooth.service" in _unit_values(unit, "After")
