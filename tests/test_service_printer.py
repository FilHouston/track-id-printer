# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The printer in the service: which back end, reachability probes, LED and press, setup.

The print worker is tested on its own with fake printers; the end-to-end
cases use the harness of ``test_service``.
"""

from __future__ import annotations

import errno
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from test_service import (
    T0,
    WAIT_S,
    WALL,
    FakeClock,
    Harness,
    build_harness,
    make_settings,
    server,
)
from track_id_printer.printer import (
    BluetoothPrinter,
    PngPrinter,
    SerialPrinter,
    UnconfiguredPrinter,
)
from track_id_printer.printer.bluetooth_setup import BluetoothctlSetup, FakeBluetoothSetup
from track_id_printer.service import (
    PROBE_INTERVAL_S,
    PROBE_RETRY_S,
    DeviceService,
    PrinterKind,
    PrintWorker,
    ServiceOptions,
)
from track_id_printer.settings import PrinterSettings, PrinterTransport, Settings
from track_id_printer.setup_ui import HookError

__all__ = ["build_harness", "server"]  # Fixtures that pytest picks up from this module.

BREATH_PHASE = T0 + 9.0
"""A time a quarter into a breath (4 s period): the LED is visibly lit if it breathes."""


class ProbedFake:
    """A printer that can be switched on and off and counts probes and receipts."""

    target = "02:00:00:00:00:0A, channel 1"

    def __init__(self, *, on: bool = True) -> None:
        self.on = on
        self.probes = 0
        self.printed = 0
        self.error: Exception | None = None

    def probe(self) -> None:
        self.probes += 1
        if not self.on:
            raise OSError(errno.EHOSTDOWN, "Host is down")

    def print_receipt(self, image: Image.Image) -> str:
        if self.error is not None:
            raise self.error
        if not self.on:
            raise OSError(errno.EHOSTDOWN, "Host is down")
        self.printed += 1
        return "sent"


def wait_until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + WAIT_S
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.005)


def ready(worker: PrintWorker) -> bool:
    """Read the property through a call, so that mypy does not narrow it between asserts."""
    return worker.ready


def probed(worker: PrintWorker, now: float) -> None:
    """Queue a probe at ``now`` and wait until its outcome is recorded."""
    assert worker.probe_if_due(now)
    wait_until(lambda: not worker._probing, "the probe")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


# --- The print worker ----------------------------------------------------------------------


def test_a_probed_printer_is_ready_only_after_a_successful_probe(clock: FakeClock) -> None:
    printer = ProbedFake()
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        assert worker.checked
        assert not ready(worker)  # not checked yet: dark, as after power-up
        status = worker.printer_status("bluetooth")
        assert (status.reachable, status.ready, status.checked) == (None, False, True)
        probed(worker, T0)
        assert ready(worker)
        status = worker.printer_status("bluetooth")
        assert status.reachable is True
        assert status.reachability_at == WALL
        assert status.target == ProbedFake.target
        assert status.reachability_detail == ""
        # The next probe is due only after the interval.
        assert not worker.probe_if_due(T0 + PROBE_INTERVAL_S - 0.1)
        assert worker.probe_if_due(T0 + PROBE_INTERVAL_S)
    finally:
        worker.close()


def test_two_failed_probes_in_a_row_make_the_printer_unreachable(clock: FakeClock) -> None:
    printer = ProbedFake(on=False)
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        probed(worker, T0)
        status = worker.printer_status("bluetooth")
        assert (status.reachable, status.ready) == (None, False)  # one failure: no verdict yet
        assert status.reachability_detail == ""
        assert not worker.probe_if_due(T0 + PROBE_RETRY_S - 0.1)
        clock.now = T0 + PROBE_RETRY_S
        probed(worker, clock.now)  # the confirmation fails as well
        status = worker.printer_status("bluetooth")
        assert (status.reachable, status.ready) == (False, False)
        assert "Host is down" in status.reachability_detail
        assert not worker.probe_if_due(clock.now + PROBE_RETRY_S)  # now the normal interval
        clock.now += PROBE_INTERVAL_S
        printer.on = True
        probed(worker, clock.now)
        assert ready(worker)
    finally:
        worker.close()


def test_a_reachable_printer_survives_a_single_failed_probe(clock: FakeClock) -> None:
    printer = ProbedFake()
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        probed(worker, T0)
        printer.on = False
        clock.now = T0 + PROBE_INTERVAL_S
        probed(worker, clock.now)
        assert ready(worker)  # one failure is not enough
        assert worker.printer_status("bluetooth").reachable is True
        assert not worker.probe_if_due(clock.now + PROBE_RETRY_S - 0.1)
        clock.now += PROBE_RETRY_S  # confirmed soon
        probed(worker, clock.now)
        assert not ready(worker)
    finally:
        worker.close()


def test_one_success_resets_the_failure_count(clock: FakeClock) -> None:
    printer = ProbedFake()
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        probed(worker, T0)
        for step in range(1, 4):  # fail, succeed, fail, succeed ...: never two in a row
            printer.on = step % 2 == 0
            clock.now += PROBE_INTERVAL_S
            probed(worker, clock.now)
            assert ready(worker)
    finally:
        worker.close()


def test_only_the_transitions_are_logged(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    printer = ProbedFake()
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        with caplog.at_level(logging.DEBUG, logger="track_id_printer.service"):
            probed(worker, T0)  # reachable
            printer.on = False
            for _ in range(4):  # failures below the threshold or after the warning: debug
                clock.now += PROBE_INTERVAL_S
                probed(worker, clock.now)
            printer.on = True
            clock.now += PROBE_INTERVAL_S
            probed(worker, clock.now)
        important = [r for r in caplog.records if r.levelno >= logging.INFO]
        assert [(r.levelno, r.getMessage().split(":")[0]) for r in important] == [
            (logging.INFO, "printer reachable"),
            (logging.WARNING, "printer not reachable"),
            (logging.INFO, "printer reachable again"),
        ]
        assert "Host is down" in important[1].getMessage()
        debug = [r for r in caplog.records if r.levelno == logging.DEBUG]
        assert len(debug) == 3  # the first failure and the two after the warning
    finally:
        worker.close()


def test_no_probe_while_a_receipt_is_waiting(clock: FakeClock) -> None:
    release = threading.Event()

    class Slow(ProbedFake):
        def print_receipt(self, image: Image.Image) -> str:
            release.wait(WAIT_S)
            return super().print_receipt(image)

    printer = Slow()
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        future = worker.print_receipt(Image.new("1", (8, 8)))
        assert not worker.probe_if_due(T0)
        release.set()
        assert future.result(timeout=WAIT_S).ok
        assert printer.probes == 0
    finally:
        release.set()
        worker.close()


def test_every_print_counts_as_a_probe(clock: FakeClock) -> None:
    printer = ProbedFake()
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        assert worker.print_receipt(Image.new("1", (8, 8))).result(timeout=WAIT_S).ok
        assert ready(worker)
        assert printer.probes == 0
        assert not worker.probe_if_due(T0 + PROBE_INTERVAL_S - 0.1)  # the print was the proof

        printer.on = False
        outcome = worker.print_receipt(Image.new("1", (8, 8))).result(timeout=WAIT_S)
        assert not outcome.ok
        assert ready(worker)  # a failed print counts like a failed probe: one is not enough
        outcome = worker.print_receipt(Image.new("1", (8, 8))).result(timeout=WAIT_S)
        assert not outcome.ok
        assert not ready(worker)
        assert "Host is down" in worker.printer_status("bluetooth").reachability_detail
    finally:
        worker.close()


def test_no_probe_right_behind_a_print_that_failed_for_another_reason(clock: FakeClock) -> None:
    printer = ProbedFake()
    printer.error = ValueError("image is too wide")
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        assert not worker.print_receipt(Image.new("1", (8, 8))).result(timeout=WAIT_S).ok
        assert not worker.probe_if_due(T0)  # the channel settles first
        assert worker.probe_if_due(T0 + PROBE_RETRY_S)
    finally:
        worker.close()


def test_a_queued_probe_steps_aside_for_a_receipt(clock: FakeClock) -> None:
    release = threading.Event()

    started = threading.Event()

    class Blocked(ProbedFake):
        def probe(self) -> None:
            started.set()
            release.wait(WAIT_S)
            super().probe()

    printer = Blocked()
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        assert worker.probe_if_due(T0)  # running, blocked
        assert started.wait(WAIT_S)
        assert worker.probe_if_due(T0) is False  # one probe at a time
        future = worker.print_receipt(Image.new("1", (8, 8)))
        assert not worker.probe_if_due(T0 + 100)  # nothing is queued next to a receipt
        release.set()
        assert future.result(timeout=WAIT_S).ok
        assert printer.printed == 1
    finally:
        release.set()
        worker.close()


def test_an_error_that_is_not_about_the_connection_leaves_the_reachability(
    clock: FakeClock,
) -> None:
    printer = ProbedFake()
    worker = PrintWorker(printer, lambda: WALL, clock=clock)
    try:
        probed(worker, T0)
        printer.error = ValueError("image is too wide")
        assert not worker.print_receipt(Image.new("1", (8, 8))).result(timeout=WAIT_S).ok
        assert ready(worker)
    finally:
        worker.close()


def test_a_new_printer_starts_unchecked_and_is_probed_at_once(clock: FakeClock) -> None:
    worker = PrintWorker(ProbedFake(), lambda: WALL, clock=clock)
    try:
        probed(worker, T0)
        replacement = ProbedFake(on=False)
        worker.replace_printer(replacement)
        assert not ready(worker)
        assert worker.printer_status("bluetooth").reachable is None
        probed(worker, T0 + 0.1)
        assert replacement.probes == 1
        assert not ready(worker)
    finally:
        worker.close()


def test_png_files_are_never_probed_and_always_ready(tmp_path: Path, clock: FakeClock) -> None:
    worker = PrintWorker(PngPrinter(tmp_path), lambda: WALL, clock=clock)
    try:
        assert not worker.checked
        assert ready(worker)
        assert not worker.probe_if_due(T0)
        status = worker.printer_status("png")
        assert (status.checked, status.reachable, status.ready, status.target) == (
            False,
            None,
            True,
            "",
        )
    finally:
        worker.close()


# --- Which back end the settings select ---------------------------------------------------


def settings_service(tmp_path: Path) -> DeviceService:
    return DeviceService(
        ServiceOptions(
            settings_path=tmp_path / "settings.json",
            printer=PrinterKind.SETTINGS,
            serial_port="/dev/ttyUSB7",
        )
    )


def test_bluetooth_settings_build_the_bluetooth_printer(tmp_path: Path) -> None:
    printer = settings_service(tmp_path)._build_printer(
        Settings(
            printer=PrinterSettings(bluetooth_address="02:00:00:00:00:0A", bluetooth_channel=2)
        )
    )
    assert isinstance(printer, BluetoothPrinter)
    assert printer.target == "02:00:00:00:00:0A, channel 2"


def test_bluetooth_without_an_address_is_an_unconfigured_printer(tmp_path: Path) -> None:
    printer = settings_service(tmp_path)._build_printer(Settings())
    assert isinstance(printer, UnconfiguredPrinter)


def test_serial_settings_build_the_serial_printer_on_the_given_port(tmp_path: Path) -> None:
    printer = settings_service(tmp_path)._build_printer(
        Settings(
            printer=PrinterSettings(transport=PrinterTransport.SERIAL, serial_speed_baud=19200)
        )
    )
    assert isinstance(printer, SerialPrinter)
    assert printer.target == "/dev/ttyUSB7 at 19200 baud"


def test_bluetoothctl_is_used_on_the_device_and_a_fake_with_fake_hardware(
    tmp_path: Path,
) -> None:
    assert isinstance(settings_service(tmp_path)._bluetooth_setup, BluetoothctlSetup)
    fake = DeviceService(ServiceOptions(settings_path=tmp_path / "s.json", fake_hardware=True))
    assert isinstance(fake._bluetooth_setup, FakeBluetoothSetup)


# --- The printer address from the boot partition ------------------------------------------


def test_the_boot_file_fills_in_a_missing_address_and_is_saved(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    boot_file = tmp_path / "track-id-printer.txt"
    boot_file.write_text(
        "printer_bluetooth_address=02:00:00:00:00:0B\nprinter_bluetooth_channel=2\n"
    )
    options = ServiceOptions(
        settings_path=tmp_path / "settings" / "settings.json",
        printer=PrinterKind.PNG,
        png_dir=tmp_path / "png",
        boot_file=boot_file,
    )
    harness = build_harness(options=options)
    printer = harness.service.settings.printer
    assert (printer.bluetooth_address, printer.bluetooth_channel) == ("02:00:00:00:00:0B", 2)
    assert harness.service.store.load().settings.printer == printer


def test_without_the_option_no_boot_file_is_read(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    harness = build_harness()
    assert harness.service.settings.printer.bluetooth_address == ""


# --- End to end: LED ring and button follow the reachability ------------------------------


def test_led_and_press_follow_the_printer_reachability(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    printer = ProbedFake(on=False)
    # No Wi-Fi, so that an open access point does not replace breathing by blinking.
    options = ServiceOptions(settings_path=tmp_path / "settings" / "settings.json", wifi=False)
    harness = build_harness(printer=printer, options=options)
    service = harness.service
    harness.settle(lambda: printer.probes >= 1, "the first probe")
    harness.clock.now += PROBE_RETRY_S  # the confirmation of the first failure
    harness.settle(lambda: service.status().printer.reachable is False, "the second probe")

    harness.clock.now = BREATH_PHASE
    harness.feed_deck()
    harness.wait_for_metadata()
    service.tick(harness.clock.now)
    status = service.status()
    assert status.printable  # a track qualifies ...
    assert not status.printer.ready  # ... but the printer cannot be reached
    assert harness.led.brightness == 0.0

    harness.press()  # the state is only a hint: the press still tries ...
    harness.wait_for_printer()
    assert printer.printed == 0  # ... and fails because the printer really is off
    last = service.status().printer.last
    assert last is not None and not last.ok

    printer.on = True
    harness.clock.now = BREATH_PHASE + 2 * PROBE_INTERVAL_S  # same breath phase, probe due
    harness.settle(lambda: service.status().printer.ready, "the printer to be reachable")
    harness.feed_deck()  # the deck went stale while the clock jumped
    harness.wait_for_metadata()
    service.tick(harness.clock.now)
    assert harness.led.brightness > 0.0

    harness.press()
    harness.wait_for_printer()
    assert printer.printed == 1


def test_status_names_the_transport_of_the_settings(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    harness = build_harness(
        printer=ProbedFake(),
        options=ServiceOptions(
            settings_path=tmp_path / "settings" / "settings.json", printer=PrinterKind.SETTINGS
        ),
    )
    harness.settle(lambda: harness.service.status().printer.ready, "the first probe")
    status = harness.service.status().printer
    assert status.backend == "bluetooth"
    assert status.target == ProbedFake.target
    assert harness.service.hooks.status()["printer"]["reachable"] is True  # type: ignore[index]


# --- Finding and trusting the printer through the hooks -----------------------------------


def test_hooks_search_and_trust_through_the_setup(build_harness: Callable[..., Harness]) -> None:
    setup = FakeBluetoothSetup()
    harness = build_harness(make_settings(), bluetooth_setup=setup)
    hooks = harness.service.hooks
    devices = hooks.bluetooth_scan()
    assert devices == setup.devices
    hooks.bluetooth_trust(devices[0].address)
    assert setup.trusted == [devices[0].address]
    with pytest.raises(HookError, match="not available"):
        hooks.bluetooth_trust("02:00:00:00:00:99")


def test_one_bluetooth_action_at_a_time(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness(bluetooth_setup=FakeBluetoothSetup())
    with harness.service._bluetooth_lock:
        with pytest.raises(HookError, match="another Bluetooth search"):
            harness.service.hooks.bluetooth_scan()
        with pytest.raises(HookError, match="search is running"):
            harness.service.hooks.bluetooth_trust("02:00:00:00:00:01")


# --- Renewing the Bluetooth trust after a start and an address change ---------------------


def trusting_harness(
    build_harness: Callable[..., Harness], tmp_path: Path, setup: FakeBluetoothSetup, address: str
) -> Harness:
    settings = make_settings(printer=PrinterSettings(bluetooth_address=address))
    options = ServiceOptions(
        settings_path=tmp_path / "settings" / "settings.json", printer=PrinterKind.SETTINGS
    )
    return build_harness(settings, printer=ProbedFake(), options=options, bluetooth_setup=setup)


def test_the_printer_is_trusted_again_after_a_start(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    setup = FakeBluetoothSetup()
    harness = trusting_harness(build_harness, tmp_path, setup, "02:00:00:00:00:01")
    service = harness.service
    harness.settle(lambda: service.status().printer.trust == "trusted", "the renewal")
    assert setup.trusted == ["02:00:00:00:00:01"]
    assert service.hooks.status()["printer"]["trust"] == "trusted"  # type: ignore[index]


def test_a_failed_renewal_is_shown_and_does_not_block_printing(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    setup = FakeBluetoothSetup(devices=())
    harness = trusting_harness(build_harness, tmp_path, setup, "02:00:00:00:00:01")
    service = harness.service
    harness.settle(lambda: service.status().printer.trust == "failed", "the renewal")
    printer = service.status().printer
    assert printer.trust_detail == "the printer did not show up in a Bluetooth search"
    harness.settle(lambda: service.status().printer.ready, "the first probe")


def test_a_changed_address_is_trusted_unless_the_page_just_did(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    setup = FakeBluetoothSetup()
    harness = trusting_harness(build_harness, tmp_path, setup, "02:00:00:00:00:01")
    service = harness.service
    harness.settle(lambda: setup.trusted == ["02:00:00:00:00:01"], "the renewal")

    def use(address: str) -> None:
        printer = replace(service.settings.printer, bluetooth_address=address)
        service.settings_changed(replace(service.settings, printer=printer))

    use("02:00:00:00:00:02")
    harness.settle(
        lambda: (
            setup.trusted[-1:] == ["02:00:00:00:00:02"]
            and service.status().printer.trust == "trusted"
        ),
        "the renewal of the new address",
    )
    service.hooks.bluetooth_trust("02:00:00:00:00:01")  # the printer page trusts, then saves
    use("02:00:00:00:00:01")
    for _ in range(5):
        service.tick(harness.clock.now)
    assert setup.trusted == ["02:00:00:00:00:01", "02:00:00:00:00:02", "02:00:00:00:00:01"]
    assert service.status().printer.trust == "trusted"


def test_no_renewal_for_the_serial_transport_or_png_files(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    setup = FakeBluetoothSetup()
    settings = make_settings(
        printer=PrinterSettings(
            transport=PrinterTransport.SERIAL, bluetooth_address="02:00:00:00:00:01"
        )
    )
    options = ServiceOptions(
        settings_path=tmp_path / "settings" / "settings.json", printer=PrinterKind.SETTINGS
    )
    harness = build_harness(settings, printer=ProbedFake(), options=options, bluetooth_setup=setup)
    for _ in range(5):
        harness.service.tick(harness.clock.now)
    assert harness.service.status().printer.trust == ""

    png = build_harness(
        make_settings(printer=PrinterSettings(bluetooth_address="02:00:00:00:00:01")),
        bluetooth_setup=setup,
    )
    for _ in range(5):
        png.service.tick(png.clock.now)
    assert png.service.status().printer.trust == ""
    assert setup.trusted == []
