# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The tests run against the code of their own checkout.

A virtual environment may hold an editable install of a different checkout
(for example the main working tree while the tests run in a git worktree).
Without these guards the tests would silently exercise that other code.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import track_id_printer
from conftest import SRC


def test_tests_import_the_code_of_this_checkout() -> None:
    assert Path(track_id_printer.__file__).resolve().is_relative_to(SRC)


def test_subprocesses_import_the_code_of_this_checkout() -> None:
    output = subprocess.run(  # fixed arguments, no shell
        [sys.executable, "-c", "import track_id_printer; print(track_id_printer.__file__)"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert Path(output).resolve().is_relative_to(SRC)
