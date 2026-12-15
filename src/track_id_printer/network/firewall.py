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

Defence in depth for the invariants: the ``output`` chain drops what must never
leave the Ethernet interface, whatever a bug or a misconfigured service tries
(see :func:`nftables_ruleset`). Its only exception is what the announcer sends
(``prodj/announcer.py``): broadcasts to UDP port 50000 with exactly the lengths
of the join sequence and the keep-alive.
"""

from __future__ import annotations

import re
from typing import Final

PRO_DJ_LINK_PORTS: Final = (50000, 50001, 50002)
"""UDP ports of Pro DJ Link (announce, beat, status) the device listens on."""

NTP_PORT: Final = 123
MDNS_PORT: Final = 5353
DHCP_SERVER_PORT: Final = 67

ETHERNET_BLOCKED_UDP_DESTINATIONS: Final = (*PRO_DJ_LINK_PORTS, NTP_PORT, MDNS_PORT)
"""UDP destination ports nothing may send to on Ethernet: Pro DJ Link (invariants 2 and 3),
NTP (time comes from the RTC or a known Wi-Fi network) and mDNS (announced on Wi-Fi only).
The announcer's broadcasts to port 50000 are the one exception (see below)."""

ANNOUNCE_PORT: Final = 50000
LIMITED_BROADCAST: Final = "255.255.255.255"
ANNOUNCE_UDP_LENGTHS: Final = (46, 52, 58, 62)
"""UDP lengths (8-byte header included) of the hello, claim and keep-alive packets.

Kept as literals so that a change to ``prodj/packets.py`` that alters them fails
a test (``tests/test_firewall_output.py``) instead of silently changing the
firewall.
"""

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
    - ``input`` on Wi-Fi: the web interface, DHCP and DNS (UDP and TCP) for the access point, and
      mDNS (UDP 5353) so that the ``.local`` name works. Never on Ethernet.
    - ``output`` on Ethernet: a broadcast to 255.255.255.255, UDP port 50000,
      with the length of one of the announcer's packets is accepted. Then every
      packet to UDP destination ports 50000-50002 (Pro DJ Link), 123 (NTP) or
      5353 (mDNS) and every packet from UDP source port 67 (a DHCP server) is
      dropped, so that even a bug cannot send beats, status or anything
      unicast on the DJ network, serve addresses there (invariant 6) or ask a
      time server. The DHCP client (68 to 67), NFS and the portmapper stay
      allowed, and so does the DHCP server of the access point, which sits on
      Wi-Fi.
    - Output on Wi-Fi is not restricted.
    """
    wifi = _check_interface(wifi_interface)
    eth = _check_interface(ethernet_interface)
    if wifi == eth:
        raise ValueError("Wi-Fi and Ethernet interface must differ")
    if not 1 <= web_port <= 65535:
        raise ValueError(f"invalid port: {web_port}")
    pdl = ", ".join(str(port) for port in PRO_DJ_LINK_PORTS)
    blocked = ", ".join(str(port) for port in ETHERNET_BLOCKED_UDP_DESTINATIONS)
    announce_lengths = ", ".join(str(length) for length in ANNOUNCE_UDP_LENGTHS)
    announce = (
        f'oifname "{eth}" ip daddr {LIMITED_BROADCAST} udp dport {ANNOUNCE_PORT} '
        f"udp length {{ {announce_lengths} }} accept"
    )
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
        iifname "{wifi}" tcp dport 53 accept
        iifname "{wifi}" udp dport {{ 53, 67 }} accept
        iifname "{wifi}" udp dport {MDNS_PORT} accept
    }}

    chain output {{
        type filter hook output priority -10; policy accept;
        {announce}
        oifname "{eth}" udp dport {{ {blocked} }} drop
        oifname "{eth}" udp sport {DHCP_SERVER_PORT} drop
    }}
}}
"""
