# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The image keeps the log of the previous start: unit ordering and the save script.

The script is run for real with ``sh``; the programs it calls, the data
partition and its privileged actions are replaced by stubs in a temporary
directory.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from image_scripts import IMAGE_DIR
from track_id_printer.setup_ui import views_log

UNIT = IMAGE_DIR / "files" / "etc" / "systemd" / "system" / "tip-log-save.service"
SCRIPT = IMAGE_DIR / "files" / "usr" / "local" / "lib" / "track-id-printer" / "save-previous-log"
STAGE = IMAGE_DIR / "pi-gen" / "stage-tip"

needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")


def _values(key: str) -> list[str]:
    lines = UNIT.read_text(encoding="utf-8").splitlines()
    return [line.split("=", 1)[1] for line in lines if line.startswith(f"{key}=")]


def test_unit_saves_at_shutdown_only() -> None:
    assert _values("Type") == ["oneshot"]
    assert _values("RemainAfterExit") == ["yes"]
    # Nothing is written at start; the work is in ExecStop.
    assert _values("ExecStart") == ["/bin/true"]
    assert _values("ExecStop") == ["/usr/local/lib/track-id-printer/save-previous-log"]
    assert _values("WantedBy") == ["multi-user.target"]


def test_unit_stops_while_journal_and_data_are_available() -> None:
    # Stop order is the reverse of start order: ExecStop runs before the journal
    # and the file systems stop, and after the service has stopped.
    after = set(_values("After")[0].split())
    assert {"systemd-journald.service", "local-fs.target"} <= after
    assert "track-id-printer.service" not in after
    assert _values("Before") == ["track-id-printer.service"]
    assert _values("RequiresMountsFor") == ["/data"]


def test_unit_is_installed_and_enabled() -> None:
    chroot = (STAGE / "02-system" / "00-run-chroot.sh").read_text(encoding="utf-8")
    assert "tip-log-save.service" in chroot
    files = (STAGE / "01-files" / "00-run.sh").read_text(encoding="utf-8")
    assert "track-id-printer/save-previous-log" in files


def test_script_units_equal_the_download_units() -> None:
    match = re.search(r'^UNITS="([^"]+)"$', SCRIPT.read_text(encoding="utf-8"), re.MULTILINE)
    assert match
    assert tuple(match.group(1).split()) == views_log.LOG_UNITS


class Sandbox:
    """A copy of the script that works in a temporary directory with stub programs."""

    def __init__(self, directory: Path, journal_lines: int) -> None:
        self.dir = directory
        self.log = directory / "calls.log"
        (directory / "data").mkdir()
        action = directory / "action"
        action.write_text(f'#!/bin/sh\necho "action $*" >> "{self.log}"\n', encoding="utf-8")
        action.chmod(0o755)
        journalctl = directory / "journalctl"
        journalctl.write_text(
            f'#!/bin/sh\necho "journalctl $*" >> "{self.log}"\n'
            f'i=0; while [ "$i" -lt {journal_lines} ]; do echo "line $i $*"; i=$((i+1)); done\n',
            encoding="utf-8",
        )
        journalctl.chmod(0o755)
        # install without owner and group: the test does not run as root
        install = directory / "install"
        install.write_text(
            '#!/bin/sh\nwhile [ "$#" -gt 2 ]; do shift; done\ncp "$1" "$2"\n', encoding="utf-8"
        )
        install.chmod(0o755)
        text = SCRIPT.read_text(encoding="utf-8")
        text = text.replace("LOG_DIR=/data/log", f"LOG_DIR={directory}/data/log")
        text = text.replace(
            "ACTION=/usr/local/lib/track-id-printer/privileged-action", f"ACTION={action}"
        )
        text = text.replace("JOURNALCTL=/usr/bin/journalctl", f"JOURNALCTL={journalctl}")
        text = text.replace("mktemp -d /run/", f"mktemp -d {directory}/")
        text = text.replace("install -m 640 -o root -g tip", f"{install} -m 640")
        self.script = directory / "save"
        self.script.write_text(text, encoding="utf-8")

    def run(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603  # fixed program, the copy of the script
            ["sh", str(self.script)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def actions(self) -> list[str]:
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [line for line in lines if line.startswith("action ")]

    @property
    def target(self) -> Path:
        return self.dir / "data" / "log" / "previous-start.txt"


@needs_sh
def test_script_writes_atomically_between_remounts(tmp_path: Path) -> None:
    box = Sandbox(tmp_path, journal_lines=5)
    result = box.run()
    assert result.returncode == 0, result.stderr
    text = box.target.read_text(encoding="utf-8")
    assert "Saved at shutdown" in text
    assert "===== Services (previous start) =====" in text
    assert "-u track-id-printer.service" in text
    assert "-u NetworkManager.service" in text
    assert "--boot=0" in text
    assert "-n 2000" in text
    assert "===== Kernel (previous start) =====" in text
    assert box.actions() == ["action data-rw", "action data-ro"]
    assert not list((tmp_path / "data" / "log").glob("*.tmp"))


@needs_sh
def test_script_keeps_the_file_bounded(tmp_path: Path) -> None:
    box = Sandbox(tmp_path, journal_lines=40000)
    result = box.run()
    assert result.returncode == 0, result.stderr
    assert 0 < box.target.stat().st_size <= 1024 * 1024
    lines = box.target.read_text(encoding="utf-8").splitlines()
    # the end is kept, and the line that was cut in two is dropped
    assert lines[-1].startswith("line 39999 ")
    assert lines[0].startswith("line ")


@needs_sh
def test_script_returns_data_to_read_only_when_writing_fails(tmp_path: Path) -> None:
    box = Sandbox(tmp_path, journal_lines=1)
    (tmp_path / "data" / "log").write_text("a file where the directory should be")
    assert box.run().returncode != 0
    assert box.actions() == ["action data-rw", "action data-ro"]
