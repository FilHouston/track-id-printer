# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for finding and trusting the printer with bluetoothctl, through a fake runner."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass, field

import pytest

from track_id_printer.printer.bluetooth_setup import (
    MAX_DEVICES,
    SCAN_SECONDS,
    TRUST_POLL_S,
    TRUST_RETRY_MAX_S,
    TRUST_RETRY_S,
    BluetoothctlSetup,
    BluetoothDevice,
    BluetoothSetupError,
    FakeBluetoothSetup,
    TrustRenewal,
    TrustState,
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
        key = next(word for word in ("scan", "devices", "trust", "show") if word in args)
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


# --- Is the controller powered? -------------------------------------------------------------


@pytest.mark.parametrize(
    ("result", "powered"),
    [
        (CommandResult(0, "Controller 02:00:00:00:00:FF (public)\n\tPowered: yes\n"), True),
        (CommandResult(0, "Controller 02:00:00:00:00:FF (public)\n\tPowered: no\n"), False),
        (CommandResult(1, "", "No default controller available"), False),
    ],
)
def test_powered_reads_bluetoothctl_show(result: CommandResult, powered: bool) -> None:
    runner = Runner({"show": result})
    assert BluetoothctlSetup(runner).powered() is powered
    assert runner.calls[0][0] == ["bluetoothctl", "show"]


def test_powered_is_false_without_bluetoothctl() -> None:
    def missing(args: Sequence[str], timeout_s: float) -> CommandResult:
        raise FileNotFoundError("bluetoothctl")

    assert BluetoothctlSetup(missing).powered() is False


# --- Renewing the trust after a start ------------------------------------------------------

PRINTER = "02:00:00:00:00:01"


@dataclass
class ForgetfulSetup(FakeBluetoothSetup):
    """Like bluetoothd after its start: it trusts only devices a search has shown."""

    seen: set[str] = field(default_factory=set)
    trust_calls: int = 0

    def scan(self) -> tuple[BluetoothDevice, ...]:
        devices = super().scan()
        self.seen.update(device.address for device in devices)
        return devices

    def trust(self, address: str) -> None:
        self.trust_calls += 1
        if address not in self.seen:
            raise BluetoothSetupError(f"Device {address} not available")
        super().trust(address)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def renewal(setup: FakeBluetoothSetup | None = None) -> tuple[TrustRenewal, Clock]:
    clock = Clock()
    return TrustRenewal(setup or ForgetfulSetup(), threading.Lock(), clock=clock), clock


def run_due(trust: TrustRenewal, clock: Clock) -> bool:
    address = trust.due(clock.now)
    if address is None:
        return False
    trust.run(address)
    return True


def test_nothing_to_renew_without_an_address() -> None:
    trust, clock = renewal()
    assert trust.due(clock.now) is None
    trust.want("")
    assert trust.due(clock.now) is None
    assert trust.state == (TrustState.NONE, "")


def test_a_new_address_is_searched_for_and_trusted_once() -> None:
    setup = ForgetfulSetup()
    trust, clock = renewal(setup)
    trust.want(PRINTER)
    assert trust.state == (TrustState.PENDING, "")
    assert run_due(trust, clock)
    assert trust.state == (TrustState.TRUSTED, "")
    assert (setup.trust_calls, setup.scans, setup.trusted) == (2, 1, [PRINTER])
    clock.now += 10 * TRUST_RETRY_MAX_S
    assert not run_due(trust, clock)  # done until the address changes
    trust.want(PRINTER)
    assert not run_due(trust, clock)


def test_a_known_device_needs_no_search() -> None:
    setup = FakeBluetoothSetup()
    trust, clock = renewal(setup)
    trust.want(PRINTER)
    assert run_due(trust, clock)
    assert (setup.scans, setup.trusted) == (0, [PRINTER])


def test_only_one_run_at_a_time() -> None:
    trust, clock = renewal()
    trust.want(PRINTER)
    assert trust.due(clock.now) == PRINTER
    assert trust.due(clock.now) is None


def test_it_waits_for_the_controller() -> None:
    setup = ForgetfulSetup(powered_on=False)
    trust, clock = renewal(setup)
    trust.want(PRINTER)
    assert run_due(trust, clock)
    assert trust.state[0] is TrustState.WAITING
    assert setup.trust_calls == 0
    clock.now += TRUST_POLL_S - 0.1
    assert not run_due(trust, clock)
    setup.powered_on = True
    clock.now += 0.1
    assert run_due(trust, clock)
    assert trust.state == (TrustState.TRUSTED, "")


def test_a_failure_is_retried_later_and_later() -> None:
    setup = ForgetfulSetup(devices=())
    trust, clock = renewal(setup)
    trust.want(PRINTER)
    assert run_due(trust, clock)
    assert trust.state == (
        TrustState.FAILED,
        "the printer did not show up in a Bluetooth search",
    )
    delays = []
    for _ in range(5):
        start = clock.now
        while not run_due(trust, clock):
            clock.now += 1
        delays.append(clock.now - start)
    assert delays == [
        TRUST_RETRY_S,
        2 * TRUST_RETRY_S,
        4 * TRUST_RETRY_S,
        TRUST_RETRY_MAX_S,
        TRUST_RETRY_MAX_S,
    ]
    setup.devices = (BluetoothDevice(PRINTER),)
    clock.now += TRUST_RETRY_MAX_S
    assert run_due(trust, clock)
    assert trust.state == (TrustState.TRUSTED, "")


def test_an_error_of_bluetoothctl_is_shown() -> None:
    class Broken(FakeBluetoothSetup):
        def scan(self) -> tuple[BluetoothDevice, ...]:
            raise BluetoothSetupError("the search failed: org.bluez.Error.NotReady")

        def trust(self, address: str) -> None:
            raise BluetoothSetupError(f"Device {address} not available")

    trust, clock = renewal(Broken())
    trust.want(PRINTER)
    assert run_due(trust, clock)
    assert trust.state == (TrustState.FAILED, "the search failed: org.bluez.Error.NotReady")


def test_an_unexpected_error_does_not_escape() -> None:
    class Crashing(FakeBluetoothSetup):
        def powered(self) -> bool:
            raise ValueError("boom")

    trust, clock = renewal(Crashing())
    trust.want(PRINTER)
    assert run_due(trust, clock)
    assert trust.state == (TrustState.FAILED, "ValueError: boom")


def test_a_search_of_the_web_interface_goes_first() -> None:
    setup = ForgetfulSetup()
    lock = threading.Lock()
    clock = Clock()
    trust = TrustRenewal(setup, lock, clock=clock)
    trust.want(PRINTER)
    with lock:
        assert run_due(trust, clock)
    assert trust.state == (TrustState.PENDING, "")
    assert setup.trust_calls == 0
    clock.now += TRUST_POLL_S
    assert run_due(trust, clock)
    assert trust.state == (TrustState.TRUSTED, "")


def test_an_address_trusted_on_the_printer_page_is_not_renewed() -> None:
    setup = ForgetfulSetup()
    trust, clock = renewal(setup)
    trust.want("02:00:00:00:00:02")
    trust.note_trusted(PRINTER)  # the page trusts first, then saves the address
    trust.want(PRINTER)
    assert trust.state == (TrustState.TRUSTED, "")
    assert not run_due(trust, clock)
    assert setup.trust_calls == 0


def test_a_changed_address_discards_a_running_renewal() -> None:
    setup = ForgetfulSetup()
    trust, clock = renewal(setup)
    trust.want(PRINTER)
    address = trust.due(clock.now)
    assert address == PRINTER
    trust.want("02:00:00:00:00:02")
    trust.run(address)
    assert trust.state == (TrustState.PENDING, "")
    assert run_due(trust, clock)
    assert setup.trusted == [PRINTER, "02:00:00:00:00:02"]
    assert trust.state == (TrustState.TRUSTED, "")
