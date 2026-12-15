# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The root-only boot guard wrapper, run against the real ``update/state.py``.

The decisions themselves are tested in ``test_update_state.py``; here the
wrapper's remounting, polling and reboot, and the way the image gets the state
module, are checked.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from image_scripts import IMAGE_DIR, REPOSITORY_ROOT, load_script, vendored_copies
from track_id_printer.update import state as app_state

STATE_SOURCE = REPOSITORY_ROOT / "src" / "track_id_printer" / "update" / "state.py"
GUARD_DIR = IMAGE_DIR / "files" / "usr" / "local" / "lib" / "track-id-printer"

# The guard imports the vendored copy under this name; the image build installs
# the application's module as that file.
vendored = load_script(STATE_SOURCE, "tip_update_state")
guard = load_script(GUARD_DIR / "boot-guard.py", "tip_boot_guard")


class Machine:
    """A temporary data directory, run directory, fake uptime and command recording."""

    def __init__(self, root: Path) -> None:
        self.data = root / "data"
        self.run_dir = root / "run"
        self.data.mkdir()
        self.run_dir.mkdir()
        self.commands: list[Sequence[str]] = []
        self.uptime = 10.0
        for version in ("1.0", "2.0"):
            release = self.data / "releases" / version
            release.mkdir(parents=True)
            (release / "COMPLETE").write_text("")
        vendored.switch_link(self.data, "previous", "1.0")
        vendored.switch_link(self.data, "current", "2.0")

    def set_state(self, boot_count: int = 0, phase: Any = None) -> None:
        trial = vendored.begin_trial("2.0", "1.0")
        value = vendored.UpdateState(
            phase or vendored.UpdatePhase.TRIAL, trial.version, trial.previous_version, boot_count
        )
        vendored.write_state(self.data, value)

    def state(self) -> Any:
        return vendored.read_state(self.data)

    def current(self) -> str | None:
        version: str | None = vendored.link_version(self.data, "current")
        return version

    def report_healthy(self) -> None:
        vendored.report_healthy(self.run_dir)

    def sleep(self, seconds: float) -> None:
        self.uptime += seconds

    def run(self, args: Sequence[str]) -> int:
        self.commands.append(list(args))
        return 0

    def env(self, *, sleep: Any = None) -> Any:
        return guard.Environment(
            root=self.data,
            run_dir=self.run_dir,
            remount=False,
            runner=self.run,
            uptime=lambda: self.uptime,
            sleep=sleep or self.sleep,
        )


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


# --- boot ----------------------------------------------------------------------------------


def test_boot_counts_a_trial_boot(machine: Machine) -> None:
    machine.set_state(boot_count=0)
    assert guard.run_boot(machine.env()) == 0
    assert machine.state().boot_count == 1
    assert machine.current() == "2.0"


def test_boot_rolls_back_a_crash_loop_without_rebooting(machine: Machine) -> None:
    machine.set_state(boot_count=vendored.MAX_TRIAL_BOOTS)
    guard.run_boot(machine.env())
    assert machine.current() == "1.0"
    assert machine.state().phase is vendored.UpdatePhase.ROLLED_BACK
    assert machine.commands == []


def test_boot_without_trial_writes_nothing_and_clears_a_stale_flag(machine: Machine) -> None:
    machine.report_healthy()
    guard.run_boot(machine.env())
    assert not (machine.data / vendored.STATE_FILE).exists()
    assert not (machine.run_dir / vendored.HEALTHY_FLAG).exists()


def test_boot_in_a_trial_clears_a_stale_flag(machine: Machine) -> None:
    machine.set_state()
    machine.report_healthy()
    guard.run_boot(machine.env())
    assert not (machine.run_dir / vendored.HEALTHY_FLAG).exists()


# --- watch ---------------------------------------------------------------------------------


def test_watch_confirms_and_prunes(machine: Machine) -> None:
    (machine.data / "releases" / "0.9").mkdir()
    machine.set_state(boot_count=1)
    machine.report_healthy()
    assert guard.run_watch(machine.env()) == 0
    assert machine.state().phase is vendored.UpdatePhase.CONFIRMED
    assert not (machine.data / "releases" / "0.9").exists()
    assert machine.commands == []


