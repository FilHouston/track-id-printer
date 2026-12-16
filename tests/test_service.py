# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The device service wired with fakes, end to end.

Packets travel through real UDP sockets on localhost (random ports) into the
service, metadata come from the in-process fake NFS server, the button and the
LED are fakes, receipts are written as PNG files. The clock is injected, so
nothing here waits for real time except the worker threads.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from nfs_fake_server import FakeNfsServer, Tree
from packet_builders import build_keep_alive, build_mixer_status, build_player_status
from pdb_builder import SynthArtist, SynthTrack, build_export
from track_id_printer.hardware.button import Gesture, GestureRecogniser
from track_id_printer.hardware.fake import FakeButton, FakeLed, FakeRtc
from track_id_printer.hardware.rtc import RealTimeClock, RtcError
from track_id_printer.library.nfs import RatePacer
from track_id_printer.library.onc_rpc import RpcOptions
from track_id_printer.library.pdb import parse_export
from track_id_printer.network.manager import FakeWifiManager
from track_id_printer.network.wifi import StartAccessPoint
from track_id_printer.printer import PngPrinter
from track_id_printer.printer.bluetooth_setup import FakeBluetoothSetup
from track_id_printer.privileged import PrivilegedActions
from track_id_printer.prodj.listener import ListenerPorts
from track_id_printer.prodj.packets import TrackSlot
from track_id_printer.selection import Reason
from track_id_printer.service import (
    DeviceService,
    Hardware,
    PrinterKind,
    PrintWorker,
    RateLimiter,
    ServiceOptions,
)
from track_id_printer.settings import (
    BehaviourSettings,
    NetworkSettings,
    Settings,
    SettingsStore,
    TracklistSettings,
    WifiNetwork,
    provision_first_start,
    to_receipt_layout,
)
from track_id_printer.sources import ExportPdbFetcher
from track_id_printer.status import MediaReadState
from track_id_printer.ticket import ReceiptContent, ReceiptTrack, render_receipt
from track_id_printer.update.commands import CommandResult

WAIT_S = 5.0
LOCALHOST = "127.0.0.1"
T0 = 1000.0
WALL = datetime(2026, 5, 6, 23, 15, 0)
TRACK_ID = 1234
HALF_WAY_BEAT = 257  # at 128 BPM: 120 s into a 240 s track
FAST = RpcOptions(timeout=0.2, attempts=3)

_BASE_SEND = socket.socket.__mro__[1].sendto  # type: ignore[attr-defined]


class FakeClock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


class ClockedButton:
    """A fake button that is polled at the service clock, so double-press windows expire."""

    def __init__(self, clock: FakeClock, *, double_press: bool) -> None:
        self.fake = FakeButton(GestureRecogniser(double_press_enabled=double_press))
        self._clock = clock

    def poll(self) -> tuple[Gesture, ...]:
        return self.fake.poll(self._clock())


class CloseCounter:
    def __init__(self) -> None:
        self.closed = 0

    def __call__(self) -> None:
        self.closed += 1


