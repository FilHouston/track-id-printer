# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the nmcli adapter, the credentials text and the firewall data."""

from __future__ import annotations

import re
from collections.abc import Sequence

import pytest

from track_id_printer.network.credentials import (
    ACCESS_POINT_ADDRESS,
    MIN_PASSWORD_LENGTH,
    credentials_receipt_lines,
    default_access_point_ssid,
    generate_access_point_password,
)
from track_id_printer.network.firewall import (
    forwarding_sysctl,
    nftables_ruleset,
    sysctl_conf,
)
from track_id_printer.network.manager import (
    ACCESS_POINT_PROFILE,
    CommandResult,
    FakeWifiManager,
    NmcliWifiManager,
    parse_scan_output,
)
from track_id_printer.network.wifi import (
    AccessPointFailed,
    ClientConnected,
    ClientConnectFailed,
    ConnectClient,
    LedBlink,
    PrintCredentials,
    ScanFinished,
    StartAccessPoint,
    StartScan,
    StopWifi,
)


class Recorder:
    """Command runner that records calls and answers from a script."""

    def __init__(self, fail: tuple[str, ...] = (), stdout: str = "") -> None:
        self.calls: list[list[str]] = []
        self._fail = fail
        self._stdout = stdout

    def __call__(self, args: Sequence[str]) -> CommandResult:
        self.calls.append(list(args))
        failed = any(marker in args for marker in self._fail)
        return CommandResult(1 if failed else 0, self._stdout)


def manager(recorder: Recorder) -> NmcliWifiManager:
    return NmcliWifiManager(interface="wlan0", country="DE", runner=recorder)


def test_scan_command_and_parsing() -> None:
    recorder = Recorder(stdout="home\nGuest\\:Net\n\nhome\n")
    assert manager(recorder).scan() == ("home", "Guest:Net")
    assert recorder.calls == [
        ["iw", "reg", "set", "DE"],
        ["nmcli", "radio", "wifi", "on"],
        [
            "nmcli", "-t", "-f", "SSID", "device", "wifi", "list",
            "ifname", "wlan0", "--rescan", "yes",
        ],
    ]  # fmt: skip


def test_scan_failure_yields_no_networks() -> None:
    assert manager(Recorder(fail=("list",))).scan() == ()
    assert manager(Recorder(fail=("radio",))).scan() == ()


def test_parse_scan_output_unescapes() -> None:
    assert parse_scan_output("a\\\\b\n") == ("a\\b",)
    assert parse_scan_output("") == ()


def test_connect_uses_saved_profile_on_wifi_interface() -> None:
    recorder = Recorder()
    assert manager(recorder).connect_client("Home Net; rm -rf /")
    assert recorder.calls[-1] == [
        "nmcli", "--wait", "30", "connection", "up",
        "id", "Home Net; rm -rf /", "ifname", "wlan0",
    ]  # fmt: skip


def test_connect_failure_is_reported() -> None:
    assert not manager(Recorder(fail=("connection",))).connect_client("home")


def test_access_point_command_sequence() -> None:
    recorder = Recorder()
    assert manager(recorder).start_access_point("ap-net", "secret-pass-123", 6)
    assert recorder.calls == [
        ["iw", "reg", "set", "DE"],
        ["nmcli", "radio", "wifi", "on"],
        ["nmcli", "connection", "delete", "id", ACCESS_POINT_PROFILE],
        [
            "nmcli", "connection", "add",
            "type", "wifi",
            "ifname", "wlan0",
            "con-name", ACCESS_POINT_PROFILE,
            "ssid", "ap-net",
            "connection.autoconnect", "no",
            "802-11-wireless.mode", "ap",
            "802-11-wireless.band", "bg",
            "802-11-wireless.channel", "6",
            "wifi-sec.key-mgmt", "wpa-psk",
            "wifi-sec.proto", "rsn",
            "wifi-sec.pairwise", "ccmp",
            "wifi-sec.group", "ccmp",
            "wifi-sec.psk", "secret-pass-123",
            "ipv4.method", "shared",
            "ipv4.addresses", "10.42.0.1/24",
            "ipv6.method", "disabled",
        ],
        [
            "nmcli", "--wait", "30", "connection", "up",
            "id", ACCESS_POINT_PROFILE, "ifname", "wlan0",
        ],
    ]  # fmt: skip


def test_access_point_uses_5ghz_band_for_high_channels() -> None:
    command = manager(Recorder()).add_access_point_command("ap", "secret-pass-123", 36)
    assert command[command.index("802-11-wireless.band") + 1] == "a"


def test_access_point_failure_is_reported() -> None:
    assert not manager(Recorder(fail=("add",))).start_access_point("ap", "secret-pass-123", 6)
    assert not manager(Recorder(fail=("up",))).start_access_point("ap", "secret-pass-123", 6)


def test_access_point_rejects_invalid_credentials() -> None:
    m = manager(Recorder())
    with pytest.raises(ValueError, match="passphrase"):
        m.add_access_point_command("ap", "short", 6)
    with pytest.raises(ValueError, match="SSID"):
        m.add_access_point_command("", "secret-pass-123", 6)
    with pytest.raises(ValueError, match="SSID"):
        m.add_access_point_command("x" * 33, "secret-pass-123", 6)
    with pytest.raises(ValueError, match="channel"):
        m.add_access_point_command("ap", "secret-pass-123", 0)


def test_shared_is_only_used_on_the_wifi_interface() -> None:
    command = manager(Recorder()).add_access_point_command("ap", "secret-pass-123", 6)
    assert command.count("ipv4.method") == 1
    assert command[command.index("ifname") + 1] == "wlan0"


