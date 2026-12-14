# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for trial boot, health report and rollback."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from conftest import KeyPair
from track_id_printer.update.apply import apply_bundle
from track_id_printer.update.state import (
    HEALTH_TIMEOUT_S,
    MAX_TRIAL_BOOTS,
    BootAction,
    HealthAction,
    StateError,
    UpdatePhase,
    UpdateState,
    begin_trial,
    confirm,
    decide_boot,
    decide_health,
    guard_boot,
    guard_poll,
    link_version,
    read_state,
    report_healthy,
    rollback,
    write_state,
)
from update_builders import TARGET, FakeRunner, signed_bundle, within

TRIAL = begin_trial("2.0", "1.0")
CONFIRMED = UpdateState(UpdatePhase.CONFIRMED, "2.0", "1.0")
ROLLED_BACK = UpdateState(UpdatePhase.ROLLED_BACK, "2.0", "1.0", 0, "x")


# --- Pure decisions ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "usable", "action", "next_count"),
    [
        (CONFIRMED, True, BootAction.START_CURRENT, 0),
        (ROLLED_BACK, True, BootAction.START_CURRENT, 0),
        (UpdateState(), False, BootAction.START_CURRENT, 0),
        (TRIAL, True, BootAction.START_TRIAL, 1),
        (UpdateState(UpdatePhase.TRIAL, "2.0", "1.0", 1), True, BootAction.START_TRIAL, 2),
        (UpdateState(UpdatePhase.TRIAL, "2.0", "1.0", MAX_TRIAL_BOOTS), True, BootAction.ROLL_BACK,
         MAX_TRIAL_BOOTS),
        (UpdateState(UpdatePhase.TRIAL, "2.0", "1.0", 7), True, BootAction.ROLL_BACK, 7),
        (UpdateState(UpdatePhase.TRIAL, "2.0", "1.0", MAX_TRIAL_BOOTS), False,
         BootAction.START_CURRENT, 0),
    ],
)  # fmt: skip
def test_decide_boot(state: UpdateState, usable: bool, action: BootAction, next_count: int) -> None:
    decision = decide_boot(state, previous_usable=usable)
    assert decision.action is action
    assert decision.state.boot_count == next_count


@pytest.mark.parametrize(
    ("state", "uptime", "healthy", "usable", "expected"),
    [
        (TRIAL, 5.0, False, True, HealthAction.NONE),
        (TRIAL, HEALTH_TIMEOUT_S - 0.1, False, True, HealthAction.NONE),
        (TRIAL, HEALTH_TIMEOUT_S, False, True, HealthAction.ROLL_BACK),
        (TRIAL, 5.0, True, True, HealthAction.CONFIRM),
        (TRIAL, HEALTH_TIMEOUT_S + 50, True, True, HealthAction.CONFIRM),
        (TRIAL, HEALTH_TIMEOUT_S + 50, False, False, HealthAction.NONE),
        (CONFIRMED, 500.0, False, True, HealthAction.NONE),
        (ROLLED_BACK, 500.0, True, True, HealthAction.NONE),
    ],
)
def test_decide_health(
    state: UpdateState, uptime: float, healthy: bool, usable: bool, expected: HealthAction
) -> None:
    assert (
        decide_health(state, uptime_s=uptime, healthy=healthy, previous_usable=usable) is expected
    )


def test_confirm_clears_counter_and_reason() -> None:
    state = confirm(UpdateState(UpdatePhase.TRIAL, "2.0", "1.0", 2, "x"))
    assert (state.phase, state.boot_count, state.reason) == (UpdatePhase.CONFIRMED, 0, None)


# --- State file --------------------------------------------------------------------------------


def test_state_round_trips_and_defaults(tmp_path: Path) -> None:
    assert read_state(tmp_path) == UpdateState()
    write_state(tmp_path, TRIAL)
    assert read_state(tmp_path) == TRIAL


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not json",
        b"[]",
        b'{"format": 2}',
        b'{"format": 1, "phase": "weird", "version": null, "previous_version": null,'
        b' "boot_count": 0, "reason": null}',
        b'{"format": 1, "phase": "trial", "version": 5, "previous_version": null,'
        b' "boot_count": 0, "reason": null}',
        b'{"format": 1, "phase": "trial", "version": null, "previous_version": null,'
        b' "boot_count": -1, "reason": null}',
        b"x" * 100_000,
    ],
)
def test_unreadable_state_means_confirmed(tmp_path: Path, content: bytes) -> None:
    (tmp_path / "update-state.json").write_bytes(content)
    assert read_state(tmp_path) == UpdateState()


