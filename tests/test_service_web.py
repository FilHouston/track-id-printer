# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The service hosts the web interface on the Wi-Fi address and applies saved settings.

Everything runs against the fakes of ``test_service``; the web server is real
and listens on loopback (the fake Wi-Fi manager reports 127.0.0.1 where the
device would report the client address or ``10.42.0.1``).
"""

from __future__ import annotations

import http.client
import json
import platform
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from PIL import Image

import track_id_printer.service as service_module
from test_service import (
    WAIT_S,
    WALL,
    Harness,
    build_harness,
    expected_receipt,
    make_settings,
    png_equals,
    server,
)
from track_id_printer.network.manager import FakeWifiManager, KnownNetwork
from track_id_printer.privileged import PrivilegedActions
from track_id_printer.service import EXIT_RESTART, PrinterKind, ServiceOptions
from track_id_printer.settings import (
    BehaviourSettings,
    NetworkSettings,
    PrinterSettings,
    ReceiptProfile,
    ReceiptSettings,
    SystemSettings,
    TracklistSettings,
    WifiNetwork,
    to_receipt_layout,
)
from track_id_printer.setup_ui import HookError
from track_id_printer.ticket import ReceiptContent, ReceiptTrack, render_receipt
from track_id_printer.update.apply import ApplyResult
from track_id_printer.update.bundle import MAX_BUNDLE_BYTES
from track_id_printer.update.commands import CommandResult
from track_id_printer.update.target import device_target

__all__ = ["build_harness", "server"]  # Fixtures that pytest picks up from this module.

KNOWN = (WifiNetwork("known-net", "password-1234"),)


def web_options(tmp_path: Path, **changes: object) -> ServiceOptions:
    return ServiceOptions(
        settings_path=tmp_path / "settings" / "settings.json",
        printer=PrinterKind.PNG,
        png_dir=tmp_path / "png",
        web=True,
        web_port=0,
        **changes,  # type: ignore[arg-type]
    )


def connected_wifi() -> FakeWifiManager:
    return FakeWifiManager(visible_ssids=("known-net",), connectable={"known-net"})


def get(url: str, path: str = "/") -> http.client.HTTPResponse:
    parts = urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname or "", parts.port, timeout=5)
    connection.request("GET", path)
    return connection.getresponse()


def wait_until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + WAIT_S
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.01)


# --- Web interface follows the Wi-Fi state -------------------------------------------------


def test_web_interface_is_served_on_the_client_address(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    harness = build_harness(
        make_settings(network=NetworkSettings(wifi=KNOWN)),
        wifi=connected_wifi(),
        options=web_options(tmp_path),
    )
    harness.settle(lambda: harness.service.web_url is not None, "the web interface")
    url = harness.service.web_url
    assert url is not None
    assert urlsplit(url).hostname == "127.0.0.1"
    response = get(url)
    assert response.status == 302  # first run: no admin password yet
    assert response.getheader("Location", "").endswith("/first-run")
    assert harness.service.status().wifi.web_url == url


def test_web_interface_is_served_on_the_access_point_address(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    wifi = FakeWifiManager(access_point_ip="127.0.0.1")
    harness = build_harness(options=web_options(tmp_path), wifi=wifi)
    harness.settle(lambda: harness.service.web_url is not None, "the web interface")
    assert harness.service.status().wifi.state == "access_point"
    assert get(harness.service.web_url or "").status == 302


def test_web_interface_stops_when_the_access_point_window_ends(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    harness = build_harness(options=web_options(tmp_path))
    harness.settle(lambda: harness.service.web_url is not None, "the web interface")
    url = harness.service.web_url
    assert url is not None
    harness.advance(16 * 60.0)  # past the access point window
    harness.settle(lambda: harness.service.web_url is None, "the web interface to stop")
    with pytest.raises(OSError):  # connection refused
        get(url)


def test_web_interface_follows_a_changed_client_address(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    wifi = connected_wifi()
    harness = build_harness(
        make_settings(network=NetworkSettings(wifi=KNOWN)),
        wifi=wifi,
        options=web_options(tmp_path),
    )
    harness.settle(lambda: harness.service.web_url is not None, "the web interface")
    assert (harness.service.web_url or "").startswith("http://127.0.0.1:")
    wifi.client_ip = "127.0.0.2"  # a new DHCP lease
    harness.advance(6.0)  # past the link poll interval
    harness.settle(
        lambda: (harness.service.web_url or "").startswith("http://127.0.0.2:"), "the rebind"
    )
    assert get(harness.service.web_url or "").status == 302


@pytest.mark.parametrize("address", ["169.254.7.7", "0.0.0.0", "not-an-address"])  # noqa: S104
def test_web_interface_never_binds_ethernet_style_addresses(
    build_harness: Callable[..., Harness], tmp_path: Path, address: str
) -> None:
    wifi = connected_wifi()
    wifi.client_ip = address
    harness = build_harness(
        make_settings(network=NetworkSettings(wifi=KNOWN)),
        wifi=wifi,
        options=web_options(tmp_path),
    )
    harness.settle(
        lambda: harness.service.status().wifi.state == "client_connected", "the connection"
    )
    for _ in range(10):
        harness.service.tick(harness.clock.now)
        time.sleep(0.02)
    assert harness.service.web_url is None


def test_web_interface_is_not_started_without_the_option(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    options = ServiceOptions(
        settings_path=tmp_path / "settings" / "settings.json",
        printer=PrinterKind.PNG,
        png_dir=tmp_path / "png",
    )
    harness = build_harness(options=options)
    harness.settle(lambda: harness.service.status().wifi.state == "access_point", "Wi-Fi")
    time.sleep(0.1)
    assert harness.service.web_url is None


def test_web_interface_is_not_started_without_wifi(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    harness = build_harness(options=web_options(tmp_path, wifi=False))
    harness.advance(1.0)
    assert harness.service.web_url is None


def test_default_ports() -> None:
    assert ServiceOptions().web_port_number == 80
    assert ServiceOptions(fake_hardware=True).web_port_number == 8080
    assert ServiceOptions(web_port=8081).web_port_number == 8081


# --- Hooks ---------------------------------------------------------------------------------


def test_status_hook_returns_plain_json_data(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()
    harness.feed_deck()
    harness.wait_for_metadata()
    status = harness.service.hooks.status()
    json.dumps(status)  # nothing but plain data
    assert status["version"] == harness.service.hooks.version
    assert isinstance(status["decks"], list)
    deck = status["decks"][0]
    assert deck["title"] == "Real Title"
    assert status["wifi"]["state"] in {"scanning", "access_point"}  # type: ignore[index]
    assert status["printer"]["backend"] == "png"  # type: ignore[index]


def test_test_print_hook_prints_the_sample_with_the_active_profile(
    build_harness: Callable[..., Harness],
) -> None:
    profile = ReceiptProfile(name="night", event_name="Sample Night", header_text="HEADER")
    harness = build_harness(
        make_settings(receipt=ReceiptSettings(profiles=(profile,), active_profile="night"))
    )
    harness.service.hooks.test_print()
    harness.wait_for_printer()
    (receipt,) = harness.receipts()
    content = ReceiptContent(
        tracks=(
            ReceiptTrack(title="Test Print", artist="Sample Artist", bpm=128.0, is_master=True),
        ),
        printed_at=WALL,
        event_name="Sample Night",
    )
    assert png_equals(receipt, render_receipt(content, to_receipt_layout(harness.settings)))


def test_set_clock_hook_sets_system_clock_and_rtc(build_harness: Callable[..., Harness]) -> None:
    set_values: list[datetime] = []
    harness = build_harness(set_system_clock=set_values.append)
    moment = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    harness.service.hooks.set_clock(moment)
    assert set_values == [moment]
    assert "store_system_time" in harness.rtc.calls
    with pytest.raises(HookError, match="time zone"):
        harness.service.hooks.set_clock(datetime(2026, 6, 1, 12, 0))  # naive


def test_set_clock_hook_reports_missing_privileges(
    build_harness: Callable[..., Harness],
) -> None:
    def refuse(moment: datetime) -> None:
        raise PermissionError(1, "Operation not permitted")

    harness = build_harness(set_system_clock=refuse)
    with pytest.raises(HookError, match="Operation not permitted"):
        harness.service.hooks.set_clock(datetime(2026, 6, 1, 12, 0, tzinfo=UTC))


def test_note_activity_hook_extends_the_access_point(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    harness.settle(lambda: harness.service.status().wifi.state == "access_point", "the AP")
    before = harness.service.status().wifi.access_point_remaining_s
    harness.advance(600.0)
    shrunk = harness.service.status().wifi.access_point_remaining_s
    assert before is not None
    assert shrunk is not None
    assert shrunk < before - 500
    harness.service.hooks.note_activity()
    extended = harness.service.status().wifi.access_point_remaining_s
    assert extended is not None
    assert extended > shrunk + 500


def test_request_restart_stops_the_loop_after_a_short_delay(
    build_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "RESTART_DELAY_S", 0.05)
    harness = build_harness()
    service = harness.service
    assert not service.restart_requested
    service.request_restart()
    assert bool(service.restart_requested)
    wait_until(harness.service._stop_requested.is_set, "the stop request")


def test_exit_code_of_a_restart_is_a_failure_systemd_restarts_on() -> None:
    assert EXIT_RESTART not in (0, 1, 2)
    unit = (
        Path(__file__).parent.parent / "image/files/etc/systemd/system/track-id-printer.service"
    ).read_text(encoding="utf-8")
    assert f"RestartForceExitStatus={EXIT_RESTART}" in unit
    assert "Restart=on-failure" in unit


def test_factory_reset_hook_deletes_settings_and_assets_then_restarts(
    build_harness: Callable[..., Harness], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "RESTART_DELAY_S", 0.05)
    harness = build_harness()
    store = harness.service.store
    store.write_assets({"logo.png": b"x"})
    assert store.path.exists()
    harness.service.hooks.factory_reset()
    assert not store.path.exists()
    assert list(store.assets_dir.iterdir()) == []
    assert harness.service.restart_requested


def test_factory_reset_hook_reports_failure_and_keeps_running(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    path = harness.service.store.path
    path.unlink()
    path.mkdir()
    (path / "x").write_text("x")
    with pytest.raises(HookError):
        harness.service.hooks.factory_reset()
    assert not harness.service.restart_requested


# --- Settings reload -----------------------------------------------------------------------


def reload(harness: Harness, **changes: object) -> None:
    """Pass changed settings to the service and let one tick apply them."""
    harness.settings = replace(harness.settings, **changes)  # type: ignore[arg-type]
    harness.service.hooks.settings_changed(harness.settings)
    harness.advance(0.05)


def test_settings_apply_at_the_next_tick_not_in_the_calling_thread(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    new = replace(harness.settings, system=SystemSettings(time_zone="Europe/Berlin"))
    harness.service.settings_changed(new)
    assert harness.service.settings.system.time_zone == "UTC"
    harness.advance(0.05)
    assert harness.service.settings is new


def test_new_layout_and_event_name_are_used_by_the_next_receipt(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    profile = ReceiptProfile(header_text="NEW HEADER", event_name="New Night")
    reload(harness, receipt=ReceiptSettings(profiles=(profile,), active_profile=profile.name))
    harness.feed_deck()
    harness.wait_for_metadata()
    harness.press()
    harness.wait_for_printer()
    (receipt,) = harness.receipts()
    assert png_equals(receipt, expected_receipt(harness))
    # The same track with the old settings would look different.
    with Image.open(receipt) as image:
        assert image.height > 0
    old = to_receipt_layout(make_settings())
    assert old != to_receipt_layout(harness.settings)


def test_new_cooldown_applies_to_the_next_press(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()  # a cooldown of 10 s
    harness.feed_deck()
    harness.wait_for_metadata()
    reload(harness, behaviour=BehaviourSettings(cooldown_s=0, rate_limit_per_minute=60))
    harness.press()
    harness.wait_for_printer()
    harness.press()
    harness.wait_for_printer()
    assert len(harness.receipts()) == 2


def test_new_rate_limit_applies(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness(
        make_settings(behaviour=BehaviourSettings(cooldown_s=0, rate_limit_per_minute=60))
    )
    harness.feed_deck()
    harness.wait_for_metadata()
    reload(harness, behaviour=BehaviourSettings(cooldown_s=0, rate_limit_per_minute=1))
    harness.press()
    harness.wait_for_printer()
    harness.press()
    harness.wait_for_printer()
    assert len(harness.receipts()) == 1
    assert harness.service.status().rate_limited


def test_led_brightness_changes_without_a_restart(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()
    harness.feed_deck()
    harness.wait_for_metadata()
    for _ in range(40):
        harness.advance(0.1)
    assert max(harness.led.values) > 0.5
    reload(harness, behaviour=BehaviourSettings(led_brightness_percent=20, cooldown_s=10))
    mark = len(harness.led.values)
    for _ in range(60):
        harness.advance(0.1)
    assert 0 < max(harness.led.values[mark:]) <= 0.2


def test_tracklist_switch_reaches_the_gesture_recogniser(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    recogniser = harness.button.fake.recogniser

    def enabled() -> bool:
        return recogniser.double_press_enabled

    assert enabled()
    reload(harness, tracklist=TracklistSettings(enabled=False))
    assert not enabled()
    reload(harness, tracklist=TracklistSettings(enabled=True, length=5))
    assert enabled()


def test_printer_options_replace_the_printer(
    build_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[int] = []
    original = service_module.DeviceService._build_printer

    def recording(self: service_module.DeviceService, settings: object) -> object:
        built.append(settings.printer.serial_speed_baud)  # type: ignore[attr-defined]
        return original(self, settings)  # type: ignore[arg-type]

    monkeypatch.setattr(service_module.DeviceService, "_build_printer", recording)
    harness = build_harness()
    assert built == [9600]
    reload(harness, behaviour=BehaviourSettings(cooldown_s=3))
    assert built == [9600]  # unrelated settings leave the printer alone
    reload(harness, printer=PrinterSettings(serial_speed_baud=115200))
    assert built == [9600, 115200]


def test_new_known_networks_and_country_reach_the_wifi_manager(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    harness.settle(lambda: harness.wifi.syncs == 1, "the first profile sync")
    reload(harness, network=NetworkSettings(wifi=KNOWN, wifi_country="FR"))
    harness.settle(lambda: harness.wifi.syncs == 2, "the second profile sync")
    assert harness.wifi.known_networks == (KnownNetwork("known-net", "password-1234"),)
    assert harness.wifi.country == "FR"
    # Unrelated changes do not touch NetworkManager.
    reload(harness, behaviour=BehaviourSettings(cooldown_s=3))
    time.sleep(0.1)
    assert harness.wifi.syncs == 2


def test_new_host_name_is_applied_once_per_value(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    calls: list[str] = []

    def runner(args: Sequence[str], timeout_s: float) -> CommandResult:
        calls.append(args[-1])
        return CommandResult(0)

    options = web_options(tmp_path, set_host_name=True)
    harness = build_harness(options=options, privileged=PrivilegedActions(runner))
    harness.settle(lambda: len(calls) == 1, "the first host name")
    network = replace(harness.settings.network, host_name="other-name")
    reload(harness, network=network)
    harness.settle(lambda: len(calls) == 2, "the new host name")
    reload(harness, network=network)  # same name again
    time.sleep(0.1)
    assert calls == [
        "tip-action@hostname-track-id-printer.service",
        "tip-action@hostname-other-name.service",
    ]


def test_a_failing_apply_keeps_the_service_running(
    build_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    harness = build_harness()
    harness.service.settings_changed(object())  # type: ignore[arg-type]  # not Settings
    harness.advance(0.05)
    assert "applying the new settings failed" in caplog.text
    harness.advance(0.05)  # still ticking


def test_web_thread_can_save_while_the_loop_runs(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    done = threading.Event()

    def save() -> None:
        for index in range(20):
            harness.service.hooks.settings_changed(
                replace(harness.settings, behaviour=BehaviourSettings(cooldown_s=index))
            )
        done.set()

    thread = threading.Thread(target=save)
    thread.start()
    while not done.is_set():
        harness.advance(0.01)
    thread.join(timeout=5)
    harness.advance(0.05)
    assert harness.service.settings.behaviour.cooldown_s == 19


# --- Status content ------------------------------------------------------------------------


def test_status_lists_the_announced_players_and_the_mixer(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    harness.feed_deck(mixer=True)
    players = harness.service.status().players
    assert [(p.device_number, p.kind, p.address) for p in players] == [(1, "player", "127.0.0.1")]
    assert players[0].name
    data = harness.service.hooks.status()
    assert data["players"][0]["address"] == "127.0.0.1"  # type: ignore[index]


def test_players_that_went_quiet_are_dropped(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()
    harness.feed_deck()
    assert harness.service.status().players
    harness.advance(service_module.PLAYER_TIMEOUT_S + 1)
    assert harness.service.status().players == ()


def test_player_log_names_first_status_loss_and_return(
    build_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="track_id_printer.service")
    harness = build_harness()
    harness.feed_deck()
    harness.settle(lambda: harness.service.status().players != (), "the player to show up")
    harness.settle(
        lambda: "first status packet from device 1" in caplog.text, "the first status log"
    )
    harness.feed_deck()  # Further packets must not log again.
    harness.advance(service_module.PLAYER_TIMEOUT_S + 1)
    harness.advance(1)  # Lost is logged once, not at every tick.
    assert caplog.text.count("device 1 lost") == 1
    harness.feed_deck()
    harness.settle(lambda: "device 1 is back" in caplog.text, "the return log")
    assert caplog.text.count("first status packet from device 1") == 1


def test_status_keeps_the_last_ten_prints_newest_first(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    for _ in range(12):
        harness.service.hooks.test_print()
        harness.wait_for_printer()
    recent = harness.service.status().recent_prints
    assert len(recent) == service_module.RECENT_PRINTS == 10
    assert all(entry.ok for entry in recent)
    assert [e.at for e in recent] == sorted((e.at for e in recent), reverse=True)


def test_dj_link_traffic_is_remembered_for_the_update_check(
    build_harness: Callable[..., Harness],
) -> None:
    harness = build_harness()
    assert not harness.service.dj_link_seen_within(60.0)
    harness.feed_deck()
    assert harness.service.dj_link_seen_within(60.0)
    harness.clock.now += 61.0
    assert not harness.service.dj_link_seen_within(60.0)


# --- Software update -----------------------------------------------------------------------


def test_update_support_applies_with_the_configured_keys_and_remounts(
    build_harness: Callable[..., Harness], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    units: list[str] = []

    def runner(args: Sequence[str], timeout_s: float) -> CommandResult:
        units.append(args[-1])
        return CommandResult(0)

    seen: dict[str, object] = {}

    def fake_apply(bundle: Path, **kwargs: object) -> ApplyResult:
        seen.update(kwargs, bundle=bundle, remounted=list(units))
        return ApplyResult("2.0", "1.0", "key", trial=True)

    monkeypatch.setattr(service_module, "apply_bundle", fake_apply)
    keys, root = tmp_path / "keys", tmp_path / "data"
    options = web_options(
        tmp_path, updates=True, remount_data=True, update_keys_dir=keys, update_root=root
    )
    harness = build_harness(options=options, privileged=PrivilegedActions(runner))
    support = harness.service.update_support()
    result = support.apply(tmp_path / "x.tipbundle")
    assert result.version == "2.0"
    assert seen["keys_dir"] == keys
    assert seen["root"] == root
    assert seen["target"] == device_target()
    # Writable while it ran, read-only again afterwards.
    assert seen["remounted"] == ["tip-action@data-rw.service"]
    assert units[-2:] == ["tip-action@data-rw.service", "tip-action@data-ro.service"]
    assert support.max_bytes == MAX_BUNDLE_BYTES


def test_update_support_knows_about_players(build_harness: Callable[..., Harness]) -> None:
    harness = build_harness()
    support = harness.service.update_support()
    assert not support.dj_link_seen_within(60.0)
    harness.feed_deck()
    assert support.dj_link_seen_within(60.0)


def test_update_reboot_goes_through_the_privileged_action(
    build_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "REBOOT_DELAY_S", 0.02)
    calls: list[list[str]] = []

    def runner(args: Sequence[str], timeout_s: float) -> CommandResult:
        calls.append(list(args))
        return CommandResult(0)

    harness = build_harness(privileged=PrivilegedActions(runner))
    harness.service.update_support().request_reboot()
    wait_until(lambda: bool(calls), "the reboot")
    assert calls[-1][-2:] == ["--no-block", "tip-action@reboot.service"]


def test_restart_hook_reboots_the_device_through_the_privileged_action(
    build_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "REBOOT_DELAY_S", 0.02)
    calls: list[list[str]] = []

    def runner(args: Sequence[str], timeout_s: float) -> CommandResult:
        calls.append(list(args))
        return CommandResult(0)

    harness = build_harness(privileged=PrivilegedActions(runner))
    harness.service.hooks.restart()
    wait_until(lambda: bool(calls), "the reboot")
    assert calls[-1][-2:] == ["--no-block", "tip-action@reboot.service"]
    assert not harness.service.restart_requested


def test_status_shows_the_device_uptime_or_falls_back_to_the_service(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    harness = build_harness(device_uptime=lambda: 86400.5)
    assert harness.service.status().uptime_s == 86400.5
    fallback = build_harness()
    assert 0 <= fallback.service.status().uptime_s < 3600


def test_device_uptime_is_read_from_proc_uptime(tmp_path: Path) -> None:
    proc = tmp_path / "uptime"
    proc.write_text("12345.67 54321.00\n", encoding="ascii")
    assert service_module.read_device_uptime(proc) == 12345.67
    proc.write_text("garbage", encoding="ascii")
    assert service_module.read_device_uptime(proc) is None
    assert service_module.read_device_uptime(tmp_path / "missing") is None


def test_the_update_form_is_only_in_the_web_app_when_enabled(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    harness = build_harness(options=web_options(tmp_path))
    assert harness.service._create_web_app("127.0.0.1").extensions["setup_ui"].updates is None
    enabled = build_harness(options=web_options(tmp_path, updates=True))
    app = enabled.service._create_web_app("127.0.0.1")
    assert app.extensions["setup_ui"].updates is not None


def test_device_target_follows_the_interpreter_and_cpu() -> None:
    target = device_target()
    assert target.python_tag == f"cp{sys.version_info.major}{sys.version_info.minor}"
    assert target.platform_tag == f"manylinux_2_28_{platform.machine()}"
    assert target.image_api == 1
