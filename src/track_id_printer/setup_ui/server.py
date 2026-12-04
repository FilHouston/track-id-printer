# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Where and how the web interface is served.

The web interface must only be reachable over Wi-Fi, never on the Ethernet
side of the DJ network (architecture invariant 6). The device service passes
the address of the Wi-Fi interface; this module refuses the addresses that
would also cover Ethernet.
"""

from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from flask import Flask

DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8080
WORKER_THREADS: Final = 4
MAX_CONNECTIONS: Final = 20

_LINK_LOCAL: Final = ipaddress.ip_network("169.254.0.0/16")
"""Fallback range of the Ethernet side (the same behaviour as the players)."""


class BindError(ValueError):
    """The address the web interface should listen on is not acceptable."""


def check_bind_host(host: str, *, force: bool = False) -> None:
    """Raise :class:`BindError` unless ``host`` is a single, specific interface address.

    Host names are refused because they may resolve to anything. The wildcard
    addresses and the IPv4 link-local range are refused unless ``force`` is set.
    """
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise BindError(
            f"{host!r} is not an IP address; give the address of the Wi-Fi interface"
        ) from None
    if force:
        return
    if address.is_unspecified:
        raise BindError(
            f"refusing to listen on {host}: that includes Ethernet; "
            "give the address of the Wi-Fi interface"
        )
    if isinstance(address, ipaddress.IPv4Address) and address in _LINK_LOCAL:
        raise BindError(f"refusing to listen on {host}: link-local addresses belong to Ethernet")


def serve(app: Flask, *, port: int = DEFAULT_PORT) -> None:
    """Serve the application with waitress on the host it was created for; blocks."""
    # Imported here so that the other commands do not load the server.
    from waitress import serve as waitress_serve

    host = str(app.config["SETUP_UI_HOST"])
    check_bind_host(host, force=bool(app.config["SETUP_UI_FORCE_BIND"]))
    waitress_serve(
        app,
        host=host,
        port=port,
        threads=WORKER_THREADS,
        connection_limit=MAX_CONNECTIONS,
        max_request_body_size=int(app.config["MAX_CONTENT_LENGTH"]),
        ident="track-id-printer",
    )
