# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The few root actions of the device, started through systemd and polkit.

The service runs as an unprivileged user without capabilities. What needs root
is a fixed action of ``tip-action@.service`` (see ``image/README.md``, section
"Privileges"): the service runs ``systemctl start --wait tip-action@<action>.service``
and polkit allows exactly the listed names. This module builds those command
lines and runs them through an injectable runner, so everything is testable
without systemd.

Actions used here: ``data-rw`` and ``data-ro`` (remount the data partition),
``hostname-<label>`` (set the host name), ``clock-<seconds>`` (set the system
clock; the sandbox forbids the service to do it itself) and ``reboot``. The
Wi-Fi regulatory domain and the real-time clock actions are reached through
the wrappers on the service's ``PATH`` and are not started from here.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
from collections.abc import Iterator
from datetime import datetime
from typing import Final

from track_id_printer.update.commands import CommandRunner, run_command

_LOGGER = logging.getLogger(__name__)

ACTION_TIMEOUT_S: Final = 60.0
"""Longest a root action may take (a remount or a host name change takes milliseconds)."""

HOST_LABEL: Final = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
"""A host name label as RFC 1123 allows it, in lower case (1 to 63 characters)."""

_FIXED_ACTIONS: Final = frozenset({"data-rw", "data-ro", "reboot"})
_HOSTNAME_PREFIX: Final = "hostname-"
_CLOCK_PREFIX: Final = "clock-"
CLOCK_SECONDS: Final = re.compile(r"[0-9]{10}")
"""Seconds since the epoch as the clock action takes them (2001 to 2286)."""


class PrivilegedActionError(OSError):
    """A root action failed; an :class:`OSError` so that a failed save is reported as one."""


def is_host_label(name: str) -> bool:
    """Whether ``name`` is a valid host name label (RFC 1123, lower case, 1 to 63 characters)."""
    return HOST_LABEL.fullmatch(name) is not None


def action_unit(action: str) -> str:
    """Return the unit name of ``action``; raise :class:`ValueError` for an unknown action."""
    if action not in _FIXED_ACTIONS:
        name = action.removeprefix(_HOSTNAME_PREFIX)
        seconds = action.removeprefix(_CLOCK_PREFIX)
        is_host_name = action.startswith(_HOSTNAME_PREFIX) and is_host_label(name)
        is_clock = action.startswith(_CLOCK_PREFIX) and CLOCK_SECONDS.fullmatch(seconds)
        if not (is_host_name or is_clock):
            raise ValueError(f"not a privileged action: {action!r}")
    return f"tip-action@{action}.service"


class PrivilegedActions:
    """Starts the root actions of the image."""

    def __init__(self, runner: CommandRunner = run_command) -> None:
        """Use ``runner`` for ``systemctl`` (replaced in tests)."""
        self._runner = runner

    def start_command(self, action: str, *, wait: bool = True) -> list[str]:
        """Return the command line that runs ``action``; ``wait`` returns its exit status."""
        return [
            "systemctl",
            "start",
            "--no-ask-password",
            "--wait" if wait else "--no-block",
            action_unit(action),
        ]

    def run(self, action: str, *, wait: bool = True) -> None:
        """Run ``action``; raise :class:`PrivilegedActionError` if it fails."""
        result = self._runner(self.start_command(action, wait=wait), ACTION_TIMEOUT_S)
        if result.returncode != 0:
            raise PrivilegedActionError(f"{action} failed: {result.tail() or result.returncode}")

    def set_hostname(self, name: str) -> None:
        """Set the system host name to ``name`` (a lower-case label)."""
        self.run(f"{_HOSTNAME_PREFIX}{name}")

    def set_clock(self, moment: datetime) -> None:
        """Set the system clock to ``moment`` (timezone-aware), to the second."""
        if moment.tzinfo is None:
            raise ValueError("the time must carry a time zone")
        self.run(f"{_CLOCK_PREFIX}{int(moment.timestamp())}")

    def reboot(self) -> None:
        """Reboot the device; returns when the request is queued, not when it is done."""
        self.run("reboot", wait=False)


class DataPartition:
    """Makes ``/data`` writable while something writes (the settings store hooks).

    The partition is read-only in normal operation. Writers nest: the first one
    remounts read-write, the last one remounts read-only again, so a settings
    save during an update does not pull the ground away from the update. A
    failure to go read-only again is logged, not raised: the data are written
    and the partition merely stays writable until the next write.
    """

    def __init__(self, actions: PrivilegedActions) -> None:
        """Create the helper; the partition is assumed to be read-only."""
        self._actions = actions
        self._lock = threading.Lock()
        self._writers = 0

    def before_write(self) -> None:
        """Remount read-write if no other writer has; raises if that fails."""
        with self._lock:
            if self._writers == 0:
                self._actions.run("data-rw")
            self._writers += 1

    def after_write(self) -> None:
        """Remount read-only when the last writer is done."""
        with self._lock:
            if self._writers == 0:
                return
            self._writers -= 1
            if self._writers == 0:
                try:
                    self._actions.run("data-ro")
                except PrivilegedActionError:
                    _LOGGER.exception("cannot remount the data partition read-only")

    @contextlib.contextmanager
    def writable(self) -> Iterator[None]:
        """Context manager around :meth:`before_write` and :meth:`after_write`."""
        self.before_write()
        try:
            yield
        finally:
            self.after_write()