@dataclass
class Harness:
    service: DeviceService
    clock: FakeClock
    button: ClockedButton
    led: FakeLed
    rtc: FakeRtc
    wifi: FakeWifiManager
    png_dir: Path
    server: FakeNfsServer
    settings: Settings
    ports: ListenerPorts = field(default_factory=ListenerPorts)
    packets: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(0))
    closer: CloseCounter = field(default_factory=CloseCounter)
    healthy_calls: list[bool] = field(default_factory=list)

    # -- helpers

    def send(self, data: bytes, port: int) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            _BASE_SEND(sender, data, (LOCALHOST, port))
        assert self.packets.acquire(timeout=WAIT_S), "the service did not receive the packet"

    def feed_deck(
        self, *, on_air: bool = False, mixer: bool = False, master: bool = False, **kw: int
    ) -> None:
        """Announce player 1 and send one status packet for the track on its USB stick."""
        ports = self.service.listener_ports
        self.send(build_keep_alive(device_number=1, ip=LOCALHOST), ports.keep_alive)
        if mixer:
            self.send(build_mixer_status(), ports.status)
        self.send(
            build_player_status(
                device_number=1,
                source_player=1,
                slot=TrackSlot.USB,
                rekordbox_id=TRACK_ID,
                on_air=on_air,
                tempo_master=master,
                beat_number_raw=HALF_WAY_BEAT,
                **kw,  # type: ignore[arg-type]
            ),
            ports.status,
        )

    def settle(self, condition: Callable[[], bool], what: str) -> None:
        """Tick and wait (real time, short) until ``condition`` holds."""
        deadline = time.monotonic() + WAIT_S
        while True:
            self.service.tick(self.clock.now)
            if condition():
                return
            assert time.monotonic() < deadline, f"timed out waiting for {what}"
            time.sleep(0.01)

    def wait_for_metadata(self) -> None:
        self.settle(
            lambda: any(deck.title for deck in self.service.status().decks),
            "the track metadata",
        )

    def wait_for_printer(self) -> None:
        # Idle worker and a settled outcome: the worker reports idle a moment before the
        # service has counted the receipt (cooldown, rate limit) at its next tick.
        self.settle(
            lambda: not self.service.status().printer.busy and self.service._queued_print is None,
            "the printer to finish",
        )

    def advance(self, seconds: float) -> None:
        self.clock.now += seconds
        self.service.tick(self.clock.now)

    def press(self) -> None:
        """A short press at the current time, then time for the double-press window to end."""
        self.button.fake.click(self.clock.now)
        self.advance(0.5)

    def receipts(self) -> list[Path]:
        return sorted(self.png_dir.glob("receipt-*.png"))


def export_tree(data: bytes) -> Tree:
    return {"PIONEER": {"rekordbox": {"export.pdb": data}}}


EXPORT = build_export(
    [SynthTrack(TRACK_ID, "Real Title", artist_id=1, duration_s=240)],
    [SynthArtist(1, "Real Artist")],
).data


def make_settings(**overrides: Any) -> Settings:
    base = Settings(
        behaviour=BehaviourSettings(cooldown_s=10),
        tracklist=TracklistSettings(enabled=True, length=10),
    )
    return provision_first_start(replace(base, **overrides))


@pytest.fixture
def server() -> Iterator[FakeNfsServer]:
    with FakeNfsServer(exports={"/C/": export_tree(EXPORT)}) as fake:
        yield fake


@pytest.fixture
def build_harness(
    tmp_path: Path, server: FakeNfsServer, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., Harness]]:
    started: list[Harness] = []

    def build(
        settings: Settings | None = None,
        *,
        wifi: FakeWifiManager | None = None,
        options: ServiceOptions | None = None,
        rtc: FakeRtc | None = None,
        printer: object | None = None,
        **kwargs: object,
    ) -> Harness:
        settings = settings or make_settings()
        store = SettingsStore(tmp_path / "settings" / "settings.json")
        store.save(settings)
        clock = FakeClock()
        button = ClockedButton(clock, double_press=settings.tracklist.enabled)
        led = FakeLed()
        fake_rtc = rtc or FakeRtc(WALL, WALL)
        fake_wifi = wifi or FakeWifiManager()
        png_dir = tmp_path / "png"
        closer = CloseCounter()
        # Never run bluetoothctl on the test machine.
        kwargs.setdefault("bluetooth_setup", FakeBluetoothSetup())
        # The status shows the service's own uptime, not the test machine's.
        kwargs.setdefault("device_uptime", lambda: None)
        harness_options = options or ServiceOptions(
            settings_path=store.path, printer=PrinterKind.PNG, png_dir=png_dir
        )
        service = DeviceService(
            harness_options,
            clock=clock,
            wall_clock=lambda: WALL,
            hardware_factory=lambda _settings: Hardware(
                button, led, fake_rtc, closer, button.fake.recogniser
            ),
            printer=printer  # type: ignore[arg-type]
            or PngPrinter(png_dir, clock=lambda: datetime(2026, 1, 1, tzinfo=UTC)),
            wifi_manager=fake_wifi,
            fetcher=_fetcher(server, clock),
            listener_ports=ListenerPorts(keep_alive=0, status=0),
            **kwargs,  # type: ignore[arg-type]
        )
        harness = Harness(
            service, clock, button, led, fake_rtc, fake_wifi, png_dir, server, settings
        )
        harness.closer = closer
        # Count every packet the service handles, so tests know when it has arrived.
        original = DeviceService._on_packet

        def counting(self: DeviceService, packet: object, now: float) -> None:
            original(self, packet, now)  # type: ignore[arg-type]
            harness.packets.release()

        monkeypatch.setattr(DeviceService, "_on_packet", counting)
        service.start()
        started.append(harness)
        return harness

    yield build
    for harness in started:
        harness.service.shutdown()


