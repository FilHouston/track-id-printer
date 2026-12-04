#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Boot guard for update trials (ADR 0015).

Standard library only, installed on the read-only root, so a bundle cannot
change it. Two commands, each run by its own systemd unit:

``boot``
    Runs before the application starts. In state ``trial`` it counts the boot;
    if the counter is already 2 (a crash loop, or power loss during the trial)
    it switches ``/data/current`` back to ``/data/previous`` before the
    application starts. It also deletes releases without ``COMPLETE``.

``watch``
    Runs next to the application. In state ``trial`` it waits for the health
    file that the application creates. When the file appears the state becomes
    ``confirmed`` and every release except ``current`` and ``previous`` is
    removed. When 120 seconds after boot have passed without it, the guard
    switches back to ``previous``, records the reason and reboots once.

The decisions are pure functions (``decide_boot``, ``decide_watch``); the rest
is file system and process handling around them. The ``/data`` partition is
read-only in normal operation, so the guard remounts it read-write for the
short moment of a change and restores the previous mode afterwards.
"""

from __future__ import annotations

import argparse
import contextlib
import enum
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

DEFAULT_DATA_DIR: Final = Path("/data")
DEFAULT_HEALTHY_FILE: Final = Path("/run/track-id-printer/healthy")
STATE_FILE_NAME: Final = "update-state.json"
STATE_SCHEMA: Final = 1

MAX_TRIAL_BOOTS: Final = 2
"""A trial whose boot counter has reached this value at boot is rolled back."""

HEALTHY_DEADLINE_S: Final = 120.0
"""Seconds after boot by which the application must have reported healthy."""

POLL_INTERVAL_S: Final = 1.0
COMMAND_TIMEOUT_S: Final = 60.0

MOUNTS_FILE: Final = Path("/proc/self/mounts")
MOUNT: Final = "/usr/bin/mount"
SYSTEMCTL: Final = "/usr/bin/systemctl"

REASON_BOOT_COUNTER: Final = "boot counter reached 2 without a healthy report"
REASON_NOT_HEALTHY: Final = "not healthy within 120 seconds after boot"
REASON_NO_PREVIOUS: Final = "no complete previous release to roll back to"


class GuardError(RuntimeError):
    """The guard could not do what it was asked to do."""


class Phase(enum.StrEnum):
    """Values of ``state`` in ``update-state.json``."""

    TRIAL = "trial"
    CONFIRMED = "confirmed"
    ROLLED_BACK = "rolled_back"
    ROLLBACK_FAILED = "rollback_failed"
    """A rollback was needed but there was no complete previous release."""


@dataclass(frozen=True, slots=True)
class UpdateState:
    """The part of ``update-state.json`` the guard reads and writes."""

    phase: Phase
    old_version: str = ""
    new_version: str = ""
    boot_count: int = 0
    reason: str | None = None


class BootAction(enum.Enum):
    """What the guard does at boot."""

    NONE = "none"
    COUNT_BOOT = "count_boot"
    ROLLBACK = "rollback"


@dataclass(frozen=True, slots=True)
class BootDecision:
    """Result of :func:`decide_boot`."""

    action: BootAction
    state: UpdateState | None = None
    """The state to write for ``COUNT_BOOT``; ``None`` otherwise."""


class WatchAction(enum.Enum):
    """What the watcher does next."""

    NOTHING = "nothing"
    WAIT = "wait"
    CONFIRM = "confirm"
    ROLLBACK = "rollback"


# --- pure decisions ----------------------------------------------------------------------------


def parse_state(document: Mapping[str, Any] | None) -> UpdateState | None:
    """Return the state in ``document``, or ``None`` if it is missing or not understood.

    A state the guard does not understand never causes a rollback: the safe
    default is to start the version that ``current`` points to.
    """
    if document is None:
        return None
    try:
        phase = Phase(document["state"])
    except (KeyError, ValueError):
        return None
    boot_count = document.get("boot_count", 0)
    old_version = document.get("old_version", "")
    new_version = document.get("new_version", "")
    reason = document.get("reason")
    if isinstance(boot_count, bool) or not isinstance(boot_count, int) or boot_count < 0:
        return None
    if not isinstance(old_version, str) or not isinstance(new_version, str):
        return None
    if reason is not None and not isinstance(reason, str):
        return None
    return UpdateState(phase, old_version, new_version, boot_count, reason)


def merge_state(document: Mapping[str, Any] | None, state: UpdateState) -> dict[str, Any]:
    """Return ``document`` with the guard's fields replaced; other fields are kept."""
    merged: dict[str, Any] = dict(document or {})
    merged.update(
        schema=STATE_SCHEMA,
        state=state.phase.value,
        old_version=state.old_version,
        new_version=state.new_version,
        boot_count=state.boot_count,
        reason=state.reason,
    )
    return merged


