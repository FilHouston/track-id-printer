# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Trial boot, health report and rollback of ADR 0015.

The decisions are pure functions of the update state (:func:`decide_boot`,
:func:`decide_health`). The thin I/O layer below them (state file, symlinks,
healthy flag) uses only the standard library and imports nothing from this
package, so the boot guard on the read-only image can vendor this file
verbatim or mirror it. A guard must not import it from the data partition,
because a bundle may replace that copy and the guard is outside what a bundle
can change.

Boot counter: the update writes ``trial`` with counter 0. Every boot in the
trial increments it; at a boot that finds the counter already at
:data:`MAX_TRIAL_BOOTS` the guard rolls back before starting the application.
"""

from __future__ import annotations

import enum
import json
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

DEFAULT_ROOT: Final = Path("/data")
DEFAULT_RUN_DIR: Final = Path("/run/track-id-printer")

STATE_FILE: Final = "update-state.json"
RELEASES_DIR: Final = "releases"
COMPLETE_MARKER: Final = "COMPLETE"
HEALTHY_FLAG: Final = "healthy"

HEALTH_TIMEOUT_S: Final = 120.0
"""Seconds after boot within which the application must report healthy."""
MAX_TRIAL_BOOTS: Final = 2
HEALTHY_RUN_S: Final = 30.0
"""The application reports healthy after its main loop ran this long without error."""

_STATE_FORMAT: Final = 1
_SAFE_VERSION: Final = re.compile(r"[0-9][0-9A-Za-z.]{0,63}")
_MAX_STATE_BYTES: Final = 16 * 1024


class UpdatePhase(enum.Enum):
    """States of the update state machine."""

    CONFIRMED = "confirmed"
    TRIAL = "trial"
    ROLLED_BACK = "rolled_back"


@dataclass(frozen=True, slots=True)
class UpdateState:
    """Content of ``update-state.json``.

    ``version`` is the release that was installed last (in a trial: the one on
    trial, after a rollback: the one that failed); ``previous_version`` is the
    release to fall back to.
    """

    phase: UpdatePhase = UpdatePhase.CONFIRMED
    version: str | None = None
    previous_version: str | None = None
    boot_count: int = 0
    reason: str | None = None


class BootAction(enum.Enum):
    """What the guard does at boot."""

    START_CURRENT = "start_current"
    START_TRIAL = "start_trial"
    ROLL_BACK = "roll_back"


@dataclass(frozen=True, slots=True)
class BootDecision:
    """Outcome of :func:`decide_boot`: the action and the state to write first."""

    action: BootAction
    state: UpdateState
    reason: str | None = None


class HealthAction(enum.Enum):
    """What the guard does while it watches a trial boot."""

    NONE = "none"
    CONFIRM = "confirm"
    ROLL_BACK = "roll_back"


# --- Pure decisions --------------------------------------------------------------------------


def begin_trial(version: str, previous_version: str) -> UpdateState:
    """State written by an update after the switch: trial, boot counter 0."""
    return UpdateState(UpdatePhase.TRIAL, version, previous_version, 0, None)


def confirm(state: UpdateState) -> UpdateState:
    """Mark the trial as succeeded."""
    return replace(state, phase=UpdatePhase.CONFIRMED, boot_count=0, reason=None)


def rolled_back(state: UpdateState, reason: str) -> UpdateState:
    """Record that the version in ``state`` failed and why (the status page shows it)."""
    return replace(state, phase=UpdatePhase.ROLLED_BACK, boot_count=0, reason=reason)


def decide_boot(state: UpdateState, *, previous_usable: bool) -> BootDecision:
    """Decide what to do at boot, before the application starts."""
    if state.phase is not UpdatePhase.TRIAL:
        return BootDecision(BootAction.START_CURRENT, state)
    if state.boot_count >= MAX_TRIAL_BOOTS:
        if previous_usable:
            reason = f"trial boot {state.boot_count + 1}: crash loop or power loss during trial"
            return BootDecision(BootAction.ROLL_BACK, state, reason)
        # Nothing to fall back to: stop watching instead of looping forever.
        reason = "no previous release to roll back to"
        return BootDecision(
            BootAction.START_CURRENT, replace(confirm(state), reason=reason), reason
        )
    return BootDecision(BootAction.START_TRIAL, replace(state, boot_count=state.boot_count + 1))


def decide_health(
    state: UpdateState,
    *,
    uptime_s: float,
    healthy: bool,
    previous_usable: bool,
    timeout_s: float = HEALTH_TIMEOUT_S,
) -> HealthAction:
    """Decide while the guard watches a trial boot, ``uptime_s`` seconds after boot."""
    if state.phase is not UpdatePhase.TRIAL:
        return HealthAction.NONE
    if healthy:
        return HealthAction.CONFIRM
    if uptime_s >= timeout_s and previous_usable:
        return HealthAction.ROLL_BACK
    return HealthAction.NONE


# --- Files -----------------------------------------------------------------------------------


class StateError(RuntimeError):
    """A release or link is missing or invalid."""


def fsync_directory(directory: Path) -> None:
    """Make renames and creations in ``directory`` durable."""
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path: Path, data: bytes) -> None:
    """Replace ``path`` by ``data``: temporary file, ``fsync``, rename, directory ``fsync``."""
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=directory, prefix=f".{path.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temp.replace(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    fsync_directory(directory)


def is_safe_version(version: str) -> bool:
    """Tell whether ``version`` can be a release directory name."""
    return _SAFE_VERSION.fullmatch(version) is not None


def release_dir(root: Path, version: str) -> Path:
    """Directory of a release; refuses names that are not plain versions."""
    if not is_safe_version(version):
        raise StateError(f"invalid release name: {version!r}")
    return root / RELEASES_DIR / version


def is_complete(root: Path, version: str) -> bool:
    """Tell whether the release exists and carries the ``COMPLETE`` marker."""
    return (release_dir(root, version) / COMPLETE_MARKER).is_file()


def read_state(root: Path) -> UpdateState:
    """Read the state file; a missing or unreadable file means ``confirmed``, no versions."""
    try:
        # Non-blocking, so that a FIFO in place of the file cannot stall the
        # boot; anything but a regular file counts as unreadable.
        fd = os.open(root / STATE_FILE, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return UpdateState()
            raw = handle.read(_MAX_STATE_BYTES + 1)
        if len(raw) > _MAX_STATE_BYTES:
            return UpdateState()
        data = json.loads(raw.decode("utf-8"))
        if data.get("format") != _STATE_FORMAT:
            return UpdateState()
        boot_count = data["boot_count"]
        if isinstance(boot_count, bool) or not isinstance(boot_count, int) or boot_count < 0:
            return UpdateState()
        fields = (data["version"], data["previous_version"], data["reason"])
        if any(item is not None and not isinstance(item, str) for item in fields):
            return UpdateState()
        return UpdateState(
            UpdatePhase(data["phase"]),
            data["version"],
            data["previous_version"],
            boot_count,
            data["reason"],
        )
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return UpdateState()


def write_state(root: Path, state: UpdateState) -> None:
    """Write the state file atomically."""
    document = {
        "format": _STATE_FORMAT,
        "phase": state.phase.value,
        "version": state.version,
        "previous_version": state.previous_version,
        "boot_count": state.boot_count,
        "reason": state.reason,
    }
    atomic_write(root / STATE_FILE, (json.dumps(document, indent=2) + "\n").encode("ascii"))


def link_version(root: Path, name: str) -> str | None:
    """Return the version a ``current`` or ``previous`` link points to, or ``None``."""
    try:
        target = (root / name).readlink()
    except OSError:
        return None
    path = Path(target)
    if path.parent != Path(RELEASES_DIR) or not is_safe_version(path.name):
        return None
    return path.name


def switch_link(root: Path, name: str, version: str) -> None:
    """Point ``root/name`` at ``releases/<version>``: new link beside it, then ``rename(2)``."""
    release_dir(root, version)  # validates the name
    temp = root / f".{name}.new"
    temp.unlink(missing_ok=True)
    temp.symlink_to(f"{RELEASES_DIR}/{version}")
    try:
        temp.replace(root / name)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    fsync_directory(root)


def previous_usable(root: Path) -> bool:
    """Tell whether ``previous`` points to a complete release other than ``current``."""
    previous = link_version(root, "previous")
    return (
        previous is not None
        and previous != link_version(root, "current")
        and is_complete(root, previous)
    )


def rollback(root: Path, reason: str) -> str:
    """Switch ``current`` back to ``previous`` and record ``reason``; returns the new version."""
    previous = link_version(root, "previous")
    if not previous_usable(root) or previous is None:
        raise StateError("no complete previous release to roll back to")
    state = read_state(root)
    failed = link_version(root, "current")
    switch_link(root, "current", previous)
    write_state(
        root,
        rolled_back(
            replace(state, version=failed or state.version, previous_version=previous), reason
        ),
    )
    return previous


def prune_releases(root: Path) -> None:
    """Delete every release except ``current`` and ``previous`` (also incomplete ones)."""
    releases = root / RELEASES_DIR
    if not releases.is_dir():
        return
    keep = {link_version(root, "current"), link_version(root, "previous")}
    for entry in releases.iterdir():
        if entry.name in keep:
            continue
        if entry.is_symlink() or not entry.is_dir():
            entry.unlink()
        else:
            shutil.rmtree(entry)
    fsync_directory(releases)


# --- Guard and service entry points ----------------------------------------------------------


def report_healthy(run_dir: Path = DEFAULT_RUN_DIR) -> None:
    """Signal the guard that the application runs fine (called by the device service)."""
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / HEALTHY_FLAG).touch()


def guard_boot(root: Path, run_dir: Path = DEFAULT_RUN_DIR) -> BootDecision:
    """Run the boot step of the guard: count the boot and roll back if the decision says so."""
    (run_dir / HEALTHY_FLAG).unlink(missing_ok=True)
    decision = decide_boot(read_state(root), previous_usable=previous_usable(root))
    if decision.action is BootAction.ROLL_BACK:
        rollback(root, decision.reason or "rollback")
    else:
        write_state(root, decision.state)
    return decision


def guard_poll(
    root: Path, run_dir: Path, uptime_s: float, *, timeout_s: float = HEALTH_TIMEOUT_S
) -> HealthAction:
    """Run one watch step of the guard; the caller reboots after ``ROLL_BACK``."""
    state = read_state(root)
    action = decide_health(
        state,
        uptime_s=uptime_s,
        healthy=(run_dir / HEALTHY_FLAG).exists(),
        previous_usable=previous_usable(root),
        timeout_s=timeout_s,
    )
    if action is HealthAction.CONFIRM:
        write_state(root, confirm(state))
        prune_releases(root)
    elif action is HealthAction.ROLL_BACK:
        rollback(root, f"not healthy within {timeout_s:g} s after boot")
    return action
