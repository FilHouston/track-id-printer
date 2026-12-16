# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the Wi-Fi state machine, driven with a fake clock and a fake manager."""

from __future__ import annotations

from track_id_printer.network.manager import FakeWifiManager
from track_id_printer.network.wifi import (
    AccessPointFailed,
    AccessPointStarted,
    ClientConnected,
    ClientConnectFailed,
    ClientLost,
    ConnectClient,
    LedBlink,
    PrintCredentials,
    ScanFinished,
    StartAccessPoint,
    StartScan,
    StopWifi,
    WifiAction,
    WifiConfig,
    WifiState,
    WifiStateMachine,
)

WINDOW = 900.0
AP = StartAccessPoint("ap-net", "secret-pass-123", 6)
CREDENTIALS = PrintCredentials("ap-net", "secret-pass-123", "10.42.0.1")


def make(*known: str) -> WifiStateMachine:
    config = WifiConfig(
        known_ssids=known,
        access_point_ssid="ap-net",
        access_point_password="secret-pass-123",  # noqa: S106
    )
    return WifiStateMachine(config)


def state_of(machine: WifiStateMachine) -> WifiState:
    """Read the state without mypy narrowing it across calls."""
    return machine.state


def open_ssid(machine: WifiStateMachine) -> str | None:
    """Read the property through a call, so that mypy does not narrow it between asserts."""
    return machine.access_point_ssid


def in_access_point(now: float = 0.0) -> WifiStateMachine:
    machine = make()
    machine.start(now)
    assert state_of(machine) is WifiState.ACCESS_POINT
    return machine


def test_initial_state_is_off_and_tick_does_nothing() -> None:
    machine = make("home")
    assert state_of(machine) is WifiState.OFF
    assert machine.tick(1000.0) == []


def test_known_network_found_connects_as_client() -> None:
    machine = make("home")
    assert machine.start(0.0) == [StartScan()]
    assert machine.on_event(ScanFinished(("other", "home")), 2.0) == [ConnectClient("home")]
    assert state_of(machine) is WifiState.CLIENT_CONNECTING
    assert machine.on_event(ClientConnected(), 5.0) == []
    assert state_of(machine) is WifiState.CLIENT_CONNECTED
    # Never an access point, however long it runs.
    assert machine.tick(100000.0) == []
    assert state_of(machine) is WifiState.CLIENT_CONNECTED


def test_known_networks_are_tried_in_priority_order() -> None:
    machine = make("first", "second")
    machine.start(0.0)
    assert machine.on_event(ScanFinished(("second", "first")), 1.0) == [ConnectClient("first")]
    assert machine.on_event(ClientConnectFailed(), 2.0) == [ConnectClient("second")]
    assert machine.on_event(ClientConnected(), 3.0) == []
    assert state_of(machine) is WifiState.CLIENT_CONNECTED


def test_all_candidates_failing_opens_access_point_without_receipt() -> None:
    machine = make("first")
    machine.start(0.0)
    machine.on_event(ScanFinished(("first",)), 1.0)
    actions = machine.on_event(ClientConnectFailed(), 2.0)
    assert actions == [AP, LedBlink(on=True)]
    assert state_of(machine) is WifiState.ACCESS_POINT


def test_connect_without_result_times_out() -> None:
    machine = make("home")
    machine.start(0.0)
    machine.on_event(ScanFinished(("home",)), 1.0)
    assert machine.tick(30.9) == []
    assert machine.tick(31.0) == [AP, LedBlink(on=True)]


def test_unknown_networks_rescan_then_open_access_point() -> None:
    machine = make("home")
    machine.start(0.0)
    assert machine.on_event(ScanFinished(("other",)), 1.0) == []
    assert machine.tick(5.9) == []
    assert machine.tick(6.0) == [StartScan()]
    assert machine.tick(6.1) == []
    # A known network that shows up in a later scan is still used.
    assert machine.on_event(ScanFinished(("home",)), 8.0) == [ConnectClient("home")]


def test_not_found_opens_access_point_after_scan_window() -> None:
    machine = make("home")
    machine.start(0.0)
    machine.on_event(ScanFinished(()), 1.0)
    machine.tick(29.0)  # a rescan in between is fine
    assert machine.tick(30.0) == [AP, LedBlink(on=True)]
    assert state_of(machine) is WifiState.ACCESS_POINT
    assert machine.access_point_deadline == 30.0 + WINDOW


def test_scan_that_never_answers_ends_at_window() -> None:
    machine = make("home")
    machine.start(0.0)
    assert machine.tick(29.9) == []
    assert machine.tick(30.0) == [AP, LedBlink(on=True)]