def decide_boot(state: UpdateState | None) -> BootDecision:
    """Decide at boot, before the application starts (ADR 0015, "Trial boot")."""
    if state is None or state.phase is not Phase.TRIAL:
        return BootDecision(BootAction.NONE)
    if state.boot_count >= MAX_TRIAL_BOOTS:
        return BootDecision(BootAction.ROLLBACK)
    return BootDecision(BootAction.COUNT_BOOT, replace(state, boot_count=state.boot_count + 1))


def decide_watch(state: UpdateState | None, *, healthy: bool, uptime_s: float) -> WatchAction:
    """Decide while the application runs (ADR 0015, "Trial boot" and "Rollback")."""
    if state is None or state.phase is not Phase.TRIAL:
        return WatchAction.NOTHING
    if healthy:
        return WatchAction.CONFIRM
    if uptime_s >= HEALTHY_DEADLINE_S:
        return WatchAction.ROLLBACK
    return WatchAction.WAIT


def confirmed_state(state: UpdateState) -> UpdateState:
    """Return the state after the application reported healthy."""
    return replace(state, phase=Phase.CONFIRMED, reason=None)


def rolled_back_state(state: UpdateState, reason: str, *, switched: bool) -> UpdateState:
    """Return the state after a rollback; ``switched`` tells whether ``current`` changed."""
    phase = Phase.ROLLED_BACK if switched else Phase.ROLLBACK_FAILED
    return replace(state, phase=phase, reason=reason if switched else REASON_NO_PREVIOUS)


def releases_to_remove(
    releases: Mapping[str, bool], keep: Collection[str], *, only_incomplete: bool
) -> list[str]:
    """Return the names of releases to delete.

    ``releases`` maps each directory name below ``releases/`` to whether it has
    a ``COMPLETE`` marker. Names in ``keep`` are never returned.
    """
    return sorted(
        name
        for name, complete in releases.items()
        if name not in keep and not (only_incomplete and complete)
    )


def mount_is_read_only(mounts: str, mount_point: Path) -> bool | None:
    """Return whether ``mount_point`` is mounted read-only in ``/proc/self/mounts`` text.

    ``None`` if it is not listed. The last matching line wins.
    """
    result: bool | None = None
    for line in mounts.splitlines():
        fields = line.split()
        if len(fields) >= 4 and fields[1] == str(mount_point):
            result = "ro" in fields[3].split(",")
    return result


