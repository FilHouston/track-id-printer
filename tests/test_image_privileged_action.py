# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The root actions of the image: host name validation, reboot, and the polkit rule.

The script is run for real with ``sh``, but with the absolute paths of the
programs it calls replaced by a stub that only records its arguments, so
nothing on the machine changes.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from image_scripts import IMAGE_DIR
from track_id_printer.privileged import action_unit, is_host_label

SCRIPT = IMAGE_DIR / "files" / "usr" / "local" / "lib" / "track-id-printer" / "privileged-action"
POLKIT_RULE = IMAGE_DIR / "files" / "etc" / "polkit-1" / "rules.d" / "50-track-id-printer.rules"
STUBBED = (
    "/usr/bin/hostnamectl",
    "/usr/bin/systemctl",
    "/usr/bin/mount",
    "/usr/sbin/iw",
    "/usr/sbin/rfkill",
    "/usr/bin/bluetoothctl",
    "/usr/bin/timeout",
    "/usr/bin/date",
)
SYS_BLUETOOTH = "/sys/class/bluetooth"

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")


class Sandbox:
    """A copy of the script whose programs are stubs that log their calls."""

    def __init__(self, directory: Path) -> None:
        self.log = directory / "calls.log"
        stub = directory / "stub"
        # "iw reg get" reports the domain DE as already set.
        stub.write_text(
            f'#!/bin/sh\necho "$0 $*" >> "{self.log}"\n'
            '[ "$1 $2" = "reg get" ] && echo "country DE: DFS-ETSI"\nexit 0\n',
            encoding="utf-8",
        )
        stub.chmod(0o755)
        text = SCRIPT.read_text(encoding="utf-8")
        for program in STUBBED:
            text = text.replace(program, f"{directory}/{Path(program).name}")
            (directory / Path(program).name).symlink_to(stub)
        # A controller that is already there, so that bluetooth-on does not wait.
        controllers = directory / "sys-bluetooth"
        (controllers / "hci0").mkdir(parents=True)
        text = text.replace(SYS_BLUETOOTH, str(controllers))
        self.script = directory / "privileged-action"
        self.script.write_text(text, encoding="utf-8")

    def run(self, action: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603  # fixed program, test input as one argument
            ["sh", str(self.script), action],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def calls(self) -> list[str]:
        if not self.log.exists():
            return []
        # Drop the directory of the stub, keep the arguments.
        return [re.sub(r"^\S*/", "", line) for line in self.log.read_text().splitlines()]


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


VALID = ["a", "track-id-printer", "0abc9", "a-b-c", "a" * 63, "9"]
INVALID = [
    "",
    "-a",
    "a-",
    "A",
    "Track",
    "a.b",
    "a_b",
    "a b",
    "a/b",
    "../etc",
    "a;reboot",
    "a$(id)",
    "ä",
    "a" * 64,
    "a\nb",
    "--help",
]


@pytest.mark.parametrize("name", VALID)
def test_valid_host_names_are_applied(sandbox: Sandbox, name: str) -> None:
    result = sandbox.run(f"hostname-{name}")
    assert result.returncode == 0, result.stderr
    assert sandbox.calls() == [
        f"hostnamectl set-hostname {name}",
        "systemctl try-restart avahi-daemon.service",
    ]


@pytest.mark.parametrize("name", INVALID)
def test_invalid_host_names_are_refused_without_side_effects(sandbox: Sandbox, name: str) -> None:
    result = sandbox.run(f"hostname-{name}")
    assert result.returncode == 2
    assert "invalid host name" in result.stderr
    assert sandbox.calls() == []


def test_reboot_runs_systemctl_reboot(sandbox: Sandbox) -> None:
    assert sandbox.run("reboot").returncode == 0
    assert sandbox.calls() == ["systemctl reboot"]


def test_bluetooth_on_unblocks_and_powers_the_controller(sandbox: Sandbox) -> None:
    result = sandbox.run("bluetooth-on")
    assert result.returncode == 0, result.stderr
    unblock, power = sandbox.calls()
    assert unblock == "rfkill unblock bluetooth"
    assert power.startswith("timeout 10 ")
    assert power.endswith("/bluetoothctl power on")


@pytest.mark.parametrize("action", ["", "reboot-now", "poweroff", "hostname", "rtc", "data"])
def test_unknown_actions_are_refused(sandbox: Sandbox, action: str) -> None:
    result = sandbox.run(action)
    assert result.returncode == 2
    assert sandbox.calls() == []


def test_existing_actions_still_work(sandbox: Sandbox) -> None:
    assert sandbox.run("data-rw").returncode == 0
    assert sandbox.calls() == ["mount --options-source=disable -o remount,rw /data"]


def test_data_ro_protects_the_file_system_but_leaves_the_mount_point_writable(
    sandbox: Sandbox,
) -> None:
    # The service's copy of the mount keeps the mount point flag it was created
    # with; only the file system flag reaches it.
    assert sandbox.run("data-ro").returncode == 0
    calls = [call for call in sandbox.calls() if call.startswith("mount ")]
    assert calls == [
        "mount --options-source=disable -o remount,ro /data",
        "mount --options-source=disable -o remount,bind,rw /data",
    ]


def test_regdom_leaves_a_domain_that_is_already_set_alone(sandbox: Sandbox) -> None:
    assert sandbox.run("regdom-DE").returncode == 0
    assert sandbox.calls() == ["iw reg get", "rfkill unblock wifi"]


def test_clock_sets_the_system_clock(sandbox: Sandbox) -> None:
    assert sandbox.run("clock-1765700000").returncode == 0
    assert sandbox.calls() == ["date --utc --set=@1765700000"]


@pytest.mark.parametrize(
    "action", ["clock-", "clock-176570000", "clock-17657000000", "clock-17657x0000"]
)
def test_clock_refuses_anything_but_ten_digits(sandbox: Sandbox, action: str) -> None:
    assert sandbox.run(action).returncode == 2
    assert sandbox.calls() == []


def test_polkit_python_and_shell_agree_on_the_clock_action(sandbox: Sandbox) -> None:
    pattern = _polkit_unit_pattern()
    unit = action_unit("clock-1765700000")
    assert pattern.fullmatch(unit)
    for action in ("clock-176570000", "clock-17657000000", "clock-now"):
        assert not pattern.fullmatch(f"tip-action@{action}.service"), action
        with pytest.raises(ValueError, match="not a privileged action"):
            action_unit(action)


def test_the_service_resets_the_data_mount_before_every_start() -> None:
    # A unit of its own: an ExecStartPre=+ command does not reach the system's
    # mount of /data.
    systemd = IMAGE_DIR / "files" / "etc" / "systemd" / "system"
    lines = (systemd / "track-id-printer.service").read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if line.startswith("ExecStartPre=")] == []
    for key in ("Wants=", "After="):
        (line,) = [line for line in lines if line.startswith(key)]
        assert "tip-action@data-ro.service" in line.split("=", 1)[1].split()
    drop_in = systemd / "tip-action@data-ro.service.d" / "10-data-mount.conf"
    assert "RequiresMountsFor=/data" in drop_in.read_text(encoding="utf-8").splitlines()


