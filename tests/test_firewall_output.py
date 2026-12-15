# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The output chain: what may never leave the Ethernet interface (defence in depth)."""

from __future__ import annotations

import re

import pytest

from track_id_printer.network.firewall import (
    ANNOUNCE_UDP_LENGTHS,
    ETHERNET_BLOCKED_UDP_DESTINATIONS,
    nftables_ruleset,
)
from track_id_printer.prodj.packets import ANNOUNCE_PACKET_LENGTHS, KEEP_ALIVE_PORT

ANNOUNCE_RULE = (
    'oifname "eth0" ip daddr 255.255.255.255 udp dport 50000 udp length { 46, 52, 58, 62 } accept'
)


def output_chain(rules: str) -> list[str]:
    """The rule lines of the ``output`` chain."""
    body = rules.split("chain output {")[1].split("\n    }")[0]
    return [line.strip() for line in body.splitlines() if line.strip()]


def test_output_chain_has_the_announce_exception_and_the_two_drop_rules() -> None:
    assert output_chain(nftables_ruleset()) == [
        "type filter hook output priority -10; policy accept;",
        ANNOUNCE_RULE,
        'oifname "eth0" udp dport { 50000, 50001, 50002, 123, 5353 } drop',
        'oifname "eth0" udp sport 67 drop',
    ]


def test_the_only_accept_is_the_announce_broadcast_before_the_drops() -> None:
    rules = output_chain(nftables_ruleset())[1:]
    accepts = [rule for rule in rules if rule.endswith(" accept")]
    assert accepts == [ANNOUNCE_RULE]
    # First match wins: the exception must come before the drop of port 50000.
    assert rules.index(ANNOUNCE_RULE) == 0


def test_the_exception_admits_only_broadcasts_to_port_50000_of_the_announce_lengths() -> None:
    assert KEEP_ALIVE_PORT == 50000
    assert "50001" not in ANNOUNCE_RULE and "50002" not in ANNOUNCE_RULE
    assert "ip daddr 255.255.255.255" in ANNOUNCE_RULE
    # The UDP length includes the 8-byte header.
    assert sorted(length + 8 for length in ANNOUNCE_PACKET_LENGTHS) == list(ANNOUNCE_UDP_LENGTHS)


def test_blocked_destinations_are_the_dj_link_ports_ntp_and_mdns() -> None:
    assert ETHERNET_BLOCKED_UDP_DESTINATIONS == (50000, 50001, 50002, 123, 5353)


def test_output_rules_only_apply_to_ethernet() -> None:
    rules = output_chain(nftables_ruleset())[1:]
    assert all(rule.startswith('oifname "eth0" ') for rule in rules)
    assert all(rule.endswith((" drop", " accept")) for rule in rules)


def test_dhcp_client_nfs_and_portmapper_are_not_blocked() -> None:
    text = " ".join(output_chain(nftables_ruleset())[1:])
    ports = {int(number) for number in re.findall(r"\b\d+\b", text)}
    # DHCP client (68 to 67), portmapper and NFS go out; nothing mentions them.
    assert not ports & {68, 111, 2049}
    assert "udp dport 67" not in text
    # Only the source port 67 (a DHCP server) is dropped, and only on Ethernet, so the
    # DHCP server of the access point on Wi-Fi keeps working.
    assert "wlan0" not in text


def test_output_chain_follows_the_interface_names() -> None:
    rules = nftables_ruleset(wifi_interface="wlan1", ethernet_interface="enx1")
    assert 'oifname "enx1" udp sport 67 drop' in output_chain(rules)
    assert ANNOUNCE_RULE.replace('"eth0"', '"enx1"') in output_chain(rules)
    assert "wlan1" not in " ".join(output_chain(rules))


def test_output_chain_rejects_unsafe_interface_names() -> None:
    with pytest.raises(ValueError, match="interface"):
        nftables_ruleset(ethernet_interface='eth0" accept #')


def input_chain(rules: str) -> list[str]:
    """Return the rules of the ``input`` chain."""
    body = rules.split("chain input {", 1)[1].split("\n    }", 1)[0]
    return [line.strip() for line in body.splitlines() if line.strip()]


def test_mdns_is_admitted_in_on_wifi_only() -> None:
    rules = input_chain(nftables_ruleset())
    assert 'iifname "wlan0" udp dport 5353 accept' in rules
    mdns = [rule for rule in rules if "5353" in rule]
    assert all(rule.startswith('iifname "wlan0" ') for rule in mdns)
    assert not any('"eth0"' in rule and "5353" in rule for rule in rules)


def test_mdns_input_rule_follows_the_wifi_interface_name() -> None:
    rules = input_chain(nftables_ruleset(wifi_interface="wlan1"))
    assert 'iifname "wlan1" udp dport 5353 accept' in rules
