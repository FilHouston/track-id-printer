# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the settings pages: behaviour, printer, network and system."""

# ruff: noqa: S105, S106

from __future__ import annotations

import json
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import pytest

from setup_ui_helpers import (
    PASSWORD,
    Env,
    make_env,
    make_logged_in,
    page_token,
)
from track_id_printer.printer.bluetooth_setup import BluetoothDevice
from track_id_printer.settings import (
    BreathingSpeed,
    LoadStatus,
    PrinterTransport,
    WifiNetwork,
    verify_password,
)
from track_id_printer.setup_ui import HookError
from track_id_printer.setup_ui.app import MAX_REQUEST_BYTES

BEHAVIOUR = {
    "cooldown_s": "20",
    "max_tracks": "1",
    "rate_limit_per_minute": "6",
    "led_brightness_percent": "50",
    "led_breathing": "fast",
    "tracklist_enabled": "on",
    "tracklist_length": "5",
    "mid_track_min_percent": "20",
    "mid_track_max_percent": "80",
}
PRINTER = {
    "transport": "bluetooth",
    "bluetooth_address": "02:00:00:00:00:0A",
    "bluetooth_channel": "2",
    "paper_width_mm": "80",
    "heating_time": "100",
    "heating_dots": "7",
    "serial_speed_baud": "115200",
    "feed_lines": "2",
    "cutter": "on",
}


def html_of(response) -> str:  # type: ignore[no-untyped-def]
    return str(response.get_data(as_text=True))


# ---------------------------------------------------------------------------
# Access, navigation, security of the pages
# ---------------------------------------------------------------------------

PAGES = ("/", "/receipt", "/behaviour", "/printer", "/network", "/system", "/status")


@pytest.mark.parametrize("path", [*PAGES, "/system/export"])
def test_settings_pages_need_a_login(tmp_path: Path, path: str) -> None:
    env = make_env(tmp_path)
    response = env.client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


@pytest.mark.parametrize(
    "path",
    [
        "/behaviour",
        "/printer",
        "/printer/test-print",
        "/printer/bluetooth/search",
        "/printer/bluetooth/use",
        "/network/wifi",
        "/network/general",
        "/network/access-point",
        "/system/time-zone",
        "/system/password",
        "/system/clock",
        "/system/import",
        "/system/restart",
        "/system/factory-reset",
    ],
)
def test_settings_posts_need_a_login_and_a_token(tmp_path: Path, path: str) -> None:
    env = make_env(tmp_path)
    anonymous = env.post(path, {"cooldown_s": "1"})
    assert anonymous.status_code == 302
    assert anonymous.headers["Location"].endswith("/login")
    logged_in = make_logged_in(tmp_path / "second")
    assert logged_in.client.post(path, data={"cooldown_s": "1"}).status_code == 403
    assert not set(logged_in.hooks.calls) - {"note_activity"}


