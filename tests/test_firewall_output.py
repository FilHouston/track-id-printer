# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The output chain: what may never leave the Ethernet interface (defence in depth)."""

from __future__ import annotations

import re

import pytest

from track_id_printer.network.firewall import (
    ETHERNET_BLOCKED_UDP_DESTINATIONS,
    nftables_ruleset,
)


def output_chain(rules: str) -> list[str]:
    """The rule lines of the ``output`` chain."""
    body = rules.split("chain output {")[1].split("\n    }")[0]
    return [line.strip() for line in body.splitlines() if line.strip()]


def test_output_chain_has_exactly_the_two_drop_rules() -> None:
    assert output_chain(nftables_ruleset()) == [
        "type filter hook output priority -10; policy accept;",
        'oifname "eth0" udp dport { 50000, 50001, 50002, 123, 5353 } drop',
        'oifname "eth0" udp sport 67 drop',
    ]


def test_blocked_destinations_are_the_dj_link_ports_ntp_and_mdns() -> None:
    assert ETHERNET_BLOCKED_UDP_DESTINATIONS == (50000, 50001, 50002, 123, 5353)


def test_output_rules_only_ever_drop_and_only_on_ethernet() -> None:
    rules = output_chain(nftables_ruleset())[1:]
    assert all(rule.startswith('oifname "eth0" ') and rule.endswith(" drop") for rule in rules)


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
    assert "wlan1" not in " ".join(output_chain(rules))


def test_output_chain_rejects_unsafe_interface_names() -> None:
    with pytest.raises(ValueError, match="interface"):
        nftables_ruleset(ethernet_interface='eth0" accept #')
