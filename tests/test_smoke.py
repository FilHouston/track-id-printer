# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Smoke tests: the package and all planned subpackages import cleanly."""

from __future__ import annotations

import importlib

import pytest

import track_id_printer
from track_id_printer.__main__ import main

SUBPACKAGES = [
    "prodj",
    "library",
    "sources",
    "selection",
    "ticket",
    "printer",
    "hardware",
    "setup_ui",
]


def test_version_is_set() -> None:
    assert isinstance(track_id_printer.__version__, str)
    assert track_id_printer.__version__


@pytest.mark.parametrize("name", SUBPACKAGES)
def test_subpackage_imports(name: str) -> None:
    module = importlib.import_module(f"track_id_printer.{name}")
    assert module.__doc__


def test_cli_without_arguments_succeeds() -> None:
    assert main([]) == 0


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert track_id_printer.__version__ in capsys.readouterr().out
