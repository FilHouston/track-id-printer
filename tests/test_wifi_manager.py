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
    wifi_qr_payload,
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
    KnownNetwork,
    NmcliWifiManager,
    parse_client_address,
    parse_profile_names,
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

    def __init__(
        self,
        fail: tuple[str, ...] = (),
        stdout: str = "",
        answers: dict[str, str] | None = None,
    ) -> None:
        self.calls: list[list[str]] = []
        self._fail = fail
        self._stdout = stdout
        self._answers = answers or {}
        """Output per sub-command word, for example ``{"show": "..."}``."""

    def __call__(self, args: Sequence[str]) -> CommandResult:
        self.calls.append(list(args))
        failed = any(marker in args for marker in self._fail)
        stdout = next((out for word, out in self._answers.items() if word in args), self._stdout)
        return CommandResult(1 if failed else 0, stdout)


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
        "id", "tip-wifi-Home Net; rm -rf /", "ifname", "wlan0",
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


# --- Profiles of known networks ----------------------------------------------------------------

LIST = ["nmcli", "-t", "-f", "NAME", "connection", "show"]


def add_psk(ssid: str, password: str) -> list[str]:
    return [
        "nmcli", "connection", "add", "type", "wifi", "ifname", "wlan0",
        "con-name", f"tip-wifi-{ssid}", "ssid", ssid,
        "connection.autoconnect", "no",
        "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password,
        "ipv4.method", "auto", "ipv6.method", "disabled",
    ]  # fmt: skip


def test_add_profile_command_for_wpa_and_open_networks() -> None:
    nm = manager(Recorder())
    assert nm.add_profile_command(KnownNetwork("home", "secret-pass")) == add_psk(
        "home", "secret-pass"
    )
    assert nm.add_profile_command(KnownNetwork("cafe")) == [
        "nmcli", "connection", "add", "type", "wifi", "ifname", "wlan0",
        "con-name", "tip-wifi-cafe", "ssid", "cafe",
        "connection.autoconnect", "no",
        "ipv4.method", "auto", "ipv6.method", "disabled",
    ]  # fmt: skip


@pytest.mark.parametrize(
    "network", [KnownNetwork(""), KnownNetwork("x" * 33), KnownNetwork("a", "short")]
)
def test_add_profile_refuses_invalid_networks(network: KnownNetwork) -> None:
    with pytest.raises(ValueError, match="must be"):
        manager(Recorder()).add_profile_command(network)


def test_sync_creates_missing_profiles_and_deletes_stale_ones() -> None:
    recorder = Recorder(
        stdout="tip-ethernet\ntrack-id-printer-ap\ntip-wifi-old\nWired connection 1\n"
    )
    manager(recorder).sync_known_networks(
        [KnownNetwork("home", "secret-pass"), KnownNetwork("cafe")]
    )
    assert recorder.calls[0] == LIST
    assert recorder.calls[1:] == [
        ["nmcli", "connection", "delete", "id", "tip-wifi-old"],
        add_psk("home", "secret-pass"),
        manager(recorder).add_profile_command(KnownNetwork("cafe")),
    ]


def test_sync_never_touches_other_profiles() -> None:
    recorder = Recorder(stdout="tip-ethernet\ntrack-id-printer-ap\nHome\ntip-wifix\n")
    manager(recorder).sync_known_networks([])
    assert recorder.calls == [LIST]


def test_sync_recreates_a_profile_it_knows_nothing_about() -> None:
    recorder = Recorder(stdout="tip-wifi-home\n")
    manager(recorder).sync_known_networks([KnownNetwork("home", "secret-pass")])
    assert recorder.calls[1:] == [
        ["nmcli", "connection", "delete", "id", "tip-wifi-home"],
        add_psk("home", "secret-pass"),
    ]