# --- Guard flows against a real directory tree -------------------------------------------------


def _two_releases(tmp_path: Path, keys: KeyPair) -> tuple[Path, Path]:
    root = tmp_path / "data"
    for version in ("1.0", "2.0"):
        apply_bundle(
            signed_bundle(tmp_path, keys.private, version),
            keys_dir=keys.keys_dir,
            target=TARGET,
            root=root,
            runner=FakeRunner(),
            sync=lambda: None,
        )
    return root, tmp_path / "run"


def test_healthy_trial_is_confirmed(tmp_path: Path, signing_keys: KeyPair) -> None:
    root, run = _two_releases(tmp_path, signing_keys)
    assert guard_boot(root, run).action is BootAction.START_TRIAL
    assert read_state(root).boot_count == 1
    assert guard_poll(root, run, 10.0) is HealthAction.NONE
    report_healthy(run)
    assert guard_poll(root, run, 40.0) is HealthAction.CONFIRM
    state = read_state(root)
    assert (state.phase, state.version) == (UpdatePhase.CONFIRMED, "2.0")
    assert link_version(root, "current") == "2.0"
    # Boots after the confirmation are ordinary boots.
    assert guard_boot(root, run).action is BootAction.START_CURRENT


def test_unhealthy_trial_boot_rolls_back_after_timeout(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    root, run = _two_releases(tmp_path, signing_keys)
    guard_boot(root, run)
    assert guard_poll(root, run, HEALTH_TIMEOUT_S - 1) is HealthAction.NONE
    assert guard_poll(root, run, HEALTH_TIMEOUT_S) is HealthAction.ROLL_BACK
    assert link_version(root, "current") == "1.0"
    state = read_state(root)
    assert state.phase is UpdatePhase.ROLLED_BACK
    assert state.version == "2.0"
    assert state.reason is not None
    assert "120" in state.reason
    # After the reboot the old version simply runs; the failed one is not retried.
    assert guard_boot(root, run).action is BootAction.START_CURRENT
    assert link_version(root, "current") == "1.0"


def test_crash_loop_rolls_back_before_the_application_starts(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    root, run = _two_releases(tmp_path, signing_keys)
    # Power is cut during every trial boot; no health report ever arrives.
    for expected_count in range(1, MAX_TRIAL_BOOTS + 1):
        assert guard_boot(root, run).action is BootAction.START_TRIAL
        assert read_state(root).boot_count == expected_count
        assert link_version(root, "current") == "2.0"
    assert guard_boot(root, run).action is BootAction.ROLL_BACK
    assert link_version(root, "current") == "1.0"
    assert read_state(root).phase is UpdatePhase.ROLLED_BACK


def test_stale_healthy_flag_does_not_count(tmp_path: Path, signing_keys: KeyPair) -> None:
    root, run = _two_releases(tmp_path, signing_keys)
    report_healthy(run)  # left over from an earlier boot (cannot happen on tmpfs, but be safe)
    guard_boot(root, run)
    assert guard_poll(root, run, 10.0) is HealthAction.NONE


def test_manual_rollback_and_missing_previous(tmp_path: Path, signing_keys: KeyPair) -> None:
    root, run = _two_releases(tmp_path, signing_keys)
    guard_boot(root, run)
    report_healthy(run)
    guard_poll(root, run, 40.0)
    assert rollback(root, "misbehaves") == "1.0"
    assert read_state(root).reason == "misbehaves"
    with pytest.raises(StateError, match="no complete previous"):
        rollback(root, "again")  # previous is the running release now
    (root / "previous").unlink()
    with pytest.raises(StateError, match="no complete previous"):
        rollback(root, "x")


def test_a_fifo_in_place_of_the_state_file_does_not_block(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "update-state.json")
    with within():
        assert read_state(tmp_path) == UpdateState()
