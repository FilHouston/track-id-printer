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
import logging
import threading
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from flask import Flask

_LOGGER = logging.getLogger(__name__)

DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8080
WORKER_THREADS: Final = 4
MAX_CONNECTIONS: Final = 6
"""Open connections at the same time. Waitress buffers a whole request body before the
application sees it, so every connection may hold one upload (up to the update size)
in the RAM-backed ``/tmp`` before any login check; a low limit bounds that."""
CHANNEL_TIMEOUT_S: Final = 30
"""Seconds an idle connection is kept (waitress default 120)."""
LISTEN_BACKLOG: Final = 32
MAX_HEADER_BYTES: Final = 16 * 1024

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


def _waitress_options(app: Flask) -> dict[str, Any]:
    """Return the waitress settings shared by :func:`serve` and :class:`WebServer`."""
    return {
        "threads": WORKER_THREADS,
        "connection_limit": MAX_CONNECTIONS,
        "channel_timeout": CHANNEL_TIMEOUT_S,
        "backlog": LISTEN_BACKLOG,
        "max_request_header_size": MAX_HEADER_BYTES,
        # Waitress has one body limit for all routes (no per-route limit), so it must
        # fit the update bundle; the application lowers it for every other route.
        "max_request_body_size": int(app.config["MAX_CONTENT_LENGTH"]),
        "ident": "track-id-printer",
    }


def serve(app: Flask, *, port: int = DEFAULT_PORT) -> None:
    """Serve the application with waitress on the host it was created for; blocks."""
    # Imported here so that the other commands do not load the server.
    from waitress import serve as waitress_serve

    host = str(app.config["SETUP_UI_HOST"])
    check_bind_host(host, force=bool(app.config["SETUP_UI_FORCE_BIND"]))
    waitress_serve(app, host=host, port=port, **_waitress_options(app))


class WebServer:
    """The application served by waitress on its own thread, with a way to stop it.

    The device service starts and stops one of these as the Wi-Fi state
    changes. Binding happens in :meth:`start` on the calling thread, so a
    missing address is an :class:`OSError` there and not a dead thread later.
    """

    STOP_TIMEOUT_S: Final = 5.0

    def __init__(self, app: Flask, *, port: int = DEFAULT_PORT) -> None:
        """Prepare to serve ``app`` on the host it was created for and ``port``."""
        self._app = app
        self._port = port
        self._server: Any = None
        self._thread: threading.Thread | None = None
        self._stopping = False

    @property
    def host(self) -> str:
        """The address the application was created for."""
        return str(self._app.config["SETUP_UI_HOST"])

    @property
    def port(self) -> int:
        """The port in use (the real one if ``0`` was asked for); needs :meth:`start`."""
        if self._server is None:
            raise RuntimeError("the web server is not started")
        return int(self._server.effective_port)

    def start(self) -> None:
        """Bind and serve on a thread; raises :class:`BindError` or :class:`OSError`."""
        from waitress import create_server

        if self._server is not None:
            raise RuntimeError("the web server is already started")
        check_bind_host(self.host, force=bool(self._app.config["SETUP_UI_FORCE_BIND"]))
        self._server = create_server(
            self._app, host=self.host, port=self._port, **_waitress_options(self._app)
        )
        self._thread = threading.Thread(target=self._run, name="web", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self._server.run()
        except Exception:
            # Closing the socket under a running loop can raise; only a surprise is news.
            if not self._stopping:
                _LOGGER.exception("the web server stopped unexpectedly")

    def stop(self) -> None:
        """Stop serving, release the port and wait for the thread; safe to call twice."""
        server, thread = self._server, self._thread
        if server is None:
            return
        self._stopping = True
        try:
            server.close()
            server.task_dispatcher.shutdown(timeout=self.STOP_TIMEOUT_S)
        except Exception:
            _LOGGER.exception("stopping the web server failed")
        if thread is not None:
            # The listening socket is only really closed when the loop has left select().
            thread.join(timeout=self.STOP_TIMEOUT_S)
        self._server = self._thread = None