def test_watch_waits_then_confirms(machine: Machine) -> None:
    machine.set_state(boot_count=1)

    def sleep_then_report(seconds: float) -> None:
        machine.sleep(seconds)
        if machine.uptime >= 40:
            machine.report_healthy()

    assert guard.run_watch(machine.env(sleep=sleep_then_report)) == 0
    assert machine.state().phase is vendored.UpdatePhase.CONFIRMED
    assert machine.commands == []


def test_watch_rolls_back_and_reboots_once_at_the_deadline(machine: Machine) -> None:
    machine.set_state(boot_count=1)
    assert guard.run_watch(machine.env()) == 0
    assert machine.uptime >= vendored.HEALTH_TIMEOUT_S
    assert machine.current() == "1.0"
    assert machine.state().phase is vendored.UpdatePhase.ROLLED_BACK
    assert machine.commands == [[guard.SYSTEMCTL, "reboot"]]


def test_watch_returns_at_once_without_a_trial(machine: Machine) -> None:
    machine.set_state(phase=vendored.UpdatePhase.CONFIRMED)
    assert guard.run_watch(machine.env()) == 0
    assert machine.uptime == 10.0


def test_a_rolled_back_device_does_not_reboot_again(machine: Machine) -> None:
    machine.set_state(boot_count=1)
    guard.run_watch(machine.env())
    machine.commands.clear()
    machine.uptime = 5.0
    guard.run_boot(machine.env())
    guard.run_watch(machine.env())
    assert machine.commands == []
    assert machine.current() == "1.0"


def test_guard_and_application_agree_on_the_health_flag_path() -> None:
    assert vendored.DEFAULT_RUN_DIR == app_state.DEFAULT_RUN_DIR == Path("/run/track-id-printer")
    assert vendored.HEALTHY_FLAG == app_state.HEALTHY_FLAG == "healthy"
    assert guard.build_parser().parse_args(["boot"]).run_dir == app_state.DEFAULT_RUN_DIR
    unit = (
        IMAGE_DIR / "files" / "etc" / "systemd" / "system" / "track-id-printer.service"
    ).read_text(encoding="utf-8")
    assert f"--health-dir {app_state.DEFAULT_RUN_DIR}" in unit
    assert f"RuntimeDirectory={app_state.DEFAULT_RUN_DIR.name}" in unit


# --- remounting ----------------------------------------------------------------------------


def test_mount_is_read_only_parses_proc_mounts() -> None:
    mounts = (
        "/dev/mmcblk0p3 /data ext4 ro,nosuid,nodev,noatime 0 0\n"
        "/dev/mmcblk0p1 /boot/firmware vfat rw,relatime 0 0\n"
        "/dev/x /other ext4 rw,errors=remount-ro 0 0\n"
    )
    assert guard.mount_is_read_only(mounts, Path("/data")) is True
    assert guard.mount_is_read_only(mounts, Path("/boot/firmware")) is False
    assert guard.mount_is_read_only(mounts, Path("/other")) is False
    assert guard.mount_is_read_only(mounts, Path("/missing")) is None


def _set_mounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    mounts_file = tmp_path / "mounts"
    mounts_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(guard, "MOUNTS_FILE", mounts_file)


def test_remounts_ignore_the_fstab_options() -> None:
    # With the fstab entry's "ro" merged in, a remount to read-write stays read-only.
    assert guard.REMOUNT == (guard.MOUNT, "--options-source=disable", "-o")


def test_data_writable_remounts_and_restores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_mounts(tmp_path, monkeypatch, f"/dev/x {tmp_path} ext4 ro,noatime 0 0\n")
    commands: list[Sequence[str]] = []

    def run(args: Sequence[str]) -> int:
        commands.append(list(args))
        return 0

    with guard.data_writable(tmp_path, run, remount=True):
        assert commands == [[*guard.REMOUNT, "remount,rw", str(tmp_path)]]
    # The mount point stays writable, so the service's mount namespace can write later.
    assert commands == [
        [*guard.REMOUNT, "remount,rw", str(tmp_path)],
        [*guard.REMOUNT, "remount,ro", str(tmp_path)],
        [*guard.REMOUNT, "remount,bind,rw", str(tmp_path)],
    ]


