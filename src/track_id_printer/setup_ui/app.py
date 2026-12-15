# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Application factory: session, CSRF protection, access control and security headers."""

from __future__ import annotations

import secrets
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Final

from flask import (
    Flask,
    Request,
    Response,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask.typing import ResponseReturnValue
from werkzeug.exceptions import HTTPException

from track_id_printer.settings import (
    LoadStatus,
    Settings,
    SettingsStore,
)
from track_id_printer.settings.transfer import MAX_IMPORT_BYTES
from track_id_printer.setup_ui.hooks import SetupHooks
from track_id_printer.setup_ui.security import (
    LoginThrottle,
    SessionRegistry,
    new_token,
    password_fingerprint,
    tokens_match,
)
from track_id_printer.setup_ui.server import DEFAULT_HOST, check_bind_host
from track_id_printer.setup_ui.updates import UpdateSupport
from track_id_printer.update.commands import CommandRunner, run_command

_SPOOL_BYTES: Final = 500 * 1024
"""Uploads up to this size stay in memory while the form is parsed (the werkzeug default)."""
SESSION_TIMEOUT_S: Final = 30 * 60.0
"""A session ends after this many seconds without a request."""
MAX_REQUEST_BYTES: Final = MAX_IMPORT_BYTES + 64 * 1024
"""The largest upload is a settings export with embedded assets; plus form overhead."""

CONTENT_SECURITY_POLICY: Final = (
    "default-src 'self'; img-src 'self' data:; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS: Final = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
}
CSRF_FIELD: Final = "csrf_token"
UPDATE_ENDPOINT: Final = "pages.system_update"
"""The only endpoint that may receive a body as large as an update bundle."""
UPLOAD_OVERHEAD_BYTES: Final = 64 * 1024

PORTAL_PROBE_PATHS: Final = frozenset(
    {
        "/generate_204",  # Android, Chrome OS
        "/gen_204",
        "/hotspot-detect.html",  # iOS, macOS
        "/library/test/success.html",
        "/ncsi.txt",  # Windows
        "/connecttest.txt",
        "/canonical.html",  # Firefox
        "/success.txt",
    }
)
"""Paths that phones and laptops request to find out whether a captive portal blocks them."""
_SUCCESS_PAGE: Final = "<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>"
PORTAL_SUCCESS_ANSWERS: Final[dict[str, tuple[int, str]]] = {
    "/generate_204": (204, ""),
    "/gen_204": (204, ""),
    "/hotspot-detect.html": (200, _SUCCESS_PAGE),
    "/library/test/success.html": (200, _SUCCESS_PAGE),
    "/ncsi.txt": (200, "Microsoft NCSI"),
    "/connecttest.txt": (200, "Microsoft Connect Test"),
    "/canonical.html": (
        200,
        '<meta http-equiv="refresh" content="0;url=https://support.mozilla.org/kb/captive-portal"/>',
    ),
    "/success.txt": (200, "success\n"),
}
"""What each probe expects when there is no captive portal (sent to released clients)."""
MAX_RELEASED_CLIENTS: Final = 256
_OWN_HOSTS: Final = frozenset({"localhost", "127.0.0.1", "::1"})

# Endpoints reachable without a login (first-run page and login page).
_PUBLIC_ENDPOINTS: Final = frozenset({"auth.login", "auth.login_submit"})
_FIRST_RUN_ENDPOINTS: Final = frozenset({"auth.first_run", "auth.first_run_submit"})
# Polled by an open page without a person acting: they must not keep a session alive.
_PASSIVE_ENDPOINTS: Final = frozenset({"status_page.data"})

_ERROR_TEXTS: Final = {
    400: "The request could not be understood.",
    403: "The request was rejected. Reload the page and try again.",
    404: "This page does not exist.",
    405: "This action is not allowed here.",
    413: "The upload is too large.",
    429: "Too many attempts. Wait a moment and try again.",
}


class SettingsUnavailableError(RuntimeError):
    """The settings file exists but cannot be used; nothing may be configured meanwhile."""


@dataclass(slots=True)
class Services:
    """Everything the views share; stored in ``app.extensions``."""

    store: SettingsStore
    hooks: SetupHooks
    assets_dir: Path
    clock: Callable[[], float]
    throttle: LoginThrottle
    sessions: SessionRegistry = field(default_factory=SessionRegistry)
    """Valid session ids; the cookie alone does not make a session."""
    updates: UpdateSupport | None = None
    log_runner: CommandRunner = run_command
    """Runs journalctl for the log download; replaced in tests."""
    released: OrderedDict[str, None] = field(default_factory=OrderedDict)
    """Addresses of clients that logged in; their probes are answered as "internet ok"."""
    released_lock: threading.Lock = field(default_factory=threading.Lock)
    lock: threading.Lock = field(default_factory=threading.Lock)
    """Serialises read-modify-write cycles of the settings file."""
    preview_lock: threading.Lock = field(default_factory=threading.Lock)
    """One receipt preview is rendered at a time, so the previews cannot starve the device."""

    def release_client(self, address: str | None) -> None:
        """Remember a client address that logged in (in memory, the oldest ones drop out)."""
        if not address:
            return
        with self.released_lock:
            self.released[address] = None
            self.released.move_to_end(address)
            while len(self.released) > MAX_RELEASED_CLIENTS:
                self.released.popitem(last=False)

    def is_released(self, address: str | None) -> bool:
        """Whether the client at ``address`` has logged in since the service started."""
        with self.released_lock:
            return address in self.released

    def load(self) -> Settings:
        """Return the current settings, read once per request."""
        cached: Settings | None = g.get("settings")
        if cached is not None:
            return cached
        result = self.store.load()
        if result.status is LoadStatus.DEFAULTS_INVALID:
            raise SettingsUnavailableError("; ".join(result.problems))
        g.settings = result.settings
        return result.settings

    def update(self, change: Callable[[Settings], Settings]) -> Settings:
        """Apply ``change`` to the stored settings and save the result.

        Raises :class:`SettingsValidationError` for invalid settings and
        :class:`OSError` if the file cannot be written; whatever ``change``
        raises is passed on. Nothing is written in these cases.
        """
        with self.lock:
            result = self.store.load()
            if result.status is LoadStatus.DEFAULTS_INVALID:
                raise SettingsUnavailableError("; ".join(result.problems))
            new = change(result.settings)
            self.store.save(new)
        g.settings = new
        self.hooks.settings_changed(new)
        return new


def services() -> Services:
    """Return the services of the current application."""
    result: Services = current_app.extensions["setup_ui"]
    return result


def csrf_token() -> str:
    """Return the CSRF token of the session, creating it if needed."""
    token: str | None = session.get("csrf")
    if token is None:
        token = new_token()
        session["csrf"] = token
    return token


def start_session(settings: Settings) -> None:
    """Begin an authenticated session with a fresh CSRF token (no session fixation)."""
    shared = services()
    shared.sessions.revoke(session.get("sid"))
    session.clear()
    session["sid"] = shared.sessions.create()
    session["auth"] = password_fingerprint(settings.system.admin_password_hash)
    session["seen"] = services().clock()
    session["csrf"] = new_token()


def end_session() -> None:
    """Revoke the session of the request on the server and clear its cookie."""
    services().sessions.revoke(session.get("sid"))
    session.clear()


def is_authenticated() -> bool:
    """Whether the request belongs to a valid, unexpired session."""
    return bool(g.get("authenticated"))


class _UploadRequest(Request):
    """Request that keeps large uploads in the update work directory, not in ``/tmp``.

    ``/tmp`` is RAM-backed on the device, and the server has already buffered
    the body there once. A second copy of a bundle in RAM is avoided by parsing
    the upload into the work directory (named, so that the view can link it
    instead of copying it again).
    """

    def _get_file_stream(
        self,
        total_content_length: int | None,
        content_type: str | None,
        filename: str | None = None,
        content_length: int | None = None,
    ) -> IO[bytes]:
        updates = current_app.extensions["setup_ui"].updates
        if (
            updates is None
            or updates.work_dir is None
            or total_content_length is None
            or total_content_length <= _SPOOL_BYTES
        ):
            return super()._get_file_stream(
                total_content_length, content_type, filename, content_length
            )
        return tempfile.NamedTemporaryFile("w+b", dir=updates.work_dir, prefix="tip-upload-")


def create_app(
    store: SettingsStore,
    *,
    assets_dir: Path,
    hooks: SetupHooks,
    host: str = DEFAULT_HOST,
    force_all_interfaces: bool = False,
    clock: Callable[[], float] = time.monotonic,
    updates: UpdateSupport | None = None,
    log_runner: CommandRunner = run_command,
) -> Flask:
    """Build the web interface.

    ``host`` is the address :func:`~track_id_printer.setup_ui.server.serve` will
    bind to (the Wi-Fi interface); the wildcard addresses are refused unless
    ``force_all_interfaces`` is set. ``clock`` supplies seconds for session
    timeout and login throttling and can be replaced in tests. ``updates`` adds
    the software update form to the System page; its upload is the only request
    that may be larger than a settings import (the server limit is raised to fit
    it, every other endpoint keeps the small limit). ``log_runner`` runs
    ``journalctl`` for the log download.
    """
    check_bind_host(host, force=force_all_interfaces)
    app = Flask(__name__)
    app.request_class = _UploadRequest
    app.config.update(
        # A new key at every start: a restart ends all sessions.
        SECRET_KEY=secrets.token_bytes(32),
        SESSION_COOKIE_NAME="tip_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        # The interface is served over plain HTTP on a WPA2 network (ADR 0016).
        SESSION_COOKIE_SECURE=False,
        MAX_CONTENT_LENGTH=(
            max(MAX_REQUEST_BYTES, updates.max_bytes + UPLOAD_OVERHEAD_BYTES)
            if updates is not None
            else MAX_REQUEST_BYTES
        ),
        SETUP_UI_HOST=host,
        SETUP_UI_FORCE_BIND=force_all_interfaces,
    )
    app.extensions["setup_ui"] = Services(
        store=store,
        hooks=hooks,
        assets_dir=assets_dir,
        clock=clock,
        throttle=LoginThrottle(clock),
        updates=updates,
        log_runner=log_runner,
    )
    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["hooks"] = hooks
    app.jinja_env.globals["is_authenticated"] = is_authenticated

    # Imported here because the views import this module.
    from track_id_printer.setup_ui.views_auth import auth
    from track_id_printer.setup_ui.views_log import device_log
    from track_id_printer.setup_ui.views_pages import pages
    from track_id_printer.setup_ui.views_receipt import designer
    from track_id_printer.setup_ui.views_status import status_page

    app.register_blueprint(auth)
    app.register_blueprint(pages)
    app.register_blueprint(device_log)
    app.register_blueprint(designer)
    app.register_blueprint(status_page)
    app.before_request(_portal_redirect)
    app.before_request(_guard)
    app.after_request(_add_headers)
    app.register_error_handler(HTTPException, _http_error)
    app.register_error_handler(SettingsUnavailableError, _settings_unavailable)
    return app


def _request_host_name() -> str:
    """Return the host name of the ``Host`` header without port, in lower case."""
    host = request.host.lower()
    if host.startswith("["):  # IPv6 literal
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _is_own_host(name: str) -> bool:
    """Whether ``name`` is the address the interface is bound to or a name of the device."""
    bound = str(current_app.config["SETUP_UI_HOST"]).lower()
    return name == bound or name in _OWN_HOSTS or name.endswith(".local")


def _portal_redirect() -> ResponseReturnValue | None:
    """Send captive portal probes and requests for foreign names to the interface.

    The access point's DNS answers every name with the device address, so a
    phone that probes the internet lands here with a foreign ``Host`` header.
    The redirect needs no login and goes to the address the interface is bound
    to, which makes the phone offer to sign in.

    A client that has logged in is released: its probes get the answer of a
    network with internet access, so the phone stops treating the network as
    captive and sends normal app traffic (the browser) over it. Logging out
    does not take the release back; it ends when the service restarts.
    """
    answer = PORTAL_SUCCESS_ANSWERS.get(request.path)
    if answer is not None and services().is_released(request.remote_addr):
        status, body = answer
        return Response(body, status=status, mimetype="text/html")
    if request.path not in PORTAL_PROBE_PATHS and _is_own_host(_request_host_name()):
        return None
    host = str(current_app.config["SETUP_UI_HOST"])
    if ":" in host:
        host = f"[{host}]"
    port = request.environ.get("SERVER_PORT", "80")
    suffix = "" if port == "80" else f":{port}"
    return redirect(f"http://{host}{suffix}/", code=302)


def _guard() -> ResponseReturnValue | None:
    """Apply CSRF protection, first-run redirect, login requirement and timeout."""
    endpoint = request.endpoint
    if endpoint is None or endpoint == "static":
        return None
    shared = services()
    if endpoint != UPDATE_ENDPOINT:
        request.max_content_length = MAX_REQUEST_BYTES  # set before the body is read
    settings = shared.load()
    _check_session(settings, shared)
    if request.method == "POST":
        sent = request.form.get(CSRF_FIELD, "")
        expected = session.get("csrf")
        if not isinstance(expected, str) or not tokens_match(expected, sent):
            return error_page(403)
        shared.hooks.note_activity()
    if settings.system.admin_password_hash is None:
        # An update may be installed before the first-time setup: a device whose
        # software cannot save the setup can still be updated without reflashing.
        # Only signed bundles are accepted, and only over the device's own Wi-Fi.
        if endpoint in _FIRST_RUN_ENDPOINTS or endpoint == UPDATE_ENDPOINT:
            return None
        return redirect(url_for("auth.first_run"))
    if endpoint in _FIRST_RUN_ENDPOINTS:
        return redirect(url_for("pages.home"))
    if endpoint in _PUBLIC_ENDPOINTS:
        return None
    if not is_authenticated():
        return redirect(url_for("auth.login"))
    return None


def _check_session(settings: Settings, shared: Services) -> None:
    """Set ``g.authenticated``; end sessions that expired or belong to an old password."""
    g.authenticated = False
    fingerprint = session.get("auth")
    if fingerprint is None:
        return
    seen = session.get("seen")
    now = shared.clock()
    expected = password_fingerprint(settings.system.admin_password_hash)
    valid = (
        isinstance(fingerprint, str)
        and tokens_match(expected, fingerprint)
        and shared.sessions.is_valid(session.get("sid"))
    )
    if not valid or not isinstance(seen, (int, float)):
        session.clear()
        return
    if now - seen > SESSION_TIMEOUT_S or now < seen:
        session.clear()
        flash("Your session expired. Log in again.", "error")
        return
    if request.endpoint not in _PASSIVE_ENDPOINTS:
        session["seen"] = now
    g.authenticated = True


def _add_headers(response: Response) -> Response:
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


def error_page(status: int, message: str | None = None) -> Response:
    """Render the error page with the given status."""
    text = message or _ERROR_TEXTS.get(status, "Something went wrong.")
    return Response(render_template("error.html", status=status, message=text), status=status)


def _http_error(error: HTTPException) -> Response:
    return error_page(error.code or 500)


def _settings_unavailable(error: SettingsUnavailableError) -> Response:
    del error  # the problem is logged by the device service, not shown to the network
    return error_page(
        503,
        "The settings file cannot be read. Nothing can be configured until it is "
        "repaired or removed on the device.",
    )


__all__ = [
    "CSRF_FIELD",
    "MAX_REQUEST_BYTES",
    "SESSION_TIMEOUT_S",
    "Services",
    "SettingsUnavailableError",
    "create_app",
    "csrf_token",
    "end_session",
    "error_page",
    "is_authenticated",
    "services",
    "start_session",
]
