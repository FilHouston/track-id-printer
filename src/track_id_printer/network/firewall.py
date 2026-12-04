# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Firewall and sysctl settings that keep Wi-Fi and Ethernet apart.

Invariants 5 and 6 and ADR 0014: nothing is routed or bridged between Wi-Fi and
the DJ network, the web interface is never served on Ethernet, and Ethernet
admits only the traffic the data path needs. This module returns the settings
as data; the image integration (issue #34) installs them.

NetworkManager's ``ipv4.method shared`` switches ``net.ipv4.ip_forward`` on
while an access point is active and adds masquerading rules. The sysctl value
alone is therefore not a guarantee: the nftables ``forward`` chain with policy
``drop`` is. A ``drop`` in any base chain on the forward hook wins, so rules
that NetworkManager adds cannot re-enable forwarding.
"""

from __future__ import annotations

import re
from typing import Final

PRO_DJ_LINK_PORTS: Final = (50000, 50001, 50002)
"""UDP ports of Pro DJ Link (announce, beat, status) the device listens on."""

_INTERFACE_NAME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,14}$")


def forwarding_sysctl() -> dict[str, str]:
    """Return the sysctl settings that disable forwarding."""
    return {
        "net.ipv4.ip_forward": "0",
        "net.ipv6.conf.all.forwarding": "0",
    }


def sysctl_conf() -> str:
    """Return :func:`forwarding_sysctl` as the content of a ``sysctl.d`` file."""
    return "".join(f"{key} = {value}\n" for key, value in forwarding_sysctl().items())


def _check_interface(name: str) -> str:
    if not _INTERFACE_NAME.fullmatch(name):
        raise ValueError(f"invalid interface name: {name!r}")
    return name


def nftables_ruleset(
    *, wifi_interface: str = "wlan0", ethernet_interface: str = "eth0", web_port: int = 80
) -> str:
    """Return an nftables ruleset in ``nft -f`` syntax.

    - ``forward``: policy ``drop``, no exception. Nothing is forwarded.
    - ``input`` on Ethernet: only Pro DJ Link ports, DHCP replies and replies to
      the device's own requests (NFS, portmapper) via connection tracking; the
      web interface port is not open there.
    - ``input`` on Wi-Fi: the web interface, DHCP and DNS for the access point.
    - Output is not restricted.
    """
    wifi = _check_interface(wifi_interface)
    eth = _check_interface(ethernet_interface)
    if wifi == eth:
        raise ValueError("Wi-Fi and Ethernet interface must differ")
    if not 1 <= web_port <= 65535:
        raise ValueError(f"invalid port: {web_port}")
    pdl = ", ".join(str(port) for port in PRO_DJ_LINK_PORTS)
    return f"""\
table inet track_id_printer {{
    chain forward {{
        type filter hook forward priority -10; policy drop;
    }}

    chain input {{
        type filter hook input priority -10; policy drop;
        iifname "lo" accept
        ct state established,related accept
        ct state invalid drop
        meta l4proto {{ icmp, ipv6-icmp }} accept
        iifname "{eth}" udp dport {{ {pdl} }} accept
        iifname "{eth}" udp sport 67 udp dport 68 accept
        iifname "{wifi}" tcp dport {web_port} accept
        iifname "{wifi}" udp dport {{ 53, 67 }} accept
    }}
}}
"""