# --- file system -------------------------------------------------------------------------------


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def read_document(path: Path) -> dict[str, Any] | None:
    """Read the state file; ``None`` if it is missing, unreadable or not a JSON object."""
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def write_document(path: Path, document: Mapping[str, Any]) -> None:
    """Write ``document`` as temporary file, ``fsync``, rename, ``fsync`` of the directory."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(document, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        Path(temporary).replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            Path(temporary).unlink()
        raise
    _fsync_directory(path.parent)


def link_release_name(data_dir: Path, link: str) -> str | None:
    """Return the release that ``data_dir/link`` points to, or ``None`` if it is no symlink."""
    try:
        return (data_dir / link).readlink().name
    except OSError:
        return None


def list_releases(data_dir: Path) -> dict[str, bool]:
    """Map every directory below ``releases/`` to whether it contains ``COMPLETE``."""
    try:
        entries = sorted((data_dir / "releases").iterdir())
    except OSError:
        return {}
    return {
        entry.name: (entry / "COMPLETE").is_file()
        for entry in entries
        if entry.is_dir() and not entry.is_symlink()
    }


def switch_current(data_dir: Path, release: str) -> None:
    """Point ``current`` at ``releases/<release>`` atomically.

    A new symlink is created beside ``current`` and renamed over it with
    ``rename(2)``, then the directory is ``fsync``-ed, so ``current`` always
    points to a complete release.
    """
    temporary = data_dir / "current.new"
    with contextlib.suppress(FileNotFoundError):
        temporary.unlink()
    temporary.symlink_to(Path("releases") / release)
    temporary.replace(data_dir / "current")
    _fsync_directory(data_dir)


def roll_back(data_dir: Path) -> bool:
    """Switch ``current`` to ``previous``; return ``False`` if there is no complete previous."""
    previous = link_release_name(data_dir, "previous")
    if previous is None or not list_releases(data_dir).get(previous, False):
        return False
    switch_current(data_dir, previous)
    return True


def remove_releases(data_dir: Path, names: Sequence[str]) -> None:
    """Delete the named release directories."""
    for name in names:
        shutil.rmtree(data_dir / "releases" / name, ignore_errors=True)
    if names:
        _fsync_directory(data_dir / "releases")


# --- processes ---------------------------------------------------------------------------------

Runner = Callable[[Sequence[str]], int]
"""Runs a command (never through a shell) and returns its exit status."""


def run_command(args: Sequence[str]) -> int:
    """Run ``args`` and return the exit status; a missing program or a timeout is a failure."""
    try:
        return subprocess.run(  # noqa: S603  # fixed argument list, no shell
            list(args), check=False, timeout=COMMAND_TIMEOUT_S
        ).returncode
    except (OSError, subprocess.TimeoutExpired):
        return -1


def read_uptime() -> float:
    """Seconds since boot."""
    return float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])


@contextlib.contextmanager
def data_writable(data_dir: Path, runner: Runner, *, remount: bool) -> Iterator[None]:
    """Make ``data_dir`` writable for the block; restore read-only afterwards.

    If the partition was already read-write on entry (the application is
    saving settings), it is left that way.
    """
    if not remount:
        yield
        return
    try:
        mounts = MOUNTS_FILE.read_text(encoding="utf-8")
    except OSError:
        mounts = ""
    was_read_only = mount_is_read_only(mounts, data_dir) is not False
    if was_read_only and runner([MOUNT, "-o", "remount,rw", str(data_dir)]) != 0:
        raise GuardError(f"cannot remount {data_dir} read-write")
    try:
        yield
    finally:
        if was_read_only:
            runner([MOUNT, "-o", "remount,ro", str(data_dir)])


# --- commands ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Environment:
    """Everything the commands touch, so tests can point them at a temporary directory."""

    data_dir: Path = DEFAULT_DATA_DIR
    healthy_file: Path = DEFAULT_HEALTHY_FILE
    remount: bool = True
    runner: Runner = run_command
    uptime: Callable[[], float] = read_uptime
    sleep: Callable[[float], None] = time.sleep

    @property
    def state_file(self) -> Path:
        """Location of ``update-state.json``."""
        return self.data_dir / STATE_FILE_NAME

    def writable(self) -> contextlib.AbstractContextManager[None]:
        """Context in which ``data_dir`` is writable."""
        return data_writable(self.data_dir, self.runner, remount=self.remount)


def _keep_names(data_dir: Path) -> set[str]:
    names = (link_release_name(data_dir, "current"), link_release_name(data_dir, "previous"))
    return {name for name in names if name is not None}


def run_boot(env: Environment) -> int:
    """Boot-time decision; see the module docstring."""
    document = read_document(env.state_file)
    state = parse_state(document)
    decision = decide_boot(state)
    stale = releases_to_remove(
        list_releases(env.data_dir), _keep_names(env.data_dir), only_incomplete=True
    )
    if decision.action is BootAction.NONE and not stale:
        return 0
    with env.writable():
        remove_releases(env.data_dir, stale)
        if decision.action is BootAction.COUNT_BOOT and decision.state is not None:
            write_document(env.state_file, merge_state(document, decision.state))
        elif decision.action is BootAction.ROLLBACK and state is not None:
            switched = roll_back(env.data_dir)
            rolled = rolled_back_state(state, REASON_BOOT_COUNTER, switched=switched)
            write_document(env.state_file, merge_state(document, rolled))
    return 0


def run_watch(env: Environment) -> int:
    """Wait for the health report of a trial boot; see the module docstring."""
    document = read_document(env.state_file)
    state = parse_state(document)
    while True:
        action = decide_watch(state, healthy=env.healthy_file.exists(), uptime_s=env.uptime())
        if action is not WatchAction.WAIT:
            break
        env.sleep(POLL_INTERVAL_S)
    if state is None or action is WatchAction.NOTHING:
        return 0
    with env.writable():
        if action is WatchAction.CONFIRM:
            write_document(env.state_file, merge_state(document, confirmed_state(state)))
            remove_releases(
                env.data_dir,
                releases_to_remove(
                    list_releases(env.data_dir), _keep_names(env.data_dir), only_incomplete=False
                ),
            )
            return 0
        switched = roll_back(env.data_dir)
        rolled = rolled_back_state(state, REASON_NOT_HEALTHY, switched=switched)
        write_document(env.state_file, merge_state(document, rolled))
    if switched:
        env.runner([SYSTEMCTL, "reboot"])  # once: the state is no longer ``trial``
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser."""
    parser = argparse.ArgumentParser(description="Boot guard for update trials (ADR 0015).")
    parser.add_argument("command", choices=("boot", "watch"))
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--healthy-file", type=Path, default=DEFAULT_HEALTHY_FILE)
    parser.add_argument(
        "--no-remount", action="store_true", help="do not remount the data directory (development)"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface and return the exit status."""
    args = build_parser().parse_args(argv)
    env = Environment(
        data_dir=args.data_dir, healthy_file=args.healthy_file, remount=not args.no_remount
    )
    try:
        return run_boot(env) if args.command == "boot" else run_watch(env)
    except (GuardError, OSError) as error:
        print(f"boot-guard: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
