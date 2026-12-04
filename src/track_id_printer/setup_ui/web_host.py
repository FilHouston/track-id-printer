# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Keeps the web interface on the address of the Wi-Fi interface.

The device service tells :class:`WebHost` where the interface should be
reachable (the client address while connected to a known network, the access
point address while the access point is open, nothing otherwise). A control
thread does the blocking work (stopping a server, creating the app, binding) so
that the service's main loop never waits for it. When the address changes the
old server is stopped first and a new one is started for the new address; if
binding fails (the address is not assigned yet) it is tried again every few
seconds.

Only :func:`~track_id_printer.setup_ui.server.check_bind_host` decides what may
be bound: wildcard and link-local addresses are refused, so the web interface
can never end up on Ethernet (architecture invariant 6).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Final, Protocol

from track_id_printer.setup_ui.server import DEFAULT_PORT, WebServer

if TYPE_CHECKING:
    from flask import Flask

_LOGGER = logging.getLogger(__name__)

RETRY_INTERVAL_S: Final = 2.0
"""Pause before binding is tried again after it failed."""


class Server(Protocol):
    """What :class:`WebHost` needs from a server (:class:`WebServer` or a fake)."""

    @property
    def port(self) -> int:
        """The port in use."""
        ...

    def start(self) -> None:
        """Bind and serve; raise if that is not possible."""
        ...

    def stop(self) -> None:
        """Stop serving and release the port."""
        ...


AppFactory = Callable[[str], "Flask"]
"""Creates the application for the address it will be served on."""

ServerFactory = Callable[["Flask", int], Server]


def _web_server(app: Flask, port: int) -> Server:
    return WebServer(app, port=port)


class WebHost:
    """Starts, stops and rebinds the web server as the wanted address changes."""

    def __init__(
        self,
        app_factory: AppFactory,
        *,
        port: int = DEFAULT_PORT,
        server_factory: ServerFactory = _web_server,
        retry_interval_s: float = RETRY_INTERVAL_S,
    ) -> None:
        """Create the host and its control thread; nothing is served until an address is set."""
        self._app_factory = app_factory
        self._port = port
        self._server_factory = server_factory
        self._retry_s = retry_interval_s
        self._condition = threading.Condition()
        self._wanted: str | None = None
        self._closed = False
        self._bound: str | None = None
        self._bound_port = 0
        self._last_problem = ""
        self._thread = threading.Thread(target=self._control, name="web-control", daemon=True)
        self._thread.start()

    @property
    def url(self) -> str | None:
        """The address the interface is served on right now, or ``None``."""
        with self._condition:
            if self._bound is None:
                return None
            suffix = "" if self._bound_port == 80 else f":{self._bound_port}"
            return f"http://{self._bound}{suffix}/"

    @property
    def bound(self) -> str | None:
        """The host the server is bound to, or ``None`` if none runs."""
        with self._condition:
            return self._bound

    def set_address(self, host: str | None) -> None:
        """Serve on ``host`` (an IP address), or stop for ``None``; returns at once."""
        with self._condition:
            if host != self._wanted:
                self._wanted = host
                self._condition.notify_all()

    def close(self) -> None:
        """Stop serving and end the control thread."""
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        self._thread.join(timeout=2 * WebServer.STOP_TIMEOUT_S)

    def _control(self) -> None:
        server: Server | None = None
        while True:
            with self._condition:
                while not self._closed and self._wanted == self._bound:
                    self._condition.wait()
                if self._closed:
                    break
                wanted = self._wanted
            if server is not None:
                self._stop(server)
                server = None
            if wanted is None:
                continue
            server = self._start(wanted)
            if server is None:
                with self._condition:
                    # A changed address ends the wait early.
                    if not self._closed and self._wanted == wanted:
                        self._condition.wait(self._retry_s)
        if server is not None:
            self._stop(server)

    def _stop(self, server: Server) -> None:
        try:
            server.stop()
        except Exception:
            _LOGGER.exception("stopping the web interface failed")
        with self._condition:
            self._bound = None
        _LOGGER.info("web interface stopped")

    def _start(self, host: str) -> Server | None:
        server: Server | None = None
        try:
            server = self._server_factory(self._app_factory(host), self._port)
            server.start()
            port = server.port
        except Exception as error:
            if server is not None:
                self._stop(server)
            problem = f"{host}: {error}"
            if problem != self._last_problem:  # a retry every few seconds must not flood the log
                self._last_problem = problem
                _LOGGER.warning("cannot serve the web interface on %s", problem)
            return None
        self._last_problem = ""
        with self._condition:
            self._bound = host
            self._bound_port = port
        _LOGGER.info("web interface served on %s port %d", host, port)
        return server
