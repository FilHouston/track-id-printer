# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The small parts that let saved settings take effect without a restart, and status.to_dict."""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from PIL import Image

from track_id_printer.hardware.button import Gesture, GestureRecogniser
from track_id_printer.hardware.fake import FakeLed
from track_id_printer.hardware.led import BreathingSpeed, LedPattern, LedRing
from track_id_printer.network.wifi import (
    ConnectClient,
    ScanFinished,
    StartAccessPoint,
    StartScan,
    WifiConfig,
    WifiStateMachine,
)
from track_id_printer.selection import Reason
from track_id_printer.service import PrintWorker, RateLimiter
from track_id_printer.status import (
    DeckStatus,
    MediaReadState,
    MediaStatus,
    PrinterStatus,
    PrintStatus,
    ServiceStatus,
    WifiStatus,
    to_dict,
)


class Recording:
    def __init__(self, name: str) -> None:
        self.name = name
        self.images: list[Image.Image] = []

    def print_receipt(self, image: Image.Image) -> str:
        self.images.append(image)
        return self.name


def test_rate_limiter_limit_can_change_and_keeps_its_history() -> None:
    limiter = RateLimiter(3)
    for moment in (0.0, 1.0, 2.0):
        limiter.record(moment)
    assert not limiter.allow(3.0)
    limiter.set_limit(4)
    assert limiter.allow(3.0)
    limiter.set_limit(1)
    assert not limiter.allow(3.0)
    with pytest.raises(ValueError, match="at least 1"):
        limiter.set_limit(0)


def test_led_ring_takes_new_brightness_and_speed() -> None:
    led = FakeLed()
    ring = LedRing(led, brightness=1.0, speed=BreathingSpeed.NORMAL)
    ring.pattern = LedPattern.BLINK
    assert ring.update(0.0) == 1.0
    ring.configure(brightness=0.3, speed=BreathingSpeed.FAST)
    assert ring.update(0.0) == pytest.approx(0.3)
    with pytest.raises(ValueError, match="brightness"):
        ring.configure(brightness=0.0, speed=BreathingSpeed.FAST)


def test_double_press_can_be_switched_while_running() -> None:
    recogniser = GestureRecogniser(double_press_enabled=True)
    assert recogniser.double_press_enabled
    recogniser.double_press_enabled = False
    assert not recogniser.double_press_enabled
    assert recogniser.edge(True, 5.0) == ()
    assert recogniser.edge(False, 5.1) == (Gesture.SINGLE,)  # at once, nothing to wait for


def test_print_worker_uses_a_replaced_printer_from_the_next_job() -> None:
    first, second = Recording("first"), Recording("second")
    worker = PrintWorker(first, datetime.now)
    image = Image.new("1", (8, 8))
    assert worker.print_receipt(image).result(timeout=5).detail == "first"
    worker.replace_printer(second)
    assert worker.print_receipt(image).result(timeout=5).detail == "second"
    assert len(first.images) == len(second.images) == 1
    worker.close()


def config(*known: str, window_s: float = 900.0) -> WifiConfig:
    return WifiConfig(known, "ap-name", "ap-password-123", access_point_window_s=window_s)


def test_wifi_machine_uses_a_new_configuration_for_later_decisions() -> None:
    machine = WifiStateMachine(config())
    machine.update_config(config("home"))
    assert machine.start(0.0) == [StartScan()]  # known networks now exist


def test_wifi_machine_keeps_the_open_access_point_and_uses_the_new_window_later() -> None:
    machine = WifiStateMachine(config(window_s=900.0))
    start, *_ = machine.start(0.0)
    assert isinstance(start, StartAccessPoint)
    assert machine.access_point_deadline == 900.0
    machine.update_config(
        WifiConfig(("home",), "other", "other-password-1", access_point_window_s=60.0)
    )
    assert machine.access_point_deadline == 900.0  # the open window is not shortened
    machine.note_activity(870.0)
    assert machine.access_point_deadline == 930.0  # extended by the new window


def test_wifi_machine_connects_to_networks_added_while_scanning() -> None:
    machine = WifiStateMachine(config("old"))
    assert machine.start(0.0) == [StartScan()]
    machine.update_config(config("new", "old"))
    assert machine.on_event(ScanFinished(("new",)), 1.0) == [ConnectClient("new")]


def make_status(wifi: WifiStatus, decks: tuple[DeckStatus, ...]) -> ServiceStatus:
    return ServiceStatus(
        version="1.2.3",
        uptime_s=12.5,
        decks=decks,
        mixer_present=False,
        printable=True,
        cooldown_running=False,
        rate_limited=False,
        media=(MediaStatus(1, 2, MediaReadState.FAILED, "boom"),),
        media_paused=False,
        printer=PrinterStatus(
            "png", False, PrintStatus(True, datetime(2026, 5, 6, 23, 15, 7, 123456), "ok")
        ),
        wifi=wifi,
        healthy_reported=True,
    )


DECK = DeckStatus(1, Reason.SELECTED, True, True, True, False, "Title", None)


def test_status_to_dict_is_plain_json_data() -> None:
    wifi = WifiStatus(True, "access_point", "ap", 30.0, "http://10.42.0.1/")
    data = to_dict(make_status(wifi, (DECK,)))
    assert json.loads(json.dumps(data)) == data
    assert data["version"] == "1.2.3"
    assert data["decks"] == [
        {
            "device_number": 1,
            "reason": Reason.SELECTED.value,
            "selected": True,
            "playing": True,
            "on_air": True,
            "tempo_master": False,
            "title": "Title",
            "artist": None,
        }
    ]
    assert data["media"] == [
        {
            "source_player": 1,
            "slot": 2,
            "state": "failed",
            "error": "boom",
            "bytes_read": None,
            "total_bytes": None,
        }
    ]
    assert data["printer"] == {
        "backend": "png",
        "busy": False,
        "last": {
            "ok": True,
            "at": "2026-05-06T23:15:07.123456",
            "detail": "ok",
            "interrupted": False,
        },
        "target": "",
        "checked": False,
        "reachable": None,
        "reachability_at": None,
        "reachability_detail": "",
        "ready": True,
        "trust": "",
        "trust_detail": "",
    }
    assert data["wifi"] == {
        "enabled": True,
        "state": "access_point",
        "access_point_ssid": "ap",
        "access_point_remaining_s": 30.0,
        "web_url": "http://10.42.0.1/",
    }


def test_status_to_dict_keeps_missing_values_as_none() -> None:
    data = to_dict(make_status(WifiStatus(False, "disabled"), ()))
    assert data["decks"] == []
    wifi = data["wifi"]
    assert isinstance(wifi, dict)
    assert wifi["web_url"] is None
