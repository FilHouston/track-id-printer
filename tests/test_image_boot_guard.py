# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Decision logic and file handling of the boot guard (ADR 0015)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from image_scripts import IMAGE_DIR, load_script

guard = load_script(
    IMAGE_DIR / "files" / "usr" / "local" / "lib" / "track-id-printer" / "boot-guard.py",
    "tip_boot_guard",
)
Phase = guard.Phase
BootAction = guard.BootAction
WatchAction = guard.WatchAction


def trial(boot_count: int = 0) -> Any:
    return guard.UpdateState(Phase.TRIAL, "1.0.0", "1.1.0", boot_count)


# --- boot decision -----------------------------------------------------------------------------


@pytest.mark.parametrize("boot_count", [0, 1])
def test_trial_boot_counts_up_and_starts_the_application(boot_count: int) -> None:
    decision = guard.decide_boot(trial(boot_count))
    assert decision.action is BootAction.COUNT_BOOT
    assert decision.state == trial(boot_count + 1)


@pytest.mark.parametrize("boot_count", [2, 3, 99])
def test_trial_with_counter_at_two_rolls_back_before_starting(boot_count: int) -> None:
    decision = guard.decide_boot(trial(boot_count))
    assert decision.action is BootAction.ROLLBACK
    assert decision.state is None


@pytest.mark.parametrize("phase", [Phase.CONFIRMED, Phase.ROLLED_BACK, Phase.ROLLBACK_FAILED])
def test_other_states_do_nothing_at_boot(phase: Any) -> None:
    state = guard.UpdateState(phase, "1.0.0", "1.1.0", 5)
    assert guard.decide_boot(state).action is BootAction.NONE


def test_missing_state_does_nothing_at_boot() -> None:
    assert guard.decide_boot(None).action is BootAction.NONE


def test_a_trial_gets_exactly_two_boots() -> None:
    state = trial(0)
    started = 0
    while (decision := guard.decide_boot(state)).action is BootAction.COUNT_BOOT:
        started += 1
        state = decision.state
    assert started == 2
    assert decision.action is BootAction.ROLLBACK


# --- watch decision ----------------------------------------------------------------------------


def test_watch_confirms_when_healthy() -> None:
    assert guard.decide_watch(trial(1), healthy=True, uptime_s=40.0) is WatchAction.CONFIRM


def test_watch_waits_until_the_deadline() -> None:
    assert guard.decide_watch(trial(1), healthy=False, uptime_s=119.9) is WatchAction.WAIT


def test_watch_rolls_back_after_120_seconds() -> None:
    assert guard.decide_watch(trial(1), healthy=False, uptime_s=120.0) is WatchAction.ROLLBACK


def test_watch_prefers_healthy_over_deadline() -> None:
    assert guard.decide_watch(trial(1), healthy=True, uptime_s=500.0) is WatchAction.CONFIRM


@pytest.mark.parametrize("healthy", [True, False])
def test_watch_ignores_states_that_are_not_a_trial(healthy: bool) -> None:
    confirmed = guard.UpdateState(Phase.CONFIRMED)
    assert guard.decide_watch(confirmed, healthy=healthy, uptime_s=500.0) is WatchAction.NOTHING
    assert guard.decide_watch(None, healthy=healthy, uptime_s=500.0) is WatchAction.NOTHING


# --- state document ----------------------------------------------------------------------------


def test_parse_state_reads_all_fields() -> None:
    document = {
        "schema": 1,
        "state": "trial",
        "old_version": "1.0.0",
        "new_version": "1.1.0",
        "boot_count": 1,
        "reason": None,
    }
    assert guard.parse_state(document) == trial(1)


@pytest.mark.parametrize(
    "document",
    [
        None,
        {},
        {"state": "unknown"},
        {"state": "trial", "boot_count": -1},
        {"state": "trial", "boot_count": True},
        {"state": "trial", "boot_count": "1"},
        {"state": "trial", "old_version": 1},
        {"state": "trial", "reason": 3},
    ],
)
def test_parse_state_rejects_what_it_does_not_understand(document: Any) -> None:
    assert guard.parse_state(document) is None


def test_merge_state_keeps_unknown_fields() -> None:
    merged = guard.merge_state(
        {"state": "trial", "last_error": "x"}, guard.confirmed_state(trial(1))
    )
    assert merged["last_error"] == "x"
    assert merged["state"] == "confirmed"
    assert merged["boot_count"] == 1
    assert merged["reason"] is None


def test_rolled_back_state_records_the_reason() -> None:
    state = guard.rolled_back_state(trial(2), guard.REASON_NOT_HEALTHY, switched=True)
    assert state.phase is Phase.ROLLED_BACK
    assert state.reason == guard.REASON_NOT_HEALTHY


def test_rollback_without_previous_is_recorded_as_failed() -> None:
    state = guard.rolled_back_state(trial(2), guard.REASON_NOT_HEALTHY, switched=False)
    assert state.phase is Phase.ROLLBACK_FAILED
    assert state.reason == guard.REASON_NO_PREVIOUS