def test_sync_leaves_unchanged_profiles_alone_and_updates_changed_ones() -> None:
    recorder = Recorder()
    nm = manager(recorder)
    nm.sync_known_networks([KnownNetwork("home", "secret-pass")])
    assert recorder.calls[1:] == [add_psk("home", "secret-pass")]

    recorder.calls.clear()
    recorder._stdout = "tip-wifi-home\n"
    nm.sync_known_networks([KnownNetwork("home", "secret-pass")])
    assert recorder.calls == [LIST]

    recorder.calls.clear()
    nm.sync_known_networks([KnownNetwork("home", "other-secret")])
    assert recorder.calls[1:] == [
        ["nmcli", "connection", "delete", "id", "tip-wifi-home"],
        add_psk("home", "other-secret"),
    ]


def test_sync_survives_failing_commands() -> None:
    recorder = Recorder(fail=("add",), stdout="tip-wifi-old\n")
    nm = manager(recorder)
    nm.sync_known_networks([KnownNetwork("home", "secret-pass")])
    assert len(recorder.calls) == 3  # list, delete, add (failed)
    # The failed profile is tried again on the next sync.
    nm.sync_known_networks([KnownNetwork("home", "secret-pass")])
    assert recorder.calls[-1] == add_psk("home", "secret-pass")


def test_sync_gives_up_when_listing_fails() -> None:
    recorder = Recorder(fail=("show",))
    manager(recorder).sync_known_networks([KnownNetwork("home", "secret-pass")])
    assert recorder.calls == [LIST]


def test_profile_names_are_unescaped() -> None:
    assert parse_profile_names("tip-wifi-a\\:b\n\nplain\n") == ("tip-wifi-a:b", "plain")


def test_delete_command_refuses_foreign_profiles() -> None:
    nm = manager(Recorder())
    for name in ("tip-ethernet", ACCESS_POINT_PROFILE, "Wired connection 1", ""):
        with pytest.raises(ValueError, match="not a profile of this device"):
            nm.delete_profile_command(name)


def test_client_address_command_and_parsing() -> None:
    recorder = Recorder(stdout="172.16.5.20/24\n")
    assert manager(recorder).client_address() == "172.16.5.20"
    assert recorder.calls == [["nmcli", "-g", "IP4.ADDRESS", "device", "show", "wlan0"]]
    assert parse_client_address("172.16.5.20/24 | 10.0.0.3/8") == "172.16.5.20"
    assert parse_client_address("") is None
    assert parse_client_address("fe80::1/64") is None
    assert parse_client_address("999.1.1.1/24") is None
    assert manager(Recorder(fail=("show",))).client_address() is None


def test_set_country_changes_the_regulatory_domain_command() -> None:
    nm = manager(Recorder())
    nm.set_country("FR")
    assert nm.country_command() == ["iw", "reg", "set", "FR"]
    with pytest.raises(ValueError, match="country"):
        nm.set_country("fr")


def test_fake_manager_reports_addresses_and_syncs() -> None:
    fake = FakeWifiManager(connectable={"home"})
    assert fake.client_address() is None
    fake.connect_client("home")
    assert fake.client_address() == "127.0.0.1"
    fake.sync_known_networks([KnownNetwork("home", "secret-pass")])
    assert fake.known_networks == (KnownNetwork("home", "secret-pass"),)
    assert fake.access_point_address() == "127.0.0.1"
    assert manager(Recorder()).access_point_address() == ACCESS_POINT_ADDRESS


def test_wifi_qr_payload_joins_a_wpa_network() -> None:
    assert (
        wifi_qr_payload("track-id-printer-AB12", "h7kq-m2xe-9vtp-c4wd")
        == "WIFI:T:WPA;S:track-id-printer-AB12;P:h7kq-m2xe-9vtp-c4wd;;"
    )


def test_wifi_qr_payload_escapes_special_characters() -> None:
    assert wifi_qr_payload('a;b,c:d"e\\f', "p;w") == 'WIFI:T:WPA;S:a\\;b\\,c\\:d\\"e\\\\f;P:p\\;w;;'
