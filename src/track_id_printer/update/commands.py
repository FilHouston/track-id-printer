# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Running external programs (OpenSSL, Python, pip) through an injectable runner."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

TAIL_CHARS = 400
"""How much of a command's output ends up in an error message."""


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Outcome of one command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""

    def tail(self) -> str:
        """Return the end of the output for error messages."""
        text = (self.stderr or self.stdout).strip()
        return text[-TAIL_CHARS:]


CommandRunner = Callable[[Sequence[str], float], CommandResult]
"""Runs an argument list (never through a shell) with a timeout in seconds."""


def run_command(args: Sequence[str], timeout_s: float) -> CommandResult:
    """Run ``args`` without a shell; a missing program or a timeout counts as failure."""
    try:
        completed = subprocess.run(  # noqa: S603  # list arguments, no shell
            list(args),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except OSError as error:
        return CommandResult(-1, stderr=f"cannot start {args[0]}: {error}")
    except subprocess.TimeoutExpired:
        return CommandResult(-1, stderr=f"{args[0]} timed out after {timeout_s:g} s")
    return CommandResult(completed.returncode, completed.stdout, completed.stderr)
