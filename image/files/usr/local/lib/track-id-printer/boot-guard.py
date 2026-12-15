#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Boot guard for update trials (ADR 0015): the root-only part around ``update/state.py``.

All decisions and state handling (state file, symlink switch, health flag,
rollback) are in ``tip_update_state``, a verbatim copy of
``src/track_id_printer/update/state.py`` that the image build installs next to
this script. It is imported from this script's own directory, never from
``/data``: a bundle can replace files there, and the guard must stay outside
what a bundle can change. Standard library only.

This script adds what needs root:

``boot``
    Runs before the application starts. In a trial it remounts ``/data``
    read-write, calls ``guard_boot`` (count the boot, or roll back at a counter
    of 2) and restores read-only. Outside a trial nothing is written.

``watch``
    Runs next to the application. While a trial runs it polls; when the
    application reported healthy (``<run dir>/healthy``) or the deadline passed,
    it remounts ``/data`` read-write, calls ``guard_poll`` (confirm and prune, or
    roll back) and reboots once after a rollback.
"""

from __future__ import annotations

import argparse
import contextlib
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

# The vendored module lives next to this file, not on the data partition.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tip_update_state as state

POLL_INTERVAL_S: Final = 1.0
COMMAND_TIMEOUT_S: Final = 60.0

MOUNTS_FILE: Final = Path("/proc/self/mounts")
MOUNT: Final = "/usr/bin/mount"
REMOUNT: Final = (MOUNT, "--options-source=disable", "-o")
"""Remount without the options of /etc/fstab, whose "ro" would otherwise win."""
SYSTEMCTL: Final = "/usr/bin/systemctl"


class GuardError(RuntimeError):
    """The guard could not do what it was asked to do."""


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
    """Return the seconds since boot."""
    return float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])


def mount_is_read_only(mounts: str, mount_point: Path) -> bool | None:
    """Return whether ``mount_point`` is read-only in ``/proc/self/mounts`` text.

    ``None`` if it is not listed. The last matching line wins.
    """
    result: bool | None = None
    for line in mounts.splitlines():
        fields = line.split()
        if len(fields) >= 4 and fields[1] == str(mount_point):
            result = "ro" in fields[3].split(",")
    return result


def restore_read_only(data_dir: Path, runner: Runner) -> None:
    """Make the file system of ``data_dir`` read-only, leaving the mount point writable.

    A plain ``remount,ro`` also sets the read-only flag of the mount point, and
    that reaches the application's mount namespace (``ProtectSystem=strict``):
    its writes would then fail with EROFS until the next boot, although its own
    ``data-rw`` action remounts the file system read-write. So the mount point
    is made writable again with ``remount,bind,rw``, as ``privileged-action
    data-ro`` does. Failures are reported, not raised: the write is done.
    """
    if runner([*REMOUNT, "remount,ro", str(data_dir)]) != 0:
        print(f"boot-guard: cannot remount {data_dir} read-only", file=sys.stderr)
        return
    if runner([*REMOUNT, "remount,bind,rw", str(data_dir)]) != 0:
        print(f"boot-guard: cannot make the mount point {data_dir} writable", file=sys.stderr)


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
    if was_read_only and runner([*REMOUNT, "remount,rw", str(data_dir)]) != 0:
        raise GuardError(f"cannot remount {data_dir} read-write")
    try:
        yield
    finally:
        if was_read_only:
            restore_read_only(data_dir, runner)


@dataclass(frozen=True, slots=True)
class Environment:
    """Everything the commands touch, so tests can point them at a temporary directory."""

    root: Path = state.DEFAULT_ROOT
    run_dir: Path = state.DEFAULT_RUN_DIR
    remount: bool = True
    runner: Runner = run_command
    uptime: Callable[[], float] = read_uptime
    sleep: Callable[[float], None] = time.sleep

    def writable(self) -> contextlib.AbstractContextManager[None]:
        """Return a context in which ``root`` is writable."""
        return data_writable(self.root, self.runner, remount=self.remount)


def run_boot(env: Environment) -> int:
    """Boot-time step; see the module docstring."""
    if state.read_state(env.root).phase is state.UpdatePhase.TRIAL:
        with env.writable():
            state.guard_boot(env.root, env.run_dir)
    else:
        # What guard_boot does besides writing: forget a stale health flag.
        (env.run_dir / state.HEALTHY_FLAG).unlink(missing_ok=True)
    return 0


def run_watch(env: Environment) -> int:
    """Watch a trial boot; see the module docstring."""
    while True:
        current = state.read_state(env.root)
        if current.phase is not state.UpdatePhase.TRIAL:
            return 0
        uptime = env.uptime()
        action = state.decide_health(
            current,
            uptime_s=uptime,
            healthy=(env.run_dir / state.HEALTHY_FLAG).exists(),
            previous_usable=state.previous_usable(env.root),
        )
        if action is not state.HealthAction.NONE:
            break
        env.sleep(POLL_INTERVAL_S)
    with env.writable():
        result = state.guard_poll(env.root, env.run_dir, uptime)
    if result is state.HealthAction.ROLL_BACK:
        env.runner([SYSTEMCTL, "reboot"])  # once: the state is no longer a trial
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser."""
    parser = argparse.ArgumentParser(description="Boot guard for update trials (ADR 0015).")
    parser.add_argument("command", choices=("boot", "watch"))
    parser.add_argument("--data-dir", type=Path, default=state.DEFAULT_ROOT)
    parser.add_argument("--run-dir", type=Path, default=state.DEFAULT_RUN_DIR)
    parser.add_argument(
        "--no-remount", action="store_true", help="do not remount the data directory (development)"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface and return the exit status."""
    args = build_parser().parse_args(argv)
    env = Environment(root=args.data_dir, run_dir=args.run_dir, remount=not args.no_remount)
    try:
        return run_boot(env) if args.command == "boot" else run_watch(env)
    except (GuardError, state.StateError, OSError) as error:
        print(f"boot-guard: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