def test_late_scan_result_after_access_point_opened_is_ignored() -> None:
    machine = make("home")
    machine.start(0.0)
    machine.tick(30.0)
    assert machine.on_event(ScanFinished(("home",)), 31.0) == []
    assert state_of(machine) is WifiState.ACCESS_POINT


def test_no_known_networks_opens_access_point_at_start() -> None:
    machine = make()
    assert machine.start(0.0) == [AP, LedBlink(on=True)]
    assert state_of(machine) is WifiState.ACCESS_POINT


def test_power_up_access_point_never_prints_credentials() -> None:
    machine = make("home")
    actions: list[WifiAction] = machine.start(0.0)
    machine.on_event(ScanFinished(()), 1.0)
    actions += machine.tick(30.0)
    assert not any(isinstance(a, PrintCredentials) for a in actions)


def test_access_point_expires_and_wifi_stays_off() -> None:
    machine = in_access_point()
    assert machine.tick(WINDOW - 0.1) == []
    assert machine.tick(WINDOW) == [LedBlink(on=False), StopWifi()]
    assert state_of(machine) is WifiState.ACCESS_POINT_EXPIRED
    assert machine.access_point_deadline is None
    assert machine.tick(WINDOW * 10) == []
    assert machine.on_event(ClientConnected(), WINDOW * 10) == []
    assert state_of(machine) is WifiState.ACCESS_POINT_EXPIRED


def test_activity_extends_window() -> None:
    machine = in_access_point()
    machine.note_activity(600.0)
    assert machine.access_point_deadline == 600.0 + WINDOW
    assert machine.tick(WINDOW) == []
    assert machine.tick(600.0 + WINDOW) == [LedBlink(on=False), StopWifi()]


def test_activity_never_shortens_window() -> None:
    machine = in_access_point()
    machine.note_activity(0.0)
    machine.note_activity(100.0)
    machine.note_activity(50.0)
    assert machine.access_point_deadline == 100.0 + WINDOW


def test_activity_outside_access_point_is_ignored() -> None:
    machine = make("home")
    machine.note_activity(0.0)
    machine.start(0.0)
    machine.note_activity(1.0)
    assert machine.access_point_deadline is None
    assert machine.tick(2.0) == []


def test_long_press_opens_access_point_and_prints_credentials() -> None:
    machine = make("home")
    machine.start(0.0)
    machine.on_event(ScanFinished(("home",)), 1.0)
    machine.on_event(ClientConnected(), 2.0)
    actions = machine.request_access_point(100.0)
    # The receipt waits for the confirmation that the access point is up.
    assert actions == [AP, LedBlink(on=True)]
    assert state_of(machine) is WifiState.ACCESS_POINT
    assert machine.access_point_deadline == 100.0 + WINDOW
    assert machine.on_event(AccessPointStarted(), 101.0) == [CREDENTIALS]
    assert machine.on_event(AccessPointStarted(), 102.0) == []  # printed once


def test_long_press_after_expiry_reopens_for_one_window() -> None:
    machine = in_access_point()
    machine.tick(WINDOW)
    actions = machine.request_access_point(2000.0)
    assert actions == [AP, LedBlink(on=True)]
    assert machine.on_event(AccessPointStarted(), 2001.0) == [CREDENTIALS]
    assert machine.tick(2000.0 + WINDOW - 1) == []
    assert machine.tick(2000.0 + WINDOW) == [LedBlink(on=False), StopWifi()]


def test_long_press_while_scanning_or_before_start() -> None:
    machine = make("home")
    assert machine.request_access_point(0.0)[0] == AP
    machine = make("home")
    machine.start(0.0)
    assert machine.request_access_point(1.0)[0] == AP
    assert machine.tick(31.0) == []  # the scan window no longer applies


def test_long_press_while_access_point_open_extends_and_reprints_only() -> None:
    machine = in_access_point()
    machine.on_event(AccessPointStarted(), 1.0)
    actions = machine.request_access_point(500.0)
    assert actions == [CREDENTIALS]
    assert machine.access_point_deadline == 500.0 + WINDOW


def test_long_press_while_the_access_point_is_still_starting_prints_once_when_up() -> None:
    machine = in_access_point()  # opened at power-up, not confirmed yet
    assert machine.request_access_point(1.0) == []
    assert machine.request_access_point(2.0) == []
    assert machine.on_event(AccessPointStarted(), 3.0) == [CREDENTIALS]
    assert machine.on_event(AccessPointStarted(), 4.0) == []


def test_no_receipt_for_an_access_point_that_failed_to_start() -> None:
    machine = make("home")
    machine.start(0.0)
    machine.on_event(ScanFinished(("home",)), 1.0)
    machine.on_event(ClientConnected(), 2.0)
    assert machine.request_access_point(100.0) == [AP, LedBlink(on=True)]
    assert machine.on_event(AccessPointFailed(), 101.0) == [LedBlink(on=False), StopWifi()]
    assert machine.on_event(AccessPointStarted(), 102.0) == []  # a late confirmation is ignored
    # A new long press tries again and prints after its own confirmation.
    assert machine.request_access_point(200.0) == [AP, LedBlink(on=True)]
    assert machine.on_event(AccessPointStarted(), 201.0) == [CREDENTIALS]