def test_stop_switches_radio_off() -> None:
    recorder = Recorder()
    manager(recorder).stop_wifi()
    assert recorder.calls == [["nmcli", "radio", "wifi", "off"]]


def test_link_state() -> None:
    assert manager(Recorder(stdout="100 (connected)\n")).link_is_up()
    assert not manager(Recorder(stdout="30 (disconnected)\n")).link_is_up()
    assert not manager(Recorder(stdout="100 (connected)", fail=("show",))).link_is_up()


def test_ethernet_is_never_touched() -> None:
    recorder = Recorder()
    m = manager(recorder)
    m.scan()
    m.connect_client("home")
    m.start_access_point("ap", "secret-pass-123", 6)
    m.stop_wifi()
    m.link_is_up()
    for call in recorder.calls:
        assert not any(re.fullmatch(r"(eth|en[ospx]?)\d\w*", arg) for arg in call), call
        assert not any("ethernet" in arg for arg in call), call
        # Connection commands always name the Wi-Fi interface or a profile of ours.
        if call[:2] == ["nmcli", "connection"] or "up" in call:
            if "ifname" in call:
                assert call[call.index("ifname") + 1] == "wlan0"
            else:
                assert call[call.index("id") + 1] == ACCESS_POINT_PROFILE


@pytest.mark.parametrize("name", ["eth0", "end0", "enp1s0", "lo", "wlan0; reboot", ""])
def test_non_wifi_interface_is_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="Wi-Fi interface"):
        NmcliWifiManager(interface=name, country="DE", runner=Recorder())


@pytest.mark.parametrize("country", ["de", "DEU", "", "D1"])
def test_invalid_country_is_rejected(country: str) -> None:
    with pytest.raises(ValueError, match="country"):
        NmcliWifiManager(country=country, runner=Recorder())


def test_execute_maps_actions_to_events() -> None:
    fake = FakeWifiManager(visible_ssids=("home",), connectable={"home"})
    assert fake.execute(StartScan()) == (ScanFinished(("home",)),)
    assert fake.execute(ConnectClient("home")) == (ClientConnected(),)
    assert fake.link_is_up()
    assert fake.execute(ConnectClient("other")) == (ClientConnectFailed(),)
    assert fake.execute(StartAccessPoint("ap", "pw", 6)) == ()
    assert fake.access_point == StartAccessPoint("ap", "pw", 6)
    assert fake.execute(StopWifi()) == ()
    assert not fake.radio_on
    # Actions that are not Wi-Fi effects are recorded but do nothing.
    assert fake.execute(LedBlink(on=True)) == ()
    assert fake.execute(PrintCredentials("ap", "pw", ACCESS_POINT_ADDRESS)) == ()
    assert len(fake.executed) == 7


def test_fake_access_point_failure() -> None:
    fake = FakeWifiManager(access_point_works=False)
    assert fake.execute(StartAccessPoint("ap", "pw", 6)) == (AccessPointFailed(),)
    assert fake.access_point is None


def test_credentials_receipt_lines() -> None:
    lines = credentials_receipt_lines("track-id-printer-AB12", "h7kq-m2xe-9vtp-c4wd")
    assert lines == (
        "Setup access",
        "",
        "Network",
        "track-id-printer-AB12",
        "",
        "Password",
        "h7kq-m2xe-9vtp-c4wd",
        "",
        "Address",
        "http://10.42.0.1",
    )


def test_generated_password() -> None:
    passwords = {generate_access_point_password() for _ in range(50)}
    assert len(passwords) == 50
    for password in passwords:
        assert len(password) >= MIN_PASSWORD_LENGTH
        assert re.fullmatch(r"[a-z2-9]{4}(-[a-z2-9]{4}){3}", password)
        assert not set(password) & set("01ilo")


def test_default_access_point_ssid() -> None:
    assert default_access_point_ssid("0123abcd") == "track-id-printer-ABCD"


def test_forwarding_is_disabled_in_sysctl() -> None:
    assert forwarding_sysctl()["net.ipv4.ip_forward"] == "0"
    assert forwarding_sysctl()["net.ipv6.conf.all.forwarding"] == "0"
    assert sysctl_conf() == ("net.ipv4.ip_forward = 0\nnet.ipv6.conf.all.forwarding = 0\n")


def test_nftables_drops_forwarding_and_hides_web_interface_on_ethernet() -> None:
    rules = nftables_ruleset()
    assert "hook forward priority -10; policy drop;" in rules
    assert "hook input priority -10; policy drop;" in rules
    forward = rules.split("chain forward")[1].split("chain input")[0]
    assert "accept" not in forward
    assert 'iifname "wlan0" tcp dport 80 accept' in rules
    ethernet_rules = [line for line in rules.splitlines() if 'iifname "eth0"' in line]
    assert ethernet_rules
    assert not any("tcp" in line for line in ethernet_rules)
    assert any("50000, 50001, 50002" in line for line in ethernet_rules)


def test_nftables_validates_input() -> None:
    with pytest.raises(ValueError, match="interface"):
        nftables_ruleset(wifi_interface='wlan0" accept #')
    with pytest.raises(ValueError, match="differ"):
        nftables_ruleset(wifi_interface="wlan0", ethernet_interface="wlan0")
    with pytest.raises(ValueError, match="port"):
        nftables_ruleset(web_port=0)


def test_world_regulatory_domain_is_accepted() -> None:
    world = NmcliWifiManager(country="00", runner=Recorder())
    assert world.country_command() == ["iw", "reg", "set", "00"]