def test_every_page_renders_with_navigation(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    for path in PAGES:
        response = env.client.get(path)
        assert response.status_code == 200
        html = html_of(response)
        for label in ("Receipt", "Behaviour", "Printer", "Network", "System", "Status"):
            assert f">{label}</a>" in html


def test_pages_use_no_inline_script_style_or_external_resource(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    for path in PAGES:
        html = html_of(env.client.get(path))
        assert "<style" not in html
        assert " style=" not in html
        assert "http://" not in html
        assert "https://" not in html
        assert " onclick=" not in html
        scripts = [line for line in html.splitlines() if "<script" in line]
        assert all('src="/static/app.js"' in line for line in scripts)


def test_every_post_on_the_settings_pages_notes_activity(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.post("/behaviour", BEHAVIOUR, token_from="/behaviour")
    env.post("/behaviour", {**BEHAVIOUR, "cooldown_s": "x"}, token_from="/behaviour")
    env.post("/printer/test-print", token_from="/printer")
    assert env.hooks.calls.count("note_activity") == 3


# ---------------------------------------------------------------------------
# Behaviour
# ---------------------------------------------------------------------------


def test_behaviour_page_shows_the_stored_values(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    html = html_of(env.client.get("/behaviour"))
    assert 'name="cooldown_s"' in html
    assert 'value="10"' in html
    assert "Advanced" in html
    assert '<option value="normal" selected>' in html


def test_behaviour_round_trip(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.post("/behaviour", BEHAVIOUR, token_from="/behaviour")
    assert response.status_code == 302
    saved = env.settings()
    assert saved.behaviour.cooldown_s == 20
    assert saved.behaviour.max_tracks == 1
    assert saved.behaviour.rate_limit_per_minute == 6
    assert saved.behaviour.led_brightness_percent == 50
    assert saved.behaviour.led_breathing is BreathingSpeed.FAST
    assert saved.behaviour.mid_track_min_percent == 20
    assert saved.behaviour.mid_track_max_percent == 80
    assert saved.tracklist.enabled is True
    assert saved.tracklist.length == 5
    assert env.hooks.saved[-1] == saved
    page = html_of(env.client.get("/behaviour"))
    assert 'value="20"' in page
    assert "Behaviour settings saved." in page


def test_behaviour_checkbox_off_is_saved(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.post("/behaviour", BEHAVIOUR, token_from="/behaviour")
    env.post("/behaviour", {k: v for k, v in BEHAVIOUR.items() if k != "tracklist_enabled"})
    assert env.settings().tracklist.enabled is False


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("cooldown_s", "121", "must be between 0 and 120"),
        ("cooldown_s", "ten", "must be a whole number"),
        ("cooldown_s", "", "must be a whole number"),
        ("max_tracks", "3", "must be between 1 and 2"),
        ("rate_limit_per_minute", "0", "must be between 1 and 60"),
        ("led_brightness_percent", "5", "must be between 10 and 100"),
        ("led_breathing", "furious", "must be slow, normal or fast"),
        ("tracklist_length", "2", "must be between 3 and 20"),
        ("mid_track_min_percent", "101", "must be between 0 and 100"),
        ("mid_track_min_percent", "90", "must be less than mid_track_max_percent"),
    ],
)
def test_behaviour_rejects_invalid_input_with_field_errors(
    tmp_path: Path, field: str, value: str, message: str
) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    response = env.post("/behaviour", {**BEHAVIOUR, field: value}, token_from="/behaviour")
    assert response.status_code == 422
    html = html_of(response)
    assert f'id="{field}-error"' in html
    assert message in html
    assert "Nothing was saved" in html
    assert env.settings() == before
    assert "settings_changed" not in env.hooks.calls


def test_behaviour_error_keeps_what_the_user_typed(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.post("/behaviour", {**BEHAVIOUR, "cooldown_s": "500"}, token_from="/behaviour")
    html = html_of(response)
    assert 'value="500"' in html
    assert 'value="50"' in html  # the other fields keep their typed values


def test_behaviour_advanced_section_opens_on_its_errors(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.post(
        "/behaviour", {**BEHAVIOUR, "mid_track_min_percent": "95"}, token_from="/behaviour"
    )
    assert "<details open>" in html_of(response)


# ---------------------------------------------------------------------------
# Printer
# ---------------------------------------------------------------------------


def test_printer_round_trip(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.post("/printer", PRINTER, token_from="/printer")
    assert response.status_code == 302
    printer = env.settings().printer
    assert printer.transport is PrinterTransport.BLUETOOTH
    assert printer.bluetooth_address == "02:00:00:00:00:0A"
    assert printer.bluetooth_channel == 2
    assert printer.paper_width_mm == 80
    assert (printer.heating_time, printer.heating_dots) == (100, 7)
    assert printer.serial_speed_baud == 115200
    assert printer.feed_lines == 2
    assert printer.cutter is True
    assert printer.paper_out_indication is False  # the checkbox was not sent
    assert 'value="100"' in html_of(env.client.get("/printer"))


def test_printer_empty_density_means_printer_default(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.post("/printer", PRINTER, token_from="/printer")
    env.post("/printer", {**PRINTER, "heating_time": "", "heating_dots": ""})
    printer = env.settings().printer
    assert printer.heating_time is None
    assert printer.heating_dots is None


@pytest.mark.parametrize(
    ("changes", "field", "message"),
    [
        ({"paper_width_mm": "60"}, "paper_width_mm", "must be one of 58, 80"),
        ({"serial_speed_baud": "1200"}, "serial_speed_baud", "must be one of 9600"),
        ({"feed_lines": "11"}, "feed_lines", "must be between 0 and 10"),
        ({"heating_dots": ""}, "heating_time", "must be set together"),
        ({"heating_time": "2"}, "heating_time", "must be between 3 and 255"),
        ({"heating_dots": "300"}, "heating_dots", "must be between 1 and 255"),
        ({"heating_dots": "many"}, "heating_dots", "must be a whole number"),
        ({"transport": "usb"}, "transport", "must be bluetooth or serial"),
        ({"bluetooth_address": "02:00:00:00:00"}, "bluetooth_address", "six pairs of hex"),
        ({"bluetooth_address": "02:00:00:00:00:0G"}, "bluetooth_address", "six pairs of hex"),
        ({"bluetooth_channel": "31"}, "bluetooth_channel", "must be between 1 and 30"),
        ({"bluetooth_channel": "0"}, "bluetooth_channel", "must be between 1 and 30"),
    ],
)
def test_printer_rejects_invalid_input(
    tmp_path: Path, changes: dict[str, str], field: str, message: str
) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    response = env.post("/printer", {**PRINTER, **changes}, token_from="/printer")
    assert response.status_code == 422
    html = html_of(response)
    assert f'id="{field}-error"' in html
    assert message in html
    assert env.settings() == before


def test_printer_address_is_stored_in_canonical_form(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.post(
        "/printer", {**PRINTER, "bluetooth_address": " 02-00-00-00-00-0a "}, token_from="/printer"
    )
    assert env.settings().printer.bluetooth_address == "02:00:00:00:00:0A"


def test_printer_serial_transport_and_an_empty_address_are_allowed(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.post(
        "/printer",
        {**PRINTER, "transport": "serial", "bluetooth_address": ""},
        token_from="/printer",
    )
    assert response.status_code == 302
    printer = env.settings().printer
    assert printer.transport is PrinterTransport.SERIAL
    assert printer.bluetooth_address == ""


def test_bluetooth_search_lists_the_devices_found(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.hooks.bluetooth_devices = (
        BluetoothDevice("02:00:00:00:00:01", "Receipt <printer>"),
        BluetoothDevice("02:00:00:00:00:02", ""),
    )
    response = env.post("/printer/bluetooth/search", token_from="/printer")
    assert response.status_code == 200
    html = html_of(response)
    assert "Receipt &lt;printer&gt;" in html  # escaped
    assert "02:00:00:00:00:02" in html
    assert "no name" in html
    assert html.count("Use this printer") == 2
    assert env.hooks.calls.count("bluetooth_scan") == 1


def test_bluetooth_search_marks_the_printer_in_use(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.post(
        "/printer", {**PRINTER, "bluetooth_address": "02:00:00:00:00:01"}, token_from="/printer"
    )
    html = html_of(env.post("/printer/bluetooth/search", token_from="/printer"))
    assert "in use" in html
    assert "Use this printer" not in html


def test_bluetooth_search_without_results_and_with_failure(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.hooks.bluetooth_devices = ()
    html = html_of(env.post("/printer/bluetooth/search", token_from="/printer"))
    assert "No Bluetooth device found" in html
    env.hooks.fail["bluetooth_scan"] = HookError("No default controller available")
    response = env.post("/printer/bluetooth/search", token_from="/printer")
    assert response.status_code == 302
    assert "No default controller available" in html_of(env.client.get("/printer"))


def test_using_a_found_device_trusts_and_saves_it(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.post("/printer", {**PRINTER, "transport": "serial"}, token_from="/printer")
    response = env.post(
        "/printer/bluetooth/use", {"address": "02:00:00:00:00:01"}, token_from="/printer"
    )
    assert response.status_code == 302
    printer = env.settings().printer
    assert printer.transport is PrinterTransport.BLUETOOTH
    assert printer.bluetooth_address == "02:00:00:00:00:01"
    assert printer.paper_width_mm == 80  # the rest is kept
    assert env.hooks.trusted == ["02:00:00:00:00:01"]
    assert env.hooks.saved[-1] == env.settings()  # the service is told
    assert "saved and trusted" in html_of(env.client.get("/printer"))


def test_a_failed_trust_still_saves_the_address(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.hooks.fail["bluetooth_trust"] = HookError("Device 02:00:00:00:00:01 not available")
    env.post("/printer/bluetooth/use", {"address": "02:00:00:00:00:01"}, token_from="/printer")
    assert env.settings().printer.bluetooth_address == "02:00:00:00:00:01"
    html = html_of(env.client.get("/printer"))
    assert "trusting it failed" in html
    assert "not available" in html


@pytest.mark.parametrize("address", ["", "printer", "02:00:00:00:00", "02:00:00:00:00:01;id"])
def test_using_an_invalid_address_changes_nothing(tmp_path: Path, address: str) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    response = env.post("/printer/bluetooth/use", {"address": address}, token_from="/printer")
    assert response.status_code == 302
    assert env.settings() == before
    assert env.hooks.trusted == []
    assert "Choose a device" in html_of(env.client.get("/printer"))


def test_test_print_calls_the_hook(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.post("/printer/test-print", token_from="/printer")
    assert response.status_code == 302
    assert "test_print" in env.hooks.calls
    assert "Test print started." in html_of(env.client.get("/printer"))


def test_test_print_failure_is_shown(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.hooks.fail["test_print"] = HookError("printer not connected")
    env.post("/printer/test-print", token_from="/printer")
    assert "printer not connected" in html_of(env.client.get("/printer"))


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

HOME_WIFI = "Home Wi-Fi"
WIFI_PASSWORD = "swordfish-1234"


def add_wifi(env: Env, ssid: str = HOME_WIFI, password: str = WIFI_PASSWORD, priority: str = "50"):  # type: ignore[no-untyped-def]
    """Submit the Wi-Fi form like a browser: all stored rows unchanged, plus the new one."""
    form = {
        "wifi_ssid_new": ssid,
        "wifi_password_new": password,
        "wifi_priority_new": priority,
    }
    for index, net in enumerate(env.settings().network.wifi):
        form[f"wifi_ssid_{index}"] = net.ssid
        form[f"wifi_priority_{index}"] = str(net.priority)
    return env.post("/network/wifi", form, token_from="/network")


def test_adding_a_wifi_network(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = add_wifi(env)
    assert response.status_code == 302
    assert env.settings().network.wifi == (WifiNetwork(HOME_WIFI, WIFI_PASSWORD, 50),)
    html = html_of(env.client.get("/network"))
    assert HOME_WIFI in html
    assert WIFI_PASSWORD not in html


def test_networks_are_kept_in_priority_order(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env, "Low", priority="10")
    add_wifi(env, "High", priority="90")
    assert [n.ssid for n in env.settings().network.wifi] == ["High", "Low"]


def wifi_form(env: Env, **changes: str) -> dict[str, str]:
    """Form of the stored network at index 0."""
    form = {"wifi_ssid_0": HOME_WIFI, "wifi_priority_0": "50"}
    form.update(changes)
    return form


def test_changing_priority_keeps_the_password(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env)
    response = env.post(
        "/network/wifi", wifi_form(env, wifi_priority_0="75"), token_from="/network"
    )
    assert response.status_code == 302
    assert env.settings().network.wifi == (WifiNetwork(HOME_WIFI, WIFI_PASSWORD, 75),)


def test_changing_the_password_of_a_network(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env)
    env.post(
        "/network/wifi", wifi_form(env, wifi_password_0="a new password"), token_from="/network"
    )
    assert env.settings().network.wifi[0].password == "a new password"


def test_removing_a_network(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env)
    add_wifi(env, "Other", priority="10")
    env.post(
        "/network/wifi",
        wifi_form(env, wifi_remove_0="on", wifi_ssid_1="Other", wifi_priority_1="10"),
        token_from="/network",
    )
    assert [n.ssid for n in env.settings().network.wifi] == ["Other"]


def test_an_open_network_has_no_password(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env, "Cafe", password="")
    assert env.settings().network.wifi == (WifiNetwork("Cafe", "", 50),)


@pytest.mark.parametrize(
    ("ssid", "password", "priority", "field", "message"),
    [
        ("", "longenough1", "50", "wifi_ssid_new", "must be 1 to 32 bytes"),
        ("x" * 33, "longenough1", "50", "wifi_ssid_new", "must be 1 to 32 bytes"),
        ("Net", "short", "50", "wifi_password_new", "must be empty (open network) or 8 to 63"),
        ("Net", "longenough1", "101", "wifi_priority_new", "must be between 0 and 100"),
        ("Net", "longenough1", "high", "wifi_priority_new", "must be a whole number"),
    ],
)
def test_invalid_wifi_networks_are_rejected(
    tmp_path: Path, ssid: str, password: str, priority: str, field: str, message: str
) -> None:
    env = make_logged_in(tmp_path)
    response = add_wifi(env, ssid, password, priority)
    assert response.status_code == 422
    html = html_of(response)
    assert f'id="{field}-error"' in html
    assert message in html
    assert env.settings().network.wifi == ()
    assert password not in html


def test_a_duplicate_ssid_is_rejected(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env)
    response = add_wifi(env)
    assert response.status_code == 422
    assert "duplicate SSID" in html_of(response)


def test_an_empty_wifi_form_changes_nothing(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    response = env.post("/network/wifi", {}, token_from="/network")
    assert response.status_code == 302
    assert env.settings() == before


def test_a_stale_wifi_form_is_refused(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env)
    response = env.post(
        "/network/wifi",
        wifi_form(env, wifi_ssid_0="Some other network", wifi_remove_0="on"),
        token_from="/network",
    )
    assert response.status_code == 422
    assert "changed" in html_of(response)
    assert len(env.settings().network.wifi) == 1


def test_wifi_country_and_host_name(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.post(
        "/network/general", {"wifi_country": "gb", "host_name": "Printer-1"}, token_from="/network"
    )
    assert response.status_code == 302
    network = env.settings().network
    assert network.wifi_country == "GB"
    assert network.host_name == "printer-1"


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"wifi_country": "DEU"}, "wifi_country"),
        ({"wifi_country": ""}, "wifi_country"),
        ({"host_name": "not a host"}, "host_name"),
        ({"host_name": "-leading"}, "host_name"),
    ],
)
def test_invalid_general_network_settings(
    tmp_path: Path, changes: dict[str, str], field: str
) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    form = {"wifi_country": "DE", "host_name": "box", **changes}
    response = env.post("/network/general", form, token_from="/network")
    assert response.status_code == 422
    assert f'id="{field}-error"' in html_of(response)
    assert env.settings() == before


def test_access_point_settings_and_password(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    old_password = env.settings().network.ap_password
    form = {"ap_name": "my-box", "ap_password": "", "ap_window_min": "30"}
    assert env.post("/network/access-point", form, token_from="/network").status_code == 302
    network = env.settings().network
    assert (network.ap_name, network.ap_window_min) == ("my-box", 30)
    assert network.ap_password == old_password  # empty keeps the password
    form["ap_password"] = "a brand new passphrase"
    env.post("/network/access-point", form, token_from="/network")
    assert env.settings().network.ap_password == "a brand new passphrase"


def test_passwords_are_never_rendered(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env)
    env.post(
        "/network/access-point",
        {"ap_name": "my-box", "ap_password": "a brand new passphrase", "ap_window_min": "15"},
        token_from="/network",
    )
    secrets_ = [WIFI_PASSWORD, "a brand new passphrase", PASSWORD]
    for path in PAGES:
        html = html_of(env.client.get(path))
        for secret in secrets_:
            assert secret not in html
    stored = env.settings()
    assert stored.system.admin_password_hash is not None
    for path in ("/network", "/system"):
        assert stored.system.admin_password_hash not in html_of(env.client.get(path))
    # Also not after a rejected form.
    rejected = env.post(
        "/network/access-point",
        {"ap_name": "bad name!", "ap_password": "another long passphrase", "ap_window_min": "15"},
        token_from="/network",
    )
    assert rejected.status_code == 422
    assert "another long passphrase" not in html_of(rejected)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"ap_name": ""}, "ap_name"),
        ({"ap_name": "bad name!"}, "ap_name"),
        ({"ap_password": "tooshort"}, "ap_password"),
        ({"ap_window_min": "4"}, "ap_window_min"),
        ({"ap_window_min": "61"}, "ap_window_min"),
    ],
)
def test_invalid_access_point_settings(tmp_path: Path, changes: dict[str, str], field: str) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    form = {"ap_name": "my-box", "ap_password": "", "ap_window_min": "15", **changes}
    response = env.post("/network/access-point", form, token_from="/network")
    assert response.status_code == 422
    assert f'id="{field}-error"' in html_of(response)
    assert env.settings() == before


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------


def test_time_zone_round_trip_and_validation(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    assert (
        env.post("/system/time-zone", {"time_zone": "Asia/Tokyo"}, token_from="/system").status_code
        == 302
    )
    assert env.settings().system.time_zone == "Asia/Tokyo"
    response = env.post("/system/time-zone", {"time_zone": "Nowhere/Land"}, token_from="/system")
    assert response.status_code == 422
    assert 'id="time_zone-error"' in html_of(response)
    assert env.settings().system.time_zone == "Asia/Tokyo"


def test_system_page_shows_version_and_time_zone_suggestions(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    html = html_of(env.client.get("/system"))
    assert "Software version 1.2.3" in html
    assert '<select id="time_zone" name="time_zone"' in html
    assert '<option value="Europe/Berlin">Europe/Berlin</option>' in html
    assert "data-fill-time-zone" in html
    assert "data-clock-form" in html


def test_changing_the_admin_password(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    second = env.app.test_client()
    second_token = page_token(second.get("/login"))
    second.post("/login", data={"password": PASSWORD, "csrf_token": second_token})
    assert second.get("/").status_code == 200
    form = {
        "current_password": PASSWORD,
        "new_password": "a much better password",
        "new_password_confirm": "a much better password",
    }
    response = env.post("/system/password", form, token_from="/system")
    assert response.status_code == 302
    stored = env.settings().system.admin_password_hash
    assert verify_password("a much better password", stored)
    assert not verify_password(PASSWORD, stored)
    assert env.client.get("/system").status_code == 200  # this session continues
    assert second.get("/").status_code == 302  # others end
    env.post("/logout", token_from="/")
    assert env.login(PASSWORD).status_code == 401
    assert env.login("a much better password").status_code == 302


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"current_password": "wrong password"}, "current_password"),
        ({"new_password": "short", "new_password_confirm": "short"}, "new_password"),
        ({"new_password_confirm": "different from the other"}, "new_password_confirm"),
    ],
)
def test_password_change_is_validated(tmp_path: Path, changes: dict[str, str], field: str) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings().system.admin_password_hash
    form = {
        "current_password": PASSWORD,
        "new_password": "a much better password",
        "new_password_confirm": "a much better password",
        **changes,
    }
    response = env.post("/system/password", form, token_from="/system")
    assert response.status_code == 422
    html = html_of(response)
    assert f'id="{field}-error"' in html
    assert "a much better password" not in html
    assert env.settings().system.admin_password_hash == before


def test_password_change_counts_failures_towards_the_lock(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    form = {
        "current_password": "wrong password",
        "new_password": "a much better password",
        "new_password_confirm": "a much better password",
    }
    for _ in range(5):
        env.post("/system/password", form, token_from="/system")
    form["current_password"] = PASSWORD
    response = env.post("/system/password", form, token_from="/system")
    assert response.status_code == 429
    assert verify_password(PASSWORD, env.settings().system.admin_password_hash)


def test_clock_is_set_from_the_browser_time(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    moment = datetime(2026, 12, 4, 21, 30, 15, tzinfo=UTC)
    response = env.post(
        "/system/clock",
        {"browser_time_ms": str(int(moment.timestamp() * 1000))},
        token_from="/system",
    )
    assert response.status_code == 302
    assert env.hooks.clock_values == [moment]
    assert "Clock set to 2026-12-04 21:30:15 UTC." in html_of(env.client.get("/system"))


@pytest.mark.parametrize("value", ["", "now", "0", "-1", "99999999999999999999", "4102444800001"])
def test_implausible_browser_time_is_refused(tmp_path: Path, value: str) -> None:
    env = make_logged_in(tmp_path)
    env.post("/system/clock", {"browser_time_ms": value}, token_from="/system")
    assert env.hooks.clock_values == []
    assert "usable time" in html_of(env.client.get("/system"))


def test_clock_hook_failure_is_shown(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.hooks.fail["set_clock"] = HookError("no clock chip")
    env.post("/system/clock", {"browser_time_ms": "1800000000000"}, token_from="/system")
    assert "no clock chip" in html_of(env.client.get("/system"))


def test_export_contains_settings_but_no_passwords(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env)
    response = env.client.get("/system/export")
    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert "attachment" in response.headers["Content-Disposition"]
    text = response.get_data(as_text=True)
    stored = env.settings()
    assert WIFI_PASSWORD not in text
    assert stored.network.ap_password not in text
    assert stored.system.admin_password_hash is not None
    assert stored.system.admin_password_hash not in text
    document = json.loads(text)
    assert document["format"] == "track-id-printer-settings"
    assert document["settings"]["network"]["wifi"][0]["ssid"] == HOME_WIFI


def upload(env: Env, content: bytes, name: str = "settings.json"):  # type: ignore[no-untyped-def]
    token = env.token("/system")
    return env.client.post(
        "/system/import",
        data={"csrf_token": token, "settings_file": (BytesIO(content), name)},
        content_type="multipart/form-data",
    )


def test_export_then_import_restores_settings_and_keeps_passwords(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    add_wifi(env)
    env.post("/behaviour", BEHAVIOUR, token_from="/behaviour")
    exported = env.client.get("/system/export").data
    password_hash = env.settings().system.admin_password_hash
    env.post("/behaviour", {**BEHAVIOUR, "cooldown_s": "99"})
    response = upload(env, exported)
    assert response.status_code == 302
    saved = env.settings()
    assert saved.behaviour.cooldown_s == 20
    assert saved.network.wifi == (WifiNetwork(HOME_WIFI, WIFI_PASSWORD, 50),)
    assert saved.system.admin_password_hash == password_hash
    assert "Settings imported." in html_of(env.client.get("/system"))


def test_import_of_a_new_device_asks_for_wifi_passwords(tmp_path: Path) -> None:
    source = make_logged_in(tmp_path / "source")
    add_wifi(source)
    exported = source.client.get("/system/export").data
    target = make_logged_in(tmp_path / "target")
    assert upload(target, exported).status_code == 302
    assert target.settings().network.wifi == (WifiNetwork(HOME_WIFI, "", 50),)
    assert "must be entered again" in html_of(target.client.get("/system"))


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "Choose a settings file"),
        (b"not json", "not valid JSON"),
        (b'{"format": "something else"}', "not a settings export"),
        (
            json.dumps(
                {
                    "format": "track-id-printer-settings",
                    "schema_version": 1,
                    "settings": {"behaviour": {"cooldown_s": 999}},
                }
            ).encode(),
            "behaviour.cooldown_s",
        ),
    ],
)
def test_invalid_imports_change_nothing(tmp_path: Path, content: bytes, message: str) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    response = upload(env, content)
    assert response.status_code == 422
    html = html_of(response)
    assert "Nothing was imported." in html
    assert message in html
    assert env.settings() == before
    assert "settings_changed" not in env.hooks.calls


def test_import_without_a_file_field_is_refused(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    assert env.post("/system/import", token_from="/system").status_code == 422


def test_oversized_upload_is_refused(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    response = upload(env, b"x" * (MAX_REQUEST_BYTES + 1))
    assert response.status_code == 413
    assert "too large" in html_of(response)
    assert env.settings() == before


def test_restart_calls_the_hook_and_ends_the_session(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.post("/system/restart", token_from="/system")
    assert response.status_code == 200
    assert "device restarts" in html_of(response)
    assert "restart" in env.hooks.calls
    assert env.client.get("/").status_code == 302


def test_restart_failure_is_shown(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.hooks.fail["restart"] = HookError("not allowed")
    env.post("/system/restart", token_from="/system")
    assert "not allowed" in html_of(env.client.get("/system"))


def test_factory_reset_needs_the_typed_confirmation(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    for word in ("", "reset", "yes"):
        form = {"confirm": word, "current_password": PASSWORD}
        response = env.post("/system/factory-reset", form, token_from="/system")
        assert response.status_code == 422
        assert "Type RESET to confirm" in html_of(response)
    assert "factory_reset" not in env.hooks.calls
    assert env.settings().system.admin_password_hash is not None


def test_factory_reset_needs_the_current_password(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    for password in ("", "wrong password"):
        form = {"confirm": "RESET", "current_password": password}
        response = env.post("/system/factory-reset", form, token_from="/system")
        assert response.status_code == 422
        assert "The current password is wrong" in html_of(response)
    assert "factory_reset" not in env.hooks.calls
    assert env.settings().system.admin_password_hash is not None


def test_factory_reset_failures_count_towards_the_lock(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    form = {"confirm": "RESET", "current_password": "wrong password"}
    for _ in range(6):
        response = env.post("/system/factory-reset", form, token_from="/system")
    assert response.status_code == 429
    good = {"confirm": "RESET", "current_password": PASSWORD}
    assert env.post("/system/factory-reset", good, token_from="/system").status_code == 429
    assert "factory_reset" not in env.hooks.calls


def test_factory_reset_calls_the_hook_and_starts_over(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.hooks.on_factory_reset = env.path.unlink  # like the device service
    form = {"confirm": "RESET", "current_password": PASSWORD}
    response = env.post("/system/factory-reset", form, token_from="/system")
    assert response.status_code == 200
    assert "factory_reset" in env.hooks.calls
    assert env.store.load().status is LoadStatus.DEFAULTS_NO_FILE
    assert env.client.get("/").headers["Location"].endswith("/first-run")


def test_settings_that_follow_from_the_invariants_are_not_offered(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    html = "".join(html_of(env.client.get(path)).lower() for path in PAGES)
    for word in ("device number", "player number", "announce", "dhcp", "static address", "nfs"):
        assert word not in html