def test_restore_read_only_reports_failures_without_raising(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commands: list[Sequence[str]] = []

    def fail_ro(args: Sequence[str]) -> int:
        commands.append(list(args))
        return 1

    guard.restore_read_only(tmp_path, fail_ro)
    assert [c[-2] for c in commands] == ["remount,ro"]  # no bind step after a failed ro
    assert "cannot remount" in capsys.readouterr().err

    commands.clear()

    def fail_bind(args: Sequence[str]) -> int:
        commands.append(list(args))
        return 1 if args[-2] == "remount,bind,rw" else 0

    guard.restore_read_only(tmp_path, fail_bind)
    assert [c[-2] for c in commands] == ["remount,ro", "remount,bind,rw"]
    assert "mount point" in capsys.readouterr().err


def test_data_writable_leaves_a_writable_partition_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_mounts(tmp_path, monkeypatch, f"/dev/x {tmp_path} ext4 rw,noatime 0 0\n")
    commands: list[Sequence[str]] = []

    def run(args: Sequence[str]) -> int:
        commands.append(list(args))
        return 0

    with guard.data_writable(tmp_path, run, remount=True):
        pass
    assert commands == []


def test_data_writable_restores_read_only_after_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_mounts(tmp_path, monkeypatch, f"/dev/x {tmp_path} ext4 ro 0 0\n")
    commands: list[Sequence[str]] = []

    def run(args: Sequence[str]) -> int:
        commands.append(list(args))
        return 0

    with pytest.raises(RuntimeError), guard.data_writable(tmp_path, run, remount=True):
        raise RuntimeError("boom")
    assert [c[-2] for c in commands] == ["remount,rw", "remount,ro", "remount,bind,rw"]


def test_data_writable_fails_if_remount_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_mounts(tmp_path, monkeypatch, "")
    with (
        pytest.raises(guard.GuardError),
        guard.data_writable(tmp_path, lambda _args: 1, remount=True),
    ):
        pass


def test_main_reports_errors_with_exit_status_one(
    machine: Machine, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    machine.set_state()
    _set_mounts(machine.data, monkeypatch, "")
    monkeypatch.setattr(guard, "MOUNT", "/nonexistent/mount")  # the remount fails
    status = guard.main(
        ["boot", "--data-dir", str(machine.data), "--run-dir", str(machine.run_dir)]
    )
    assert status == 1
    assert "boot-guard:" in capsys.readouterr().err


# --- the image gets exactly the application's state module ---------------------------------


def test_build_copies_exactly_update_state_py_under_the_name_the_guard_imports() -> None:
    copies = vendored_copies()
    source = copies["usr/local/lib/track-id-printer/tip_update_state.py"]
    assert source == "src/track_id_printer/update/state.py"
    assert (REPOSITORY_ROOT / source) == STATE_SOURCE
    # image/build.sh fills the stage's root file system with exactly that tree.
    build = (IMAGE_DIR / "build.sh").read_text(encoding="utf-8")
    assert '"${repo_root}/image/scripts/assemble-rootfs.sh" "${stage}/01-files/rootfs"' in build


def test_there_is_no_second_copy_of_the_state_logic_in_the_image_files() -> None:
    assert not list((IMAGE_DIR / "files").rglob("tip_update_state*"))
    guard_source = (GUARD_DIR / "boot-guard.py").read_text(encoding="utf-8")
    assert "import tip_update_state as state" in guard_source
    # The guard imports it from its own directory, never from /data.
    assert "/data" not in re.findall(r"sys\.path\.[a-z]+\(([^)]*)\)", guard_source)[0]


def test_state_module_can_be_vendored() -> None:
    """The copy must not import anything from the application package."""
    tree = ast.parse(STATE_SOURCE.read_text(encoding="utf-8"))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    assert not [name for name in modules if name.startswith("track_id_printer")]