def test_the_receipt_shows_the_active_access_point_data_not_the_changed_settings() -> None:
    machine = in_access_point()
    machine.on_event(AccessPointStarted(), 1.0)
    machine.update_config(
        WifiConfig(
            known_ssids=(),
            access_point_ssid="new-net",
            access_point_password="new-pass-4567",  # noqa: S106
        )
    )
    assert open_ssid(machine) == "ap-net"
    # Still open: the old, still valid data (no restart, see the module docstring).
    assert machine.request_access_point(500.0) == [CREDENTIALS]
    # After the window the next opening uses the new data.
    machine.tick(500.0 + WINDOW)
    assert open_ssid(machine) is None
    new_ap = StartAccessPoint("new-net", "new-pass-4567", 6)
    assert machine.request_access_point(5000.0) == [new_ap, LedBlink(on=True)]
    assert machine.on_event(AccessPointStarted(), 5001.0) == [
        PrintCredentials("new-net", "new-pass-4567", "10.42.0.1")
    ]
    assert machine.access_point_ssid == "new-net"


def test_lost_connection_retries_forever_and_never_opens_access_point() -> None:
    machine = make("home")
    machine.start(0.0)
    machine.on_event(ScanFinished(("home",)), 1.0)
    machine.on_event(ClientConnected(), 2.0)
    assert machine.on_event(ClientLost(), 100.0) == []
    assert state_of(machine) is WifiState.CLIENT_CONNECTING
    assert machine.tick(100.0) == [ConnectClient("home")]
    assert machine.on_event(ClientConnectFailed(), 105.0) == []
    assert machine.tick(134.9) == []
    assert machine.tick(135.0) == [ConnectClient("home")]
    # A retry without answer times out and is retried again.
    assert machine.tick(165.0) == []
    assert machine.tick(195.0) == [ConnectClient("home")]
    for step in range(1, 200):
        for action in machine.tick(200.0 + step * 30):
            assert isinstance(action, ConnectClient)
        machine.on_event(ClientConnectFailed(), 200.0 + step * 30)
    assert state_of(machine) is WifiState.CLIENT_CONNECTING


def test_lost_connection_recovers() -> None:
    machine = make("home")
    machine.start(0.0)
    machine.on_event(ScanFinished(("home",)), 1.0)
    machine.on_event(ClientConnected(), 2.0)
    machine.on_event(ClientLost(), 50.0)
    machine.tick(50.0)
    machine.on_event(ClientConnected(), 52.0)
    assert state_of(machine) is WifiState.CLIENT_CONNECTED
    # A second drop is handled the same way.
    machine.on_event(ClientLost(), 60.0)
    assert machine.tick(60.0) == [ConnectClient("home")]


def test_access_point_failure_switches_wifi_off_and_long_press_retries() -> None:
    machine = in_access_point()
    assert machine.on_event(AccessPointFailed(), 1.0) == [LedBlink(on=False), StopWifi()]
    assert state_of(machine) is WifiState.ACCESS_POINT_EXPIRED
    assert machine.request_access_point(2.0)[0] == AP


def test_start_twice_is_ignored() -> None:
    machine = make("home")
    machine.start(0.0)
    assert machine.start(1.0) == []


def run_with_manager(machine: WifiStateMachine, manager: FakeWifiManager, now: float) -> None:
    """Execute actions against the fake manager and feed the events back."""
    pending = machine.start(now)
    while pending:
        action = pending.pop(0)
        for event in manager.execute(action):
            pending.extend(machine.on_event(event, now))


def test_with_fake_manager_known_network() -> None:
    manager = FakeWifiManager(visible_ssids=("home",), connectable={"home"})
    machine = make("home")
    run_with_manager(machine, manager, 0.0)
    assert state_of(machine) is WifiState.CLIENT_CONNECTED
    assert manager.connected_ssid == "home"
    assert manager.access_point is None


def test_with_fake_manager_long_press_replaces_client() -> None:
    manager = FakeWifiManager(visible_ssids=("home",), connectable={"home"})
    machine = make("home")
    run_with_manager(machine, manager, 0.0)
    for action in machine.request_access_point(10.0):
        manager.execute(action)
    assert manager.access_point == AP
    assert manager.connected_ssid is None
    for action in machine.tick(10.0 + WINDOW):
        manager.execute(action)
    assert not manager.radio_on
    assert manager.access_point is None
