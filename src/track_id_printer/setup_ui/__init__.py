# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Setup web interface.

A small Flask application with server-rendered pages (ADR 0016). It is served
only on the Wi-Fi interface, behind an admin password that is set on first
use (ADR 0014). :func:`create_app` builds the application; the device service
supplies a :class:`SetupHooks` implementation, tests use :class:`FakeHooks`.
"""

from track_id_printer.setup_ui.app import SESSION_TIMEOUT_S, create_app
from track_id_printer.setup_ui.hooks import FakeHooks, HookError, SetupHooks
from track_id_printer.setup_ui.server import BindError, WebServer, check_bind_host, serve
from track_id_printer.setup_ui.web_host import WebHost

__all__ = [
    "SESSION_TIMEOUT_S",
    "BindError",
    "FakeHooks",
    "HookError",
    "SetupHooks",
    "WebHost",
    "WebServer",
    "check_bind_host",
    "create_app",
    "serve",
]