# --- release cleanup, mounts -------------------------------------------------------------------


def test_releases_to_remove_incomplete_only_keeps_complete_ones() -> None:
    releases = {"1.0.0": True, "1.1.0": True, "1.2.0": False, "1.3.0": False}
    assert guard.releases_to_remove(releases, {"1.3.0"}, only_incomplete=True) == ["1.2.0"]


def test_releases_to_remove_everything_except_kept() -> None:
    releases = {"1.0.0": True, "1.1.0": True, "1.2.0": False}
    removed = guard.releases_to_remove(releases, {"1.1.0", "1.2.0"}, only_incomplete=False)
    assert removed == ["1.0.0"]


def test_mount_is_read_only_parses_proc_mounts() -> None:
    mounts = (
        "/dev/mmcblk0p3 /data ext4 ro,nosuid,nodev,noatime 0 0\n"
        "/dev/mmcblk0p1 /boot/firmware vfat rw,relatime 0 0\n"
    )
    assert guard.mount_is_read_only(mounts, Path("/data")) is True
    assert guard.mount_is_read_only(mounts, Path("/boot/firmware")) is False
    assert guard.mount_is_read_only(mounts, Path("/other")) is None


def test_mount_is_read_only_does_not_confuse_options_with_ro_prefix() -> None:
    mounts = "/dev/x /data ext4 rw,errors=remount-ro 0 0\n"
    assert guard.mount_is_read_only(mounts, Path("/data")) is False


# --- commands against a directory tree ---------------------------------------------------------


