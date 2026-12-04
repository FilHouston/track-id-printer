# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hardware clock access through ``hwclock``.

The DS3231 is handled by the kernel RTC driver (ADR 0008); this module never
touches I2C. It only runs ``hwclock`` (from util-linux), which needs root.
Commands go through an injectable runner so tests never start a process.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

HWCLOCK = "hwclock"


class RtcError(RuntimeError):
    """The hardware clock could not be read or set."""


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Outcome of a finished command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


CommandRunner = Callable[[Sequence[str]], CommandResult]
"""Runs a command; raises :class:`FileNotFoundError` if the program does not exist."""


def run_command(args: Sequence[str]) -> CommandResult:
    """Run ``args`` without a shell and capture its output (default runner)."""
    completed = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        list(args), capture_output=True, text=True, check=False, timeout=30
    )
    return CommandResult(completed.returncode, completed.stdout, completed.stderr)


class RealTimeClock(Protocol):
    """Moves the time between the hardware clock and the system clock."""

    def load_system_time(self) -> None:
        """Set the system clock from the hardware clock (at boot)."""
        ...

    def store_system_time(self) -> None:
        """Write the system clock to the hardware clock (after NTP sync)."""
        ...


class HwClock:
    """:class:`RealTimeClock` backed by the ``hwclock`` command."""

    def __init__(self, runner: CommandRunner = run_command, command: str = HWCLOCK) -> None:
        """Create a clock; ``runner`` executes the command."""
        self._runner = runner
        self._command = command

    def load_system_time(self) -> None:
        """Run ``hwclock --hctosys``."""
        self._run("--hctosys")

    def store_system_time(self) -> None:
        """Run ``hwclock --systohc``."""
        self._run("--systohc")

    def _run(self, option: str) -> None:
        args = (self._command, option)
        text = " ".join(args)
        try:
            result = self._runner(args)
        except FileNotFoundError as error:
            raise RtcError(
                f"'{self._command}' not found; install util-linux and run on the device"
            ) from error
        except (OSError, subprocess.SubprocessError) as error:
            raise RtcError(f"'{text}' could not be run: {error}") from error
        if result.returncode != 0:
            detail = result.stderr.strip() or "no error output"
            raise RtcError(f"'{text}' failed with exit code {result.returncode}: {detail}")