def _fetcher(server: FakeNfsServer, clock: FakeClock) -> ExportPdbFetcher:
    return ExportPdbFetcher(
        pacer=RatePacer(1000.0),
        rpc_options=FAST,
        portmapper_port=server.portmap_port,
        clock=clock,
    )


def png_equals(path: Path, expected: Image.Image) -> bool:
    with Image.open(path) as actual:
        return actual.size == expected.size and actual.convert("1").tobytes() == expected.tobytes()


def expected_receipt(harness: Harness) -> Image.Image:
    info = parse_export(EXPORT).track(TRACK_ID)
    assert info is not None
    content = ReceiptContent(
        tracks=(
            ReceiptTrack(
                title=info.title,
                artist=info.artist or "",
                album=info.album or "",
                bpm=info.bpm,
            ),
        ),
        printed_at=WALL,
    )
    return render_receipt(content, to_receipt_layout(harness.settings))


# --- End to end --------------------------------------------------------------------------


def test_single_press_prints_the_playing_track_as_png(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    harness.feed_deck()
    harness.wait_for_metadata()
    harness.press()
    harness.wait_for_printer()

    (receipt,) = harness.receipts()
    assert png_equals(receipt, expected_receipt(harness))
    printer = harness.service.status().printer
    assert printer.last is not None
    assert printer.last.ok

    # The database was read from the "player" and nothing else was mounted.
    assert harness.server.mounts == ["/C/"]
    assert harness.server.violations == []


def test_nothing_playing_prints_nothing(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()
    harness.press()
    assert harness.receipts() == []
    assert not harness.service.status().printable


def test_double_press_prints_the_tracklist(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()
    # Play on air with a mixer present for longer than the history threshold (10 s).
    for _ in range(13):
        harness.feed_deck(on_air=True, mixer=True)
        harness.wait_for_metadata()
        harness.advance(1.0)
    harness.feed_deck(on_air=True, mixer=True)
    harness.button.fake.click(harness.clock.now)
    harness.button.fake.click(harness.clock.now + 0.2)
    harness.advance(0.5)
    harness.wait_for_printer()

    (receipt,) = harness.receipts()
    with Image.open(receipt) as image:
        # The tracklist has its own heading, so it differs from the normal receipt.
        assert not png_equals(receipt, expected_receipt(harness))
        assert image.width == 384


def test_double_press_does_nothing_when_the_tracklist_is_off(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness(make_settings(tracklist=TracklistSettings(enabled=False)))
    harness.feed_deck()
    harness.wait_for_metadata()
    # Without the feature the recogniser reports two single presses; the cooldown
    # makes the second one a no-op, so exactly one receipt is printed.
    harness.button.fake.click(harness.clock.now)
    harness.button.fake.click(harness.clock.now + 0.2)
    harness.advance(0.5)
    harness.wait_for_printer()
    assert len(harness.receipts()) == 1


def test_long_press_opens_the_access_point_and_prints_the_credentials(
    build_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    settings = make_settings(
        network=NetworkSettings(wifi=(WifiNetwork("known-net", "correct-horse-battery"),))
    )
    wifi = FakeWifiManager(visible_ssids=("known-net",), connectable={"known-net"})
    harness = build_harness(settings, wifi=wifi)
    harness.settle(lambda: harness.service.status().wifi.state == "client_connected", "Wi-Fi")
    assert wifi.connected_ssid == "known-net"

    harness.button.fake.press(harness.clock.now)
    harness.advance(5.1)
    harness.settle(lambda: wifi.access_point is not None, "the access point")
    harness.wait_for_printer()

    assert wifi.access_point == StartAccessPoint(
        settings.network.ap_name, settings.network.ap_password, 6
    )
    assert harness.service.status().wifi.state == "access_point"
    # The credentials receipt is the only receipt; it is not a track receipt.
    (receipt,) = harness.receipts()
    assert not png_equals(receipt, expected_receipt(harness))
    assert settings.network.ap_password not in caplog.text
    assert "correct-horse-battery" not in caplog.text


def test_the_access_point_opens_at_power_up_without_known_networks(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    harness.settle(lambda: harness.wifi.access_point is not None, "the access point")
    harness.wait_for_printer()
    assert harness.receipts() == []  # No credentials receipt at power-up (ADR 0014).
    status = harness.service.status().wifi
    assert status.state == "access_point"
    assert status.access_point_ssid == harness.settings.network.ap_name
    assert status.access_point_remaining_s is not None
    harness.service.note_activity()


def test_a_lost_client_connection_is_noticed(build_harness: Callable[..., Harness]) -> None:
    settings = make_settings(
        network=NetworkSettings(wifi=(WifiNetwork("known-net", "password-1234"),))
    )
    wifi = FakeWifiManager(visible_ssids=("known-net",), connectable={"known-net"})
    harness = build_harness(settings, wifi=wifi)
    harness.settle(lambda: harness.service.status().wifi.state == "client_connected", "Wi-Fi")
    wifi.link_up = False
    harness.advance(6.0)  # past the link poll interval
    harness.settle(
        lambda: harness.service.status().wifi.state == "client_connecting", "the lost link"
    )


# --- LED ---------------------------------------------------------------------------------


def test_led_follows_the_selection_cooldown_and_access_point(
    build_harness: Callable[..., Harness],
) -> None:
    settings = make_settings(
        network=NetworkSettings(wifi=(WifiNetwork("known-net", "password-1234"),))
    )
    wifi = FakeWifiManager(visible_ssids=("known-net",), connectable={"known-net"})
    harness = build_harness(settings, wifi=wifi)
    harness.settle(lambda: harness.service.status().wifi.state == "client_connected", "Wi-Fi")

    harness.clock.now = T0 + 1.0  # a quarter breath: visibly lit
    harness.service.tick(harness.clock.now)
    assert harness.led.brightness == 0.0  # nothing playing: dark

    harness.feed_deck()
    harness.wait_for_metadata()
    harness.service.tick(harness.clock.now)
    assert harness.led.brightness > 0.0  # a press would print: breathing

    harness.press()
    harness.advance(0.5)
    assert harness.led.brightness == 0.0  # cooldown: dark
    harness.wait_for_printer()

    harness.button.fake.press(harness.clock.now)
    harness.advance(5.1)
    harness.settle(lambda: harness.service.status().wifi.state == "access_point", "the AP")
    harness.clock.now = T0 + 20.0  # in the "on" phase of the blink
    harness.service.tick(harness.clock.now)
    assert harness.led.brightness == pytest.approx(0.8)


def test_led_brightness_comes_from_the_settings(build_harness: Callable[..., Harness]) -> None:
    settings = make_settings(
        behaviour=BehaviourSettings(led_brightness_percent=40, cooldown_s=10),
        network=NetworkSettings(wifi=(WifiNetwork("known-net", "password-1234"),)),
    )
    wifi = FakeWifiManager(visible_ssids=("known-net",), connectable={"known-net"})
    harness = build_harness(settings, wifi=wifi)
    harness.settle(lambda: harness.service.status().wifi.state == "client_connected", "Wi-Fi")
    harness.button.fake.press(harness.clock.now)
    harness.advance(5.1)
    harness.settle(lambda: harness.service.status().wifi.state == "access_point", "the AP")
    harness.clock.now = T0 + 20.0
    harness.service.tick(harness.clock.now)
    assert harness.led.brightness == pytest.approx(0.4)


# --- Rate limit --------------------------------------------------------------------------


def test_rate_limit_caps_receipts_per_minute(build_harness: Callable[..., Harness]) -> None:
    settings = make_settings(behaviour=BehaviourSettings(cooldown_s=0, rate_limit_per_minute=2))
    harness = build_harness(settings)
    harness.feed_deck()
    harness.wait_for_metadata()
    for _ in range(3):
        harness.press()
        harness.wait_for_printer()
        harness.feed_deck()
    assert len(harness.receipts()) == 2
    assert harness.service.status().rate_limited

    harness.advance(61.0)
    harness.feed_deck()
    harness.wait_for_metadata()
    assert not harness.service.status().rate_limited
    harness.press()
    harness.wait_for_printer()
    assert len(harness.receipts()) == 3


def test_rate_limiter_window() -> None:
    limiter = RateLimiter(2, window_s=60.0)
    assert limiter.allow(0.0)
    limiter.record(0.0)
    limiter.record(10.0)
    assert not limiter.allow(59.9)
    assert limiter.allow(60.0)  # the first one has left the window
    with pytest.raises(ValueError, match="at least 1"):
        RateLimiter(0)


# --- Health, RTC, clock ------------------------------------------------------------------


def test_healthy_is_reported_once_after_the_listener_runs(
    build_harness: Callable[..., Harness],
) -> None:
    seen: list[bool] = []

    def report() -> None:
        seen.append(any(t.name == "prodj-listener" and t.is_alive() for t in threading.enumerate()))

    harness = build_harness(report_healthy=report)
    harness.advance(1.0)
    assert seen == []  # not before the loop has run for 30 s
    harness.advance(29.5)
    harness.advance(1.0)
    harness.advance(1.0)
    assert seen == [True]  # once, with the listener still running
    assert harness.service.status().healthy_reported


def test_a_failing_health_callback_does_not_stop_the_service(
    build_harness: Callable[..., Harness],
) -> None:
    def report() -> None:
        raise RuntimeError("boom")

    harness = build_harness(report_healthy=report)
    harness.advance(31.0)
    harness.advance(1.0)


def test_rtc_is_loaded_at_start(build_harness: Callable[..., Harness]) -> None:
    system_time = datetime(2000, 1, 1)
    rtc = FakeRtc(WALL, system_time)
    harness = build_harness(rtc=rtc)
    assert rtc.calls == ["load_system_time"]
    assert harness.rtc.system_time == WALL


class BrokenRtc:
    def __init__(self) -> None:
        self.calls = 0

    def load_system_time(self) -> None:
        raise RtcError("no device")

    def store_system_time(self) -> None:
        self.calls += 1
        raise RtcError("no device")


def test_a_broken_rtc_does_not_stop_the_start(
    build_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    broken = BrokenRtc()
    harness = build_harness(rtc=broken)
    assert "cannot load the time" in caplog.text
    assert harness.service.store_clock_to_rtc() is False


def test_set_clock_sets_the_system_clock_and_stores_it_in_the_rtc(
    build_harness: Callable[..., Harness],
) -> None:
    set_to: list[datetime] = []
    harness = build_harness(set_system_clock=set_to.append)
    moment = datetime(2026, 7, 8, 9, 10, tzinfo=UTC)
    assert harness.service.set_clock(moment) is True
    assert set_to == [moment]
    assert harness.rtc.calls == ["load_system_time", "store_system_time"]
    with pytest.raises(ValueError, match="time zone"):
        harness.service.set_clock(datetime(2026, 7, 8, 9, 10))


def test_set_clock_reports_a_failing_rtc_but_keeps_the_system_clock(
    build_harness: Callable[..., Harness],
) -> None:
    set_to: list[datetime] = []
    broken: RealTimeClock = BrokenRtc()
    harness = build_harness(rtc=broken, set_system_clock=set_to.append)
    assert harness.service.set_clock(datetime(2026, 7, 8, tzinfo=UTC)) is False
    assert len(set_to) == 1


def test_the_clock_is_known_after_a_successful_load(
    build_harness: Callable[..., Harness],
) -> None:
    assert build_harness().service.status().clock_set is True


def test_a_lost_rtc_time_is_reported_until_the_clock_is_set(
    build_harness: Callable[..., Harness],
) -> None:
    lost = FakeRtc(WALL, WALL, fail_on_load=True)
    harness = build_harness(rtc=lost, set_system_clock=lambda _moment: None)
    assert harness.service.status().clock_set is False
    harness.service.set_clock(datetime(2026, 7, 8, 9, 10, tzinfo=UTC))
    assert harness.service.status().clock_set is True


# --- Status, test print, first start -----------------------------------------------------


def test_status_explains_every_deck(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()
    harness.feed_deck(play_state=0, play_flag=False)  # a deck that is not playing
    harness.wait_for_metadata()
    status = harness.service.status()
    assert status.version
    assert status.uptime_s >= 0
    (deck,) = status.decks
    assert deck.device_number == 1
    assert deck.reason is Reason.NOT_PLAYING
    assert not deck.selected
    assert (deck.title, deck.artist) == ("Real Title", "Real Artist")
    assert not status.printable
    assert not status.mixer_present
    assert [(m.source_player, m.slot, m.state) for m in status.media] == [
        (1, TrackSlot.USB, MediaReadState.READY)
    ]
    assert status.printer.backend == "png"

    harness.feed_deck(mixer=True)
    harness.settle(lambda: harness.service.status().mixer_present, "the mixer")


def test_status_without_wifi(build_harness: Callable[..., Harness]) -> None:
    options = ServiceOptions(wifi=False, printer=PrinterKind.PNG)
    harness = build_harness(options=options)
    assert harness.service.status().wifi.state == "disabled"
    assert not harness.service.status().wifi.enabled
    harness.button.fake.press(harness.clock.now)
    harness.advance(5.1)  # a long press is harmless without Wi-Fi


def test_test_print_writes_a_receipt(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()
    outcome = harness.service.test_print().result(timeout=WAIT_S)
    assert outcome.ok
    assert len(harness.receipts()) == 1


def test_first_start_values_are_generated_and_saved(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    service = DeviceService(
        ServiceOptions(settings_path=path, wifi=False, printer=PrinterKind.PNG, png_dir=tmp_path),
        hardware_factory=lambda _settings: Hardware(FakeButton(), FakeLed(), FakeRtc(WALL, WALL)),
        listener_ports=ListenerPorts(keep_alive=0, status=0),
    )
    service.start()
    try:
        password = service.settings.network.ap_password
        assert password
        assert SettingsStore(path).load().settings.network.ap_password == password
    finally:
        service.shutdown()


def test_an_unreadable_settings_file_is_never_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{ this is not json")
    service = DeviceService(
        ServiceOptions(settings_path=path, wifi=False, printer=PrinterKind.PNG, png_dir=tmp_path),
        hardware_factory=lambda _settings: Hardware(FakeButton(), FakeLed(), FakeRtc(WALL, WALL)),
        listener_ports=ListenerPorts(keep_alive=0, status=0),
    )
    service.start()
    try:
        assert service.settings.network.ap_password  # defaults are used
    finally:
        service.shutdown()
    assert path.read_text() == "{ this is not json"


# --- Printing off the loop ---------------------------------------------------------------


class FailingPrinter:
    def print_receipt(self, image: Image.Image) -> object:
        raise OSError("no paper port")


def test_a_failing_printer_is_recorded_not_raised() -> None:
    worker = PrintWorker(FailingPrinter(), lambda: WALL)
    try:
        outcome = worker.print_receipt(Image.new("1", (8, 8))).result(timeout=WAIT_S)
        assert not outcome.ok
        assert "no paper port" in outcome.detail
        assert not worker.busy
        assert worker.last == outcome
    finally:
        worker.close()


def test_controller_is_not_blocked_by_the_printer() -> None:
    release = threading.Event()

    class Slow:
        def print_receipt(self, image: Image.Image) -> object:
            release.wait(WAIT_S)
            return "done"

    worker = PrintWorker(Slow(), lambda: WALL)
    try:
        future = worker.print_receipt(Image.new("1", (8, 8)))
        assert worker.busy
        assert not future.done()
        release.set()
        assert future.result(timeout=WAIT_S).ok
    finally:
        release.set()
        worker.close()


# --- Shutdown ----------------------------------------------------------------------------


def test_shutdown_releases_everything(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()
    port = harness.service.listener_ports.status
    harness.service.shutdown()
    harness.service.shutdown()
    assert harness.closer.closed == 1
    assert harness.led.brightness == 0.0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind((LOCALHOST, port))
    assert not any(t.name == "prodj-listener" and t.is_alive() for t in threading.enumerate())


def test_sigterm_ends_the_running_service(tmp_path: Path) -> None:
    ready = threading.Event()
    closer = CloseCounter()
    led = FakeLed()
    service = DeviceService(
        ServiceOptions(
            settings_path=tmp_path / "settings.json",
            printer=PrinterKind.PNG,
            png_dir=tmp_path / "png",
            fake_hardware=True,
        ),
        hardware_factory=lambda _settings: Hardware(FakeButton(), led, FakeRtc(WALL, WALL), closer),
        listener_ports=ListenerPorts(keep_alive=0, status=0),
        report_healthy=ready.set,
        healthy_after_s=0.0,
    )

    def stop_by_signal() -> None:
        if ready.wait(WAIT_S):
            time.sleep(0.2)  # let the loop tick a few times
            os.kill(os.getpid(), signal.SIGTERM)
        else:
            service.request_stop()

    watchdog = threading.Timer(WAIT_S * 2, service.request_stop)
    watchdog.start()
    killer = threading.Thread(target=stop_by_signal)
    killer.start()
    try:
        asyncio.run(service.run())
    finally:
        watchdog.cancel()
        killer.join(timeout=WAIT_S)
    assert ready.is_set()
    assert closer.closed == 1
    assert len(led.values) > 1  # the loop ran and updated the LED
    assert led.brightness == 0.0


def test_injected_gestures_are_handled_at_the_next_tick(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    harness.feed_deck()
    harness.wait_for_metadata()
    harness.service.inject_gesture(Gesture.SINGLE)
    harness.advance(0.05)
    harness.wait_for_printer()
    assert len(harness.receipts()) == 1


def test_the_printer_choice_defaults_to_png_with_fake_hardware() -> None:
    assert ServiceOptions(fake_hardware=True).printer_kind is PrinterKind.PNG
    assert ServiceOptions().printer_kind is PrinterKind.SETTINGS
    assert ServiceOptions(printer=PrinterKind.PNG).printer_kind is PrinterKind.PNG


def test_known_networks_become_profiles_at_start(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness(
        make_settings(
            network=NetworkSettings(
                wifi=(WifiNetwork("home", "password-1234"), WifiNetwork("cafe", "")),
                wifi_country="DE",
            )
        )
    )
    harness.settle(lambda: harness.wifi.syncs == 1, "the profile sync")
    assert [(n.ssid, n.password) for n in harness.wifi.known_networks] == [
        ("home", "password-1234"),
        ("cafe", ""),
    ]
    assert harness.wifi.country == "DE"


def test_host_name_is_applied_at_start_only_when_asked_for(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    calls: list[list[str]] = []

    def runner(args: Sequence[str], timeout_s: float) -> CommandResult:
        calls.append(list(args))
        return CommandResult(0)

    settings = make_settings(network=NetworkSettings(host_name="stage-box"))
    options = ServiceOptions(
        settings_path=tmp_path / "settings" / "settings.json",
        printer=PrinterKind.PNG,
        png_dir=tmp_path / "png",
        set_host_name=True,
    )
    harness = build_harness(settings, options=options, privileged=PrivilegedActions(runner))
    harness.settle(lambda: bool(calls), "the host name action")
    assert [call[-1] for call in calls] == ["tip-action@hostname-stage-box.service"]


def test_host_name_is_left_alone_by_default(build_harness: Callable[..., Harness]) -> None:
    calls: list[list[str]] = []

    def runner(args: Sequence[str], timeout_s: float) -> CommandResult:
        calls.append(list(args))
        return CommandResult(0)

    build_harness(privileged=PrivilegedActions(runner))
    time.sleep(0.1)
    assert calls == []