class Machine:
    """A temporary data directory plus fake uptime and command recording."""

    def __init__(self, root: Path) -> None:
        self.data = root / "data"
        self.data.mkdir()
        self.healthy = root / "healthy"
        self.commands: list[Sequence[str]] = []
        self.uptime = 10.0

    def add_release(self, name: str, *, complete: bool = True) -> None:
        release = self.data / "releases" / name
        release.mkdir(parents=True)
        if complete:
            (release / "COMPLETE").write_text("")

    def link(self, name: str, release: str) -> None:
        path = self.data / name
        path.unlink(missing_ok=True)
        path.symlink_to(Path("releases") / release)

    def write_state(self, **fields: Any) -> None:
        document = {"schema": 1, "state": "trial", "old_version": "1.0.0", "new_version": "1.1.0"}
        document.update(fields)
        (self.data / "update-state.json").write_text(json.dumps(document), encoding="utf-8")

    def state(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads((self.data / "update-state.json").read_text("utf-8"))
        return loaded

    def target(self, name: str) -> str:
        return str((self.data / name).readlink())

    def sleep(self, seconds: float) -> None:
        self.uptime += seconds

    def run(self, args: Sequence[str]) -> int:
        self.commands.append(list(args))
        return 0

    def env(self) -> Any:
        return guard.Environment(
            data_dir=self.data,
            healthy_file=self.healthy,
            remount=False,
            runner=self.run,
            uptime=lambda: self.uptime,
            sleep=self.sleep,
        )


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    machine = Machine(tmp_path)
    machine.add_release("1.0.0")
    machine.add_release("1.1.0")
    machine.link("previous", "1.0.0")
    machine.link("current", "1.1.0")
    return machine


def test_boot_counts_a_trial_boot(machine: Machine) -> None:
    machine.write_state(boot_count=0)
    assert guard.run_boot(machine.env()) == 0
    assert machine.state()["boot_count"] == 1
    assert machine.state()["state"] == "trial"
    assert machine.target("current") == "releases/1.1.0"


def test_boot_rolls_back_a_crash_loop_without_rebooting(machine: Machine) -> None:
    machine.write_state(boot_count=2)
    assert guard.run_boot(machine.env()) == 0
    assert machine.target("current") == "releases/1.0.0"
    assert machine.state()["state"] == "rolled_back"
    assert machine.state()["reason"] == guard.REASON_BOOT_COUNTER
    assert machine.commands == []


def test_boot_rollback_without_previous_keeps_current(machine: Machine) -> None:
    (machine.data / "previous").unlink()
    machine.write_state(boot_count=2)
    guard.run_boot(machine.env())
    assert machine.target("current") == "releases/1.1.0"
    assert machine.state()["state"] == "rollback_failed"


def test_boot_rollback_ignores_an_incomplete_previous(machine: Machine) -> None:
    (machine.data / "releases" / "1.0.0" / "COMPLETE").unlink()
    machine.write_state(boot_count=2)
    guard.run_boot(machine.env())
    assert machine.target("current") == "releases/1.1.0"
    assert machine.state()["state"] == "rollback_failed"


def test_boot_does_not_touch_a_rolled_back_state(machine: Machine) -> None:
    machine.write_state(state="rolled_back", boot_count=2, reason="x")
    before = (machine.data / "update-state.json").read_bytes()
    guard.run_boot(machine.env())
    assert (machine.data / "update-state.json").read_bytes() == before
    assert machine.target("current") == "releases/1.1.0"


def test_boot_without_state_file_does_nothing(machine: Machine) -> None:
    assert guard.run_boot(machine.env()) == 0
    assert not (machine.data / "update-state.json").exists()


def test_boot_with_corrupt_state_file_does_not_roll_back(machine: Machine) -> None:
    (machine.data / "update-state.json").write_text("{not json", encoding="utf-8")
    assert guard.run_boot(machine.env()) == 0
    assert machine.target("current") == "releases/1.1.0"


def test_boot_deletes_incomplete_releases_but_not_current_or_previous(machine: Machine) -> None:
    machine.add_release("1.2.0", complete=False)
    guard.run_boot(machine.env())
    assert sorted(guard.list_releases(machine.data)) == ["1.0.0", "1.1.0"]


def test_boot_keeps_an_incomplete_release_that_current_points_to(machine: Machine) -> None:
    machine.add_release("1.2.0", complete=False)
    machine.link("current", "1.2.0")
    guard.run_boot(machine.env())
    assert "1.2.0" in guard.list_releases(machine.data)


def test_watch_confirms_and_removes_old_releases(machine: Machine) -> None:
    machine.add_release("0.9.0")
    machine.write_state(boot_count=1)
    machine.healthy.write_text("")
    assert guard.run_watch(machine.env()) == 0
    assert machine.state()["state"] == "confirmed"
    assert machine.state()["reason"] is None
    assert sorted(guard.list_releases(machine.data)) == ["1.0.0", "1.1.0"]
    assert machine.commands == []


def test_watch_waits_then_confirms(machine: Machine) -> None:
    machine.write_state(boot_count=1)
    original_sleep = machine.sleep

    def sleep_then_report(seconds: float) -> None:
        original_sleep(seconds)
        if machine.uptime >= 40:
            machine.healthy.write_text("")

    env = guard.Environment(
        data_dir=machine.data,
        healthy_file=machine.healthy,
        remount=False,
        runner=machine.run,
        uptime=lambda: machine.uptime,
        sleep=sleep_then_report,
    )
    assert guard.run_watch(env) == 0
    assert machine.state()["state"] == "confirmed"
    assert machine.commands == []


def test_watch_rolls_back_and_reboots_once_at_the_deadline(machine: Machine) -> None:
    machine.write_state(boot_count=1)
    assert guard.run_watch(machine.env()) == 0
    assert machine.uptime >= guard.HEALTHY_DEADLINE_S
    assert machine.target("current") == "releases/1.0.0"
    assert machine.state()["state"] == "rolled_back"
    assert machine.state()["reason"] == guard.REASON_NOT_HEALTHY
    assert machine.commands == [[guard.SYSTEMCTL, "reboot"]]


def test_watch_does_not_reboot_when_rollback_is_impossible(machine: Machine) -> None:
    (machine.data / "previous").unlink()
    machine.write_state(boot_count=1)
    assert guard.run_watch(machine.env()) == 0
    assert machine.target("current") == "releases/1.1.0"
    assert machine.state()["state"] == "rollback_failed"
    assert machine.commands == []


def test_watch_returns_at_once_without_a_trial(machine: Machine) -> None:
    machine.write_state(state="confirmed")
    assert guard.run_watch(machine.env()) == 0
    assert machine.uptime == 10.0


def test_a_rolled_back_device_does_not_reboot_again(machine: Machine) -> None:
    machine.write_state(boot_count=1)
    guard.run_watch(machine.env())
    machine.commands.clear()
    machine.uptime = 5.0
    guard.run_boot(machine.env())
    guard.run_watch(machine.env())
    assert machine.commands == []
    assert machine.target("current") == "releases/1.0.0"


def test_state_file_keeps_fields_of_the_update_process(machine: Machine) -> None:
    machine.write_state(boot_count=0, last_error="none")
    guard.run_boot(machine.env())
    assert machine.state()["last_error"] == "none"


# --- remounting --------------------------------------------------------------------------------


def _set_mounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    mounts_file = tmp_path / "mounts"
    mounts_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(guard, "MOUNTS_FILE", mounts_file)


def test_data_writable_remounts_and_restores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_mounts(tmp_path, monkeypatch, f"/dev/x {tmp_path} ext4 ro,noatime 0 0\n")
    commands: list[Sequence[str]] = []

    def run(args: Sequence[str]) -> int:
        commands.append(list(args))
        return 0

    with guard.data_writable(tmp_path, run, remount=True):
        assert commands == [[guard.MOUNT, "-o", "remount,rw", str(tmp_path)]]
    assert commands[-1] == [guard.MOUNT, "-o", "remount,ro", str(tmp_path)]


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
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_mounts(tmp_path, monkeypatch, "")
    monkeypatch.setattr(guard, "MOUNT", "/nonexistent/mount")
    (tmp_path / "update-state.json").write_text(
        json.dumps({"state": "trial", "boot_count": 0}), encoding="utf-8"
    )
    # The remount command does not exist, so the remount fails.
    status = guard.main(["boot", "--data-dir", str(tmp_path)])
    assert status == 1
    assert "boot-guard:" in capsys.readouterr().err
