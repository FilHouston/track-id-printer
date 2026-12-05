# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The printer address from the boot partition file, and how the image provides it."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from image_scripts import IMAGE_DIR
from track_id_printer.settings import PrinterSettings, Settings
from track_id_printer.settings.boot_file import (
    DEFAULT_BOOT_FILE,
    MAX_BOOT_FILE_BYTES,
    apply_boot_file,
    parse_boot_file,
)

TEMPLATE = IMAGE_DIR / "files" / "boot" / "firmware" / "track-id-printer.txt"
UNIT = IMAGE_DIR / "files" / "etc" / "systemd" / "system" / "track-id-printer.service"


def apply(
    tmp_path: Path, content: bytes | str, settings: Settings | None = None
) -> tuple[Settings, list[str]]:
    path = tmp_path / "track-id-printer.txt"
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return apply_boot_file(settings or Settings(), path)


def test_address_and_channel_are_taken_over(tmp_path: Path) -> None:
    settings, problems = apply(
        tmp_path, "printer_bluetooth_address=02:00:00:00:00:0A\nprinter_bluetooth_channel=3\n"
    )
    assert problems == []
    assert settings.printer.bluetooth_address == "02:00:00:00:00:0A"
    assert settings.printer.bluetooth_channel == 3
    assert replace(settings, printer=PrinterSettings()) == Settings()  # nothing else changes


def test_editor_quirks_are_accepted(tmp_path: Path) -> None:
    content = b"\xef\xbb\xbf# comment\r\n\r\n  PRINTER_BLUETOOTH_ADDRESS = 02-00-00-00-00-0a \r\n"
    settings, problems = apply(tmp_path, content)
    assert problems == []
    assert settings.printer.bluetooth_address == "02:00:00:00:00:0A"
    assert settings.printer.bluetooth_channel == 1


def test_an_address_in_the_settings_wins(tmp_path: Path) -> None:
    current = Settings(printer=PrinterSettings(bluetooth_address="02:00:00:00:00:01"))
    settings, problems = apply(tmp_path, "printer_bluetooth_address=02:00:00:00:00:0A\n", current)
    assert settings is current
    assert problems == []


def test_a_missing_file_changes_nothing(tmp_path: Path) -> None:
    assert apply_boot_file(Settings(), tmp_path / "missing.txt") == (Settings(), [])


def test_the_shipped_template_changes_nothing() -> None:
    assert apply_boot_file(Settings(), TEMPLATE) == (Settings(), [])


@pytest.mark.parametrize(
    "line", ["printer_bluetooth_address=02:00:00:00:00", "printer_bluetooth_address=printer"]
)
def test_an_invalid_address_is_reported_and_ignored(tmp_path: Path, line: str) -> None:
    settings, problems = apply(tmp_path, line + "\nprinter_bluetooth_channel=2\n")
    assert settings == Settings()
    assert any("must look like" in problem for problem in problems)


@pytest.mark.parametrize("channel", ["0", "31", "one"])
def test_an_invalid_channel_keeps_the_address_and_the_channel(tmp_path: Path, channel: str) -> None:
    settings, problems = apply(
        tmp_path,
        f"printer_bluetooth_address=02:00:00:00:00:0A\nprinter_bluetooth_channel={channel}\n",
    )
    assert settings.printer.bluetooth_address == "02:00:00:00:00:0A"
    assert settings.printer.bluetooth_channel == 1
    assert len(problems) == 1


def test_unknown_keys_and_bad_lines_are_reported() -> None:
    values, problems = parse_boot_file("ssid=x\nno separator\nprinter_bluetooth_channel=2\n")
    assert values == {"printer_bluetooth_channel": "2"}
    assert problems == ["line 1: unknown key 'ssid'", "line 2: expected key=value"]


def test_a_large_file_is_ignored(tmp_path: Path) -> None:
    content = "printer_bluetooth_address=02:00:00:00:00:0A\n" + "#" * MAX_BOOT_FILE_BYTES
    settings, problems = apply(tmp_path, content)
    assert settings == Settings()
    assert problems == [f"is larger than {MAX_BOOT_FILE_BYTES} bytes and is ignored"]


def test_an_unreadable_file_is_reported(tmp_path: Path) -> None:
    (tmp_path / "dir.txt").mkdir()
    settings, problems = apply_boot_file(Settings(), tmp_path / "dir.txt")
    assert settings == Settings()
    assert problems and problems[0].startswith("cannot be read")


def test_the_image_ships_the_template_and_the_unit_passes_its_path() -> None:
    assert TEMPLATE.exists()
    assert Path("/boot/firmware") / TEMPLATE.name == DEFAULT_BOOT_FILE
    assert f"--boot-file {DEFAULT_BOOT_FILE}" in UNIT.read_text(encoding="utf-8")
