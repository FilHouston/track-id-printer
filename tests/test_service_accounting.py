# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Cooldown and rate limit count transferred receipts; the credentials receipt shows live data.

The print worker only queues a receipt, so the service starts the cooldown and
counts the receipt against the rate limit once the outcome is known: a
receipt that never reached the printer neither blocks the button nor uses up
the quota (apart from a short guard against a double press). The cases use the
harness of ``test_service``.
"""

from __future__ import annotations

import errno
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from test_service import (
    Harness,
    build_harness,
    make_settings,
    png_equals,
    server,
)
from track_id_printer.controller import RETRY_GUARD_S
from track_id_printer.network.credentials import (
    WIFI_QR_CAPTION,
    credentials_receipt_lines,
    wifi_qr_payload,
)
from track_id_printer.network.manager import FakeWifiManager
from track_id_printer.printer import PrintInterruptedError
from track_id_printer.service import ServiceOptions
from track_id_printer.settings import (
    BehaviourSettings,
    NetworkSettings,
    TracklistSettings,
    WifiNetwork,
    to_receipt_layout,
)
from track_id_printer.ticket import render_text_receipt

__all__ = ["build_harness", "server"]  # Fixtures that pytest picks up from this module.

COOLDOWN_S = 10


class ScriptedPrinter:
    """A printer that fails with the planned error, or prints."""

    def __init__(self) -> None:
        self.error: Exception | None = None
        self.printed = 0

    def print_receipt(self, image: Image.Image) -> str:
        if self.error is not None:
            raise self.error
        self.printed += 1
        return "sent"


def refused() -> OSError:
    """The printer did not accept the connection: nothing was sent."""
    return OSError(errno.EHOSTDOWN, "Host is down")


def interrupted() -> PrintInterruptedError:
    """The link broke while sending: part of the receipt may be on paper."""
    return PrintInterruptedError(errno.ECONNRESET, "Connection reset by peer")


def start(
    build_harness: Callable[..., Harness], tmp_path: Path, printer: ScriptedPrinter
) -> Harness:
    settings = make_settings(
        behaviour=BehaviourSettings(cooldown_s=COOLDOWN_S, rate_limit_per_minute=1),
        tracklist=TracklistSettings(enabled=True, length=10),
    )
    # No Wi-Fi: an open access point would replace the breathing LED by blinking.
    options = ServiceOptions(settings_path=tmp_path / "settings" / "settings.json", wifi=False)
    harness = build_harness(settings, printer=printer, options=options)
    # Playing on air with a mixer for longer than the history threshold (10 s).
    for _ in range(13):
        harness.feed_deck(on_air=True, mixer=True)
        harness.wait_for_metadata()
        harness.advance(1.0)
    harness.feed_deck(on_air=True, mixer=True)
    return harness


def single(harness: Harness) -> None:
    harness.press()
    harness.wait_for_printer()


def double(harness: Harness) -> None:
    harness.button.fake.click(harness.clock.now)
    harness.button.fake.click(harness.clock.now + 0.2)
    harness.advance(0.5)
    harness.wait_for_printer()


def cooldown_running(harness: Harness) -> bool:
    return harness.service.status().cooldown_running


def rate_limited(harness: Harness) -> bool:
    return harness.service.status().rate_limited


def refresh(harness: Harness) -> None:
    """Keep the deck fresh while the test moves the clock."""
    harness.feed_deck(on_air=True, mixer=True)
    harness.advance(0.05)


PRESSES = [pytest.param(single, id="single"), pytest.param(double, id="tracklist")]


# --- Queued is not sent ----------------------------------------------------------------------


@pytest.mark.parametrize("press", PRESSES)
def test_a_transferred_receipt_starts_the_cooldown_and_uses_the_quota(
    press: Callable[[Harness], None], build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    printer = ScriptedPrinter()
    harness = start(build_harness, tmp_path, printer)
    press(harness)
    assert printer.printed == 1
    assert cooldown_running(harness)
    assert rate_limited(harness)
    harness.advance(COOLDOWN_S - 1)
    assert cooldown_running(harness)  # counted from the end of the transfer
    harness.advance(2.0)
    assert not cooldown_running(harness)


@pytest.mark.parametrize("press", PRESSES)
def test_a_receipt_that_never_reached_the_printer_only_triggers_a_short_guard(
    press: Callable[[Harness], None], build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    printer = ScriptedPrinter()
    printer.error = refused()
    harness = start(build_harness, tmp_path, printer)
    press(harness)
    status = harness.service.status().printer.last
    assert status is not None and not status.ok and not status.interrupted
    # A double press right behind it does not print twice ...
    assert cooldown_running(harness)
    # ... but the quota is untouched and the guard is short, not the regular cooldown.
    assert not rate_limited(harness)
    assert RETRY_GUARD_S < COOLDOWN_S
    harness.advance(RETRY_GUARD_S + 0.1)
    assert not cooldown_running(harness)

    printer.error = None  # the printer is back: the next press prints
    refresh(harness)
    press(harness)
    assert printer.printed == 1
    assert cooldown_running(harness)
    assert rate_limited(harness)


@pytest.mark.parametrize("press", PRESSES)
def test_the_guard_keeps_the_led_dark_like_a_cooldown(
    press: Callable[[Harness], None], build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    printer = ScriptedPrinter()
    printer.error = refused()
    harness = start(build_harness, tmp_path, printer)
    press(harness)
    harness.clock.now += 1.0
    refresh(harness)
    assert cooldown_running(harness)
    assert harness.led.brightness == 0.0  # dark while the guard runs (ADR 0013)
    harness.advance(RETRY_GUARD_S)
    refresh(harness)
    assert not cooldown_running(harness)


@pytest.mark.parametrize("press", PRESSES)
def test_a_press_inside_the_guard_is_ignored(
    press: Callable[[Harness], None], build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    printer = ScriptedPrinter()
    printer.error = refused()
    harness = start(build_harness, tmp_path, printer)
    press(harness)
    printer.error = None  # even a working printer is not asked again within the guard
    refresh(harness)
    press(harness)
    assert printer.printed == 0


@pytest.mark.parametrize("press", PRESSES)
def test_a_link_that_breaks_mid_print_counts_as_printed(
    press: Callable[[Harness], None], build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    printer = ScriptedPrinter()
    printer.error = interrupted()
    harness = start(build_harness, tmp_path, printer)
    press(harness)
    status = harness.service.status().printer.last
    assert status is not None and not status.ok and status.interrupted
    # Part of the receipt may be on paper: the regular cooldown and the quota apply, so a
    # second receipt does not follow by itself.
    assert cooldown_running(harness)
    assert rate_limited(harness)
    printer.error = None
    harness.advance(RETRY_GUARD_S + 0.1)
    refresh(harness)
    press(harness)
    assert printer.printed == 0
    assert cooldown_running(harness)


# --- The credentials receipt shows what is active ----------------------------------------------


def credentials_image(harness: Harness, ssid: str, password: str) -> Image.Image:
    lines = credentials_receipt_lines(ssid, password, "10.42.0.1")
    return render_text_receipt(
        lines,
        to_receipt_layout(harness.settings),
        qr_data=wifi_qr_payload(ssid, password),
        qr_caption=WIFI_QR_CAPTION,
    )


def long_press(harness: Harness) -> None:
    harness.button.fake.press(harness.clock.now)
    harness.advance(5.1)
    harness.button.fake.release(harness.clock.now)
    harness.advance(0.1)


def start_with_known_network(
    build_harness: Callable[..., Harness], wifi: FakeWifiManager
) -> Harness:
    settings = make_settings(
        network=NetworkSettings(wifi=(WifiNetwork("known-net", "correct-horse-battery"),))
    )
    harness = build_harness(settings, wifi=wifi)
    harness.settle(lambda: harness.service.status().wifi.state == "client_connected", "Wi-Fi")
    return harness


def test_the_receipt_shows_the_access_point_that_is_running_not_the_saved_settings(
    build_harness: Callable[..., Harness],
) -> None:
    wifi = FakeWifiManager(visible_ssids=("known-net",), connectable={"known-net"})
    harness = start_with_known_network(build_harness, wifi)
    old = harness.settings.network
    long_press(harness)
    harness.settle(lambda: len(harness.receipts()) == 1, "the first receipt")
    harness.wait_for_printer()  # the file is complete only when the worker is done
    first = credentials_image(harness, old.ap_name, old.ap_password)
    assert png_equals(harness.receipts()[0], first)

    # Name and password change while the access point is open ...
    new = replace(old, ap_name="changed-net", ap_password="changed-password-1")  # noqa: S106
    harness.settings = replace(harness.settings, network=new)
    harness.service.settings_changed(harness.settings)
    harness.advance(0.05)
    assert wifi.access_point is not None and wifi.access_point.ssid == old.ap_name
    assert harness.service.status().wifi.access_point_ssid == old.ap_name

    # ... and another long press still shows the data that is valid now (no restart).
    long_press(harness)
    harness.settle(lambda: len(harness.receipts()) == 2, "the second receipt")
    harness.wait_for_printer()  # the file is complete only when the worker is done
    assert wifi.access_point.ssid == old.ap_name
    second = credentials_image(harness, new.ap_name, new.ap_password)
    assert not png_equals(harness.receipts()[1], second)
    assert png_equals(harness.receipts()[1], first)

    # Once the window ended, the next opening uses and prints the new data.
    harness.advance(old.ap_window_min * 60.0 + 10.0)
    harness.settle(lambda: harness.service.status().wifi.state == "access_point_expired", "expiry")
    long_press(harness)
    harness.settle(lambda: len(harness.receipts()) == 3, "the third receipt")
    harness.wait_for_printer()  # the file is complete only when the worker is done
    assert wifi.access_point is not None and wifi.access_point.ssid == new.ap_name
    assert png_equals(harness.receipts()[2], second)
    assert harness.service.status().wifi.access_point_ssid == new.ap_name


def test_no_receipt_when_the_access_point_does_not_start(
    build_harness: Callable[..., Harness],
) -> None:
    wifi = FakeWifiManager(
        visible_ssids=("known-net",), connectable={"known-net"}, access_point_works=False
    )
    harness = start_with_known_network(build_harness, wifi)
    long_press(harness)
    harness.settle(lambda: harness.service.status().wifi.state == "access_point_expired", "failure")
    harness.wait_for_printer()
    assert harness.receipts() == []
    assert harness.service.status().wifi.access_point_ssid is None


def test_a_press_while_the_outcome_is_not_settled_is_ignored(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    # The worker may already report idle while the future of its last receipt is
    # still completing; a press in that moment must not queue a second receipt.
    from concurrent.futures import Future

    printer = ScriptedPrinter()
    harness = start(build_harness, tmp_path, printer)
    pending: Future[object] = Future()
    harness.service._queued_print = pending  # type: ignore[assignment]
    harness.press()
    harness.advance(0.5)
    assert printer.printed == 0
