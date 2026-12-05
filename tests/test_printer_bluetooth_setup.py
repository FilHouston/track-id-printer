# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for finding and trusting the printer with bluetoothctl, through a fake runner."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from track_id_printer.printer.bluetooth_setup import (
    MAX_DEVICES,
    SCAN_SECONDS,
    BluetoothctlSetup,
    BluetoothDevice,
    BluetoothSetupError,
    FakeBluetoothSetup,
    parse_scan_output,
)
from track_id_printer.update.commands import CommandResult

# Output in the style of bluetoothctl, with colour codes and a prompt; the addresses
# are locally administered example addresses, the names are invented.
SCAN_OUTPUT = (
    "Discovery started\n"
    "\x1b[0;92m[CHG]\x1b[0m Controller 02:00:00:00:00:FF Discovering: yes\n"
    "\x1b[0;92m[NEW]\x1b[0m Device 02:00:00:00:00:01 Receipt Printer 58\n"
    "[NEW] Device 02:00:00:00:00:02 02-00-00-00-00-02\n"
    "[bluetooth]# [NEW] Device 02:00:00:00:00:03 Some Phone\n"
    "[CHG] Device 02:00:00:00:00:01 RSSI: -61\n"
    "[NEW] Device 02:00:00:00:00:04\n"
)
LIST_OUTPUT = (
    "Device 02:00:00:00:00:01 Receipt Printer 58\n"
    "Device 02:00:00:00:00:02 02-00-00-00-00-02\n"
    "Device 02:00:00:00:00:05 Known Earlier\n"
)


class Runner:
    """Records the commands and answers them from a table."""

    def __init__(self, answers: dict[str, CommandResult]) -> None:
        self.answers = answers
        self.calls: list[tuple[list[str], float]] = []

    def __call__(self, args: Sequence[str], timeout_s: float) -> CommandResult:
        self.calls.append((list(args), timeout_s))
        key = next(word for word in ("scan", "devices", "trust") if word in args)
        return self.answers[key]


def test_scan_runs_a_timed_search_then_lists_the_devices() -> None:
    runner = Runner(
        {"scan": CommandResult(0, SCAN_OUTPUT), "devices": CommandResult(0, LIST_OUTPUT)}
    )
    devices = BluetoothctlSetup(runner).scan()
    assert [call[0] for call in runner.calls] == [
        ["bluetoothctl", "--timeout", str(SCAN_SECONDS), "scan", "on"],
        ["bluetoothctl", "devices"],
    ]
    assert runner.calls[0][1] > SCAN_SECONDS  # the command may run for the whole search
    assert devices == (
        BluetoothDevice("02:00:00:00:00:05", "Known Earlier"),
        BluetoothDevice("02:00:00:00:00:01", "Receipt Printer 58"),
        BluetoothDevice("02:00:00:00:00:03", "Some Phone"),
        BluetoothDevice("02:00:00:00:00:02", ""),
        BluetoothDevice("02:00:00:00:00:04", ""),
    )


def test_change_lines_never_become_names() -> None:
    devices = parse_scan_output("[CHG] Device 02:00:00:00:00:01 RSSI: -61\n", "")
    assert devices == ()


def test_names_are_cleaned_and_the_list_is_bounded() -> None:
    lines = "".join(
        f"Device 02:00:00:00:{i // 256:02X}:{i % 256:02X} Device {i}\n" for i in range(80)
    )
    devices = parse_scan_output("", lines + "Device 02:00:00:00:01:FF Bad\x07Name\n")
    assert len(devices) == MAX_DEVICES
    assert all(device.name.isprintable() for device in devices)


def test_a_failed_search_reports_the_reason() -> None:
    runner = Runner({"scan": CommandResult(1, "", "\x1b[0mNo default controller available\n")})
    with pytest.raises(BluetoothSetupError, match="the search failed: No default controller"):
        BluetoothctlSetup(runner).scan()


def test_trust_runs_bluetoothctl_trust() -> None:
    runner = Runner({"trust": CommandResult(0, "Changing 02:00:00:00:00:01 trust succeeded\n")})
    BluetoothctlSetup(runner).trust("02:00:00:00:00:01")
    assert runner.calls[0][0] == ["bluetoothctl", "trust", "02:00:00:00:00:01"]


@pytest.mark.parametrize(
    "result",
    [
        CommandResult(1, "Device 02:00:00:00:00:01 not available\n"),
        CommandResult(0, "Failed to set trusted\n"),
    ],
)
def test_trust_failure_is_reported(result: CommandResult) -> None:
    with pytest.raises(BluetoothSetupError):
        BluetoothctlSetup(Runner({"trust": result})).trust("02:00:00:00:00:01")


@pytest.mark.parametrize("address", ["", "02:00:00:00:00", "02:00:00:00:00:01 --help", "-h"])
def test_trust_refuses_anything_but_an_address(address: str) -> None:
    runner = Runner({})
    with pytest.raises(BluetoothSetupError, match="not a Bluetooth address"):
        BluetoothctlSetup(runner).trust(address)
    assert runner.calls == []


def test_fake_setup_finds_and_trusts_its_devices() -> None:
    fake = FakeBluetoothSetup()
    devices = fake.scan()
    assert fake.scans == 1
    fake.trust(devices[0].address)
    assert fake.trusted == [devices[0].address]
    with pytest.raises(BluetoothSetupError, match="not available"):
        fake.trust("02:00:00:00:00:99")
