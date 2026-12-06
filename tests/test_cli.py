# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the command line: argument parsing, the self-check and the journal log format."""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

import pytest

from track_id_printer import __main__ as cli
from track_id_printer.__main__ import JournalFormatter, build_parser, main
from track_id_printer.selfcheck import run_self_check
from track_id_printer.service import (
    DEFAULT_SETTINGS_PATH,
    DEFAULT_UPDATE_KEYS_DIR,
    EXIT_RESTART,
    ServiceOptions,
)


def test_run_options() -> None:
    args = build_parser().parse_args(
        [
            "run",
            "--settings",
            "s.json",
            "--assets",
            "assets",
            "--printer",
            "png",
            "--png-dir",
            "out",
            "--fake-hardware",
            "--no-wifi",
            "--interface",
            "eth0",
            "--remount-data",
            "--set-host-name",
        ]
    )
    assert args.command == "run"
    assert args.settings == Path("s.json")
    assert args.assets == Path("assets")
    assert args.printer == "png"
    assert args.png_dir == Path("out")
    assert args.fake_hardware
    assert args.no_wifi
    assert args.interface == "eth0"
    assert args.remount_data
    assert args.set_host_name


def test_run_defaults() -> None:
    args = build_parser().parse_args(["run"])
    assert args.settings == DEFAULT_SETTINGS_PATH
    assert args.assets is None
    assert args.printer is None
    assert not args.fake_hardware
    assert not args.no_wifi
    assert not args.remount_data
    assert not args.set_host_name


def test_update_options() -> None:
    defaults = build_parser().parse_args(["run"])
    assert not defaults.updates
    assert defaults.update_keys_dir == DEFAULT_UPDATE_KEYS_DIR
    assert defaults.update_root == Path("/data")
    args = build_parser().parse_args(
        ["run", "--updates", "--update-keys-dir", "keys", "--update-root", "data"]
    )
    assert args.updates
    assert (args.update_keys_dir, args.update_root) == (Path("keys"), Path("data"))


def test_web_options() -> None:
    args = build_parser().parse_args(["run", "--web-port", "8081"])
    assert args.web_port == 8081
    assert not args.no_web
    assert build_parser().parse_args(["run", "--no-web"]).no_web
    defaults = build_parser().parse_args(["run"])
    assert defaults.web_port is None
    assert not defaults.no_web


def test_web_options_reach_the_service(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[ServiceOptions] = []

    class Recorder:
        restart_requested = False

        def __init__(self, options: ServiceOptions, **_kwargs: object) -> None:
            seen.append(options)

        async def run(self) -> None:
            return None

    monkeypatch.setattr(cli, "DeviceService", Recorder)
    monkeypatch.setattr(cli, "configure_logging", lambda: None)
    assert main(["run", "--web-port", "8081"]) == 0
    assert main(["run", "--no-web"]) == 0
    assert (seen[0].web, seen[0].web_port_number) == (True, 8081)
    assert seen[1].web is False


def test_a_requested_restart_exits_with_the_restart_code(monkeypatch: pytest.MonkeyPatch) -> None:
    class Restarting:
        restart_requested = True

        def __init__(self, options: ServiceOptions, **_kwargs: object) -> None:
            pass

        async def run(self) -> None:
            return None

    monkeypatch.setattr(cli, "DeviceService", Restarting)
    monkeypatch.setattr(cli, "configure_logging", lambda: None)
    assert main(["run"]) == EXIT_RESTART == 75


def test_printer_choice_and_serial_port() -> None:
    args = build_parser().parse_args(
        ["run", "--printer", "settings", "--serial-port", "/dev/ttyUSB0"]
    )
    assert args.printer == "settings"
    assert args.serial_port == "/dev/ttyUSB0"
    assert build_parser().parse_args(["run"]).serial_port == "/dev/serial0"
    assert build_parser().parse_args(["run"]).boot_file is None
    boot = build_parser().parse_args(["run", "--boot-file", "/boot/firmware/track-id-printer.txt"])
    assert boot.boot_file == Path("/boot/firmware/track-id-printer.txt")


def test_unknown_printer_is_rejected() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run", "--printer", "laser"])


def test_self_check_passes_without_a_settings_file(tmp_path: Path) -> None:
    assert run_self_check(tmp_path / "missing.json") == []
    assert main(["--self-check", "--check-settings", str(tmp_path / "missing.json")]) == 0


def test_self_check_fails_on_an_unreadable_settings_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "settings.json"
    path.write_text("not json")
    assert main(["--self-check", "--check-settings", str(path)]) == 1
    assert "settings" in capsys.readouterr().err


def test_self_check_works_as_a_module_in_a_fresh_process(tmp_path: Path) -> None:
    missing = str(tmp_path / "missing.json")
    result = subprocess.run(  # noqa: S603  # fixed arguments, no shell
        [sys.executable, "-m", "track_id_printer", "--self-check", "--check-settings", missing],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_journal_format_has_priority_and_no_timestamp() -> None:
    record = logging.LogRecord("svc", logging.WARNING, __file__, 1, "careful %s", ("now",), None)
    assert JournalFormatter().format(record) == "<4>svc: careful now"


def test_journal_format_marks_every_line_of_a_traceback() -> None:
    try:
        raise ValueError("bad")
    except ValueError:
        record = logging.LogRecord("svc", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    lines = JournalFormatter().format(record).splitlines()
    assert lines[0] == "<3>svc: failed"
    assert len(lines) > 2
    assert all(line.startswith("<3>") for line in lines)