# --- The same rule in three places: Python, shell and polkit -----------------------------------


def _polkit_unit_pattern() -> re.Pattern[str]:
    text = POLKIT_RULE.read_text(encoding="utf-8")
    match = re.search(r"if \(/(\^tip-action@.*\$)/\.test\(unit\)\)", text)
    assert match, "the unit rule is missing"
    return re.compile(match.group(1))


@pytest.mark.parametrize("name", [*VALID, *INVALID])
def test_polkit_python_and_shell_agree_on_host_names(sandbox: Sandbox, name: str) -> None:
    pattern = _polkit_unit_pattern()
    unit = f"tip-action@hostname-{name}.service"
    valid = is_host_label(name)
    assert (pattern.fullmatch(unit) is not None) is valid
    assert (sandbox.run(f"hostname-{name}").returncode == 0) is valid
    if valid:
        assert action_unit(f"hostname-{name}") == unit


def test_polkit_allows_reboot_and_the_existing_actions_only() -> None:
    pattern = _polkit_unit_pattern()
    for action in ("reboot", "data-rw", "data-ro", "rtc-load", "rtc-store", "regdom-DE"):
        assert pattern.fullmatch(f"tip-action@{action}.service"), action
    for action in ("poweroff", "regdom-de", "reboot2", "hostname-", "shell", "bluetooth-on"):
        assert not pattern.fullmatch(f"tip-action@{action}.service"), action


def test_every_action_the_application_starts_is_allowed_by_polkit() -> None:
    pattern = _polkit_unit_pattern()
    for action in ("data-rw", "data-ro", "reboot", "hostname-track-id-printer"):
        assert pattern.fullmatch(action_unit(action))
