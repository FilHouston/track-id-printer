# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The pages behind the login: home, behaviour, printer, network and system.

The receipt designer and the status page have their own modules.
"""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Final

from flask import (
    Blueprint,
    Response,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask.typing import ResponseReturnValue

from track_id_printer.printer.bluetooth_printer import is_bluetooth_address
from track_id_printer.printer.bluetooth_setup import BluetoothDevice
from track_id_printer.settings import (
    PrinterTransport,
    Settings,
    SettingsValidationError,
    TransferError,
    export_settings,
    hash_password,
    import_json,
)
from track_id_printer.settings.passwords import check_admin_password
from track_id_printer.settings.transfer import MAX_IMPORT_BYTES
from track_id_printer.setup_ui.app import (
    Services,
    end_session,
    error_page,
    services,
    start_session,
)
from track_id_printer.setup_ui.forms import (
    FormResult,
    WifiResult,
    apply_access_point,
    apply_behaviour,
    apply_network_general,
    apply_printer,
    apply_time_zone,
    apply_wifi,
    behaviour_values,
    network_values,
    printer_values,
    system_values,
    wifi_rows,
)
from track_id_printer.setup_ui.hooks import HookError
from track_id_printer.setup_ui.timezones import time_zone_names
from track_id_printer.setup_ui.updates import (
    BUNDLE_SUFFIX,
    QUIET_PERIOD_S,
    UploadTooLargeError,
    save_upload,
)
from track_id_printer.setup_ui.views_auth import (
    check_current_password,
    client_key,
    render_first_run,
    throttled_response,
)
from track_id_printer.update.apply import UpdateFailed, UpdateRejected

pages = Blueprint("pages", __name__)
_LOGGER = logging.getLogger(__name__)

FACTORY_RESET_WORD: Final = "RESET"
EXPORT_FILE_NAME: Final = "track-id-printer-settings.json"
_CLOCK_MIN: Final = datetime(2024, 1, 1, tzinfo=UTC)
_CLOCK_MAX: Final = datetime(2100, 1, 1, tzinfo=UTC)

# A page renders itself from the settings and, after a failed form, the result.
Renderer = Callable[[Settings, FormResult | None], Response]


def _page(template: str, status: int = 200, **context: object) -> Response:
    return Response(render_template(template, **context), status=status)


def _submit(
    apply: Callable[[Settings, Mapping[str, str]], FormResult],
    render: Renderer,
    success: str,
    endpoint: str,
) -> ResponseReturnValue:
    """Validate a form against the current settings, save it and redirect, or show errors."""
    shared = services()
    outcome: list[FormResult] = []

    def change(current: Settings) -> Settings:
        result = apply(current, request.form)
        outcome.append(result)
        if result.settings is None:
            raise SettingsValidationError([])
        return result.settings

    try:
        shared.update(change)
    except SettingsValidationError:
        return render(shared.load(), outcome[-1])
    except OSError as error:
        flash(f"The settings could not be saved: {error.strerror or error}", "error")
        response = render(shared.load(), outcome[-1] if outcome else None)
        response.status_code = 500
        return response
    flash(success, "success")
    return redirect(url_for(endpoint))


def _form_context(
    settings: Settings,
    result: FormResult | None,
    base: Callable[[Settings], dict[str, str]],
    form: str,
) -> dict[str, object]:
    """Values and errors for a page; ``form`` names the form the errors belong to."""
    values = base(settings)
    errors = {}
    if result is not None:
        values = {**values, **result.values}
        errors = result.errors
    return {"values": values, "errors": errors, "failed_form": form if result else ""}


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------


@pages.get("/")
def home() -> ResponseReturnValue:
    """Overview with links to the sections."""
    return _page("home.html")


# ---------------------------------------------------------------------------
# Behaviour
# ---------------------------------------------------------------------------


def _render_behaviour(settings: Settings, result: FormResult | None) -> Response:
    context = _form_context(settings, result, behaviour_values, "behaviour")
    return _page("behaviour.html", 422 if result else 200, **context)


@pages.get("/behaviour")
def behaviour() -> ResponseReturnValue:
    """Show the behaviour settings."""
    return _render_behaviour(services().load(), None)


@pages.post("/behaviour")
def behaviour_submit() -> ResponseReturnValue:
    """Save the behaviour settings."""
    return _submit(
        apply_behaviour, _render_behaviour, "Behaviour settings saved.", "pages.behaviour"
    )


# ---------------------------------------------------------------------------
# Printer
# ---------------------------------------------------------------------------


def _render_printer(
    settings: Settings,
    result: FormResult | None,
    devices: tuple[BluetoothDevice, ...] | None = None,
) -> Response:
    """Render the printer page; ``devices`` is the result of a Bluetooth search, if any."""
    context = _form_context(settings, result, printer_values, "printer")
    return _page(
        "printer.html",
        422 if result else 200,
        devices=devices,
        current_address=settings.printer.bluetooth_address,
        **context,
    )


@pages.get("/printer")
def printer() -> ResponseReturnValue:
    """Show the printer settings."""
    return _render_printer(services().load(), None)


@pages.post("/printer")
def printer_submit() -> ResponseReturnValue:
    """Save the printer settings."""
    return _submit(apply_printer, _render_printer, "Printer settings saved.", "pages.printer")


@pages.post("/printer/bluetooth/search")
def bluetooth_search() -> ResponseReturnValue:
    """Search for Bluetooth devices nearby and list them on the printer page."""
    shared = services()
    try:
        devices = shared.hooks.bluetooth_scan()
    except HookError as error:
        flash(f"The Bluetooth search failed: {error}", "error")
        return redirect(url_for("pages.printer"))
    return _render_printer(shared.load(), None, devices)


@pages.post("/printer/bluetooth/use")
def bluetooth_use() -> ResponseReturnValue:
    """Trust the chosen device and save it as the Bluetooth printer."""
    address = request.form.get("address", "").strip().upper()
    if not is_bluetooth_address(address):
        flash("Choose a device from the search results.", "error")
        return redirect(url_for("pages.printer"))
    shared = services()
    trust_problem = ""
    try:
        shared.hooks.bluetooth_trust(address)
    except HookError as error:
        trust_problem = str(error)

    def change(current: Settings) -> Settings:
        printer = replace(
            current.printer, transport=PrinterTransport.BLUETOOTH, bluetooth_address=address
        )
        return replace(current, printer=printer)

    try:
        shared.update(change)
    except (SettingsValidationError, OSError) as error:
        flash(f"The printer could not be saved: {error}", "error")
        return redirect(url_for("pages.printer"))
    if trust_problem:
        flash(
            f"Printer {address} saved, but trusting it failed ({trust_problem}). "
            "Printing connects by address and does not need it for most printers; "
            "check the reachability on the status page.",
            "info",
        )
    else:
        flash(f"Printer {address} saved and trusted.", "success")
    return redirect(url_for("pages.printer"))


@pages.post("/printer/test-print")
def test_print() -> ResponseReturnValue:
    """Print a test receipt with the saved settings."""
    try:
        services().hooks.test_print()
    except HookError as error:
        flash(f"The test print failed: {error}", "error")
    else:
        flash("Test print started.", "success")
    return redirect(url_for("pages.printer"))


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------


def _render_network(
    settings: Settings, result: FormResult | None, form: str = "", status: int = 200
) -> Response:
    context = _form_context(settings, result, network_values, form)
    rows = result.rows if isinstance(result, WifiResult) else wifi_rows(settings)
    return _page("network.html", status, rows=rows, **context)


def _network_renderer(form: str) -> Renderer:
    def render(settings: Settings, result: FormResult | None) -> Response:
        return _render_network(settings, result, form, 422 if result else 200)

    return render


@pages.get("/network")
def network() -> ResponseReturnValue:
    """Show the network settings."""
    return _render_network(services().load(), None)


@pages.post("/network/wifi")
def network_wifi() -> ResponseReturnValue:
    """Add, remove and re-prioritise known Wi-Fi networks."""
    return _submit(apply_wifi, _network_renderer("wifi"), "Wi-Fi networks saved.", "pages.network")


@pages.post("/network/general")
def network_general() -> ResponseReturnValue:
    """Save Wi-Fi country and host name."""
    return _submit(
        apply_network_general,
        _network_renderer("general"),
        "Network settings saved.",
        "pages.network",
    )


@pages.post("/network/access-point")
def network_access_point() -> ResponseReturnValue:
    """Save the access point name, password and window."""
    return _submit(
        apply_access_point,
        _network_renderer("access-point"),
        "Access point saved.",
        "pages.network",
    )


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------


def _render_system(
    settings: Settings,
    result: FormResult | None = None,
    *,
    form: str = "",
    status: int = 200,
    errors: dict[str, list[str]] | None = None,
    import_errors: tuple[str, ...] = (),
    update_errors: tuple[str, ...] = (),
) -> Response:
    context = _form_context(settings, result, system_values, form)
    if errors:
        context["errors"] = errors
        context["failed_form"] = form
    return _page(
        "system.html",
        status,
        time_zones=time_zone_names(),
        import_errors=import_errors,
        update_errors=update_errors,
        update_support=services().updates,
        **context,
    )


@pages.get("/system")
def system() -> ResponseReturnValue:
    """Show the system page."""
    return _render_system(services().load())


@pages.post("/system/time-zone")
def system_time_zone() -> ResponseReturnValue:
    """Save the time zone."""

    def render(settings: Settings, result: FormResult | None) -> Response:
        return _render_system(settings, result, form="time-zone", status=422)

    return _submit(apply_time_zone, render, "Time zone saved.", "pages.system")


@pages.post("/system/password")
def system_password() -> ResponseReturnValue:
    """Change the admin password; the current one is required."""
    shared = services()
    settings = shared.load()
    wait = shared.throttle.seconds_locked(client_key())
    if wait:
        return throttled_response(wait, "system.html", **_system_context(settings, "password", {}))
    form = request.form
    errors: dict[str, list[str]] = {}
    if not check_current_password(shared, settings, form.get("current_password", "")):
        errors["current_password"] = ["The current password is wrong"]
    new = form.get("new_password", "")
    problem = check_admin_password(new)
    if problem:
        errors["new_password"] = [f"Password {problem}"]
    elif new != form.get("new_password_confirm", ""):
        errors["new_password_confirm"] = ["The two passwords differ"]
    if errors:
        return _render_system(settings, form="password", status=422, errors=errors)
    hashed = hash_password(new)
    try:
        saved = shared.update(
            lambda current: replace(
                current, system=replace(current.system, admin_password_hash=hashed)
            )
        )
    except OSError as error:
        flash(f"The password could not be saved: {error.strerror or error}", "error")
        return redirect(url_for("pages.system"))
    # The old sessions belong to the old password; continue with a new one.
    shared.sessions.revoke_all()
    start_session(saved)
    flash("Admin password changed.", "success")
    return redirect(url_for("pages.system"))


def _system_context(
    settings: Settings, form: str, errors: dict[str, list[str]]
) -> dict[str, object]:
    return {
        **_form_context(settings, None, system_values, form),
        "errors": errors,
        "time_zones": time_zone_names(),
        "import_errors": (),
        "update_errors": (),
        "update_support": services().updates,
    }


@pages.post("/system/clock")
def system_clock() -> ResponseReturnValue:
    """Set the clock from the time the browser sent."""
    moment = _parse_browser_time(request.form.get("browser_time_ms", ""))
    if moment is None:
        flash("The browser did not send a usable time. Enable JavaScript and try again.", "error")
        return redirect(url_for("pages.system"))
    try:
        services().hooks.set_clock(moment)
    except HookError as error:
        flash(f"The clock could not be set: {error}", "error")
    else:
        flash(f"Clock set to {moment:%Y-%m-%d %H:%M:%S} UTC.", "success")
    return redirect(url_for("pages.system"))


def _parse_browser_time(raw: str) -> datetime | None:
    """Convert milliseconds since the epoch to an aware UTC time, or ``None`` if implausible."""
    try:
        moment = datetime.fromtimestamp(int(raw) / 1000, tz=UTC)
    except (ValueError, OverflowError, OSError):
        return None
    return moment if _CLOCK_MIN <= moment < _CLOCK_MAX else None


@pages.get("/system/export")
def system_export() -> ResponseReturnValue:
    """Download all settings except passwords, with logo and fonts."""
    shared = services()
    result = export_settings(shared.load(), assets_dir=shared.assets_dir, include_assets=True)
    return Response(
        result.to_json(),
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="{EXPORT_FILE_NAME}"'},
    )


@pages.post("/system/import")
def system_import() -> ResponseReturnValue:
    """Import an uploaded settings file; nothing is written unless all of it is valid."""
    shared = services()
    upload = request.files.get("settings_file")
    raw = upload.stream.read(MAX_IMPORT_BYTES + 1) if upload is not None else b""
    if not raw:
        return _import_failed(shared, ("Choose a settings file to import.",))
    notes: tuple[str, ...] = ()

    def change(current: Settings) -> Settings:
        nonlocal notes
        result = import_json(raw, current, assets_dir=shared.assets_dir)
        notes = result.warnings
        if result.assets:
            shared.store.write_assets(result.assets)
        return result.settings

    try:
        shared.update(change)
    except TransferError as error:
        return _import_failed(shared, (str(error),))
    except SettingsValidationError as error:
        return _import_failed(shared, tuple(str(issue) for issue in error.issues))
    except OSError as error:
        return _import_failed(shared, (f"The settings could not be saved: {error.strerror}",), 500)
    flash("Settings imported.", "success")
    for note in notes:
        flash(note, "info")
    return redirect(url_for("pages.system"))


def _import_failed(shared: Services, problems: tuple[str, ...], status: int = 422) -> Response:
    return _render_system(shared.load(), form="import", status=status, import_errors=problems)


@pages.post("/system/update")
def system_update() -> ResponseReturnValue:
    """Verify and install an uploaded update bundle, then reboot into the trial boot."""
    shared = services()
    support = shared.updates
    if support is None:
        return error_page(404)
    if support.dj_link_seen_within(QUIET_PERIOD_S):
        return _update_failed(
            shared,
            "Pro DJ Link devices were seen on the DJ network within the last "
            f"{QUIET_PERIOD_S:.0f} seconds, so the update was refused: installing it could "
            "disturb a running set. Try again when the players are switched off.",
            409,
        )
    if not support.lock.acquire(blocking=False):
        return _update_failed(shared, "Another update is already running.", 409)
    try:
        upload = request.files.get("bundle_file")
        if upload is None or not upload.filename:
            return _update_failed(shared, "Choose an update file (.tipbundle).")
        if not upload.filename.lower().endswith(BUNDLE_SUFFIX):
            return _update_failed(shared, f"An update file ends in {BUNDLE_SUFFIX}.")
        with tempfile.TemporaryDirectory(dir=support.work_dir, prefix="tip-update-") as directory:
            path = Path(directory) / f"upload{BUNDLE_SUFFIX}"
            try:
                _store_upload(upload.stream, path, support.max_bytes)
            except UploadTooLargeError as error:
                return _update_failed(shared, f"{error}.", 413)
            return _apply_update(shared, path)
    finally:
        support.lock.release()


def _store_upload(stream: IO[bytes], target: Path, max_bytes: int) -> None:
    """Put the uploaded file at ``target``; link it when it is already a file next to it."""
    name = getattr(stream, "name", None)
    if isinstance(name, str) and Path(name).is_file():
        if Path(name).stat().st_size > max_bytes:
            raise UploadTooLargeError(f"The file is larger than {max_bytes // (1024 * 1024)} MiB")
        try:
            os.link(name, target)
        except OSError:
            pass  # another file system: copy below
        else:
            return
    save_upload(stream, target, max_bytes)


def _apply_update(shared: Services, path: Path) -> ResponseReturnValue:
    support = shared.updates
    assert support is not None  # noqa: S101  # checked by the caller
    try:
        result = support.apply(path)
    except UpdateRejected as error:
        return _update_failed(shared, f"The update was rejected: {error}", 422)
    except UpdateFailed as error:
        return _update_failed(shared, f"The update could not be installed: {error}", 500)
    except OSError as error:
        return _update_failed(
            shared, f"The update could not be written: {error.strerror or error}", 500
        )
    _LOGGER.info("update to %s installed", result.version)
    text = f"Version {result.version} is installed."
    try:
        support.request_reboot()
    except OSError as error:
        _LOGGER.error("rebooting after the update failed: %s", error)
        text += " The reboot could not be started; switch the device off and on to start it."
    else:
        text += " The device reboots now. This takes about a minute"
        text += (
            "; then open this page again to continue with the first-time setup."
            if shared.load().system.admin_password_hash is None
            else "; then log in again."
        )
    if result.trial:
        text += (
            " The new version is confirmed after it has run for 30 seconds; "
            "otherwise the device returns to the previous version by itself."
        )
    end_session()
    return _page("message.html", title="Update installed", text=text)


def _update_failed(shared: Services, problem: str, status: int = 422) -> Response:
    settings = shared.load()
    if settings.system.admin_password_hash is None:
        values = {"time_zone": settings.system.time_zone}
        return render_first_run(values, {}, status=status, update_errors=(problem,))
    return _render_system(settings, form="update", status=status, update_errors=(problem,))


@pages.post("/system/restart")
def system_restart() -> ResponseReturnValue:
    """Restart the device."""
    try:
        services().hooks.restart()
    except HookError as error:
        flash(f"The restart failed: {error}", "error")
        return redirect(url_for("pages.system"))
    end_session()
    return _page(
        "message.html",
        title="Restarting",
        text=("The device restarts. This takes about a minute; then reconnect and log in again."),
    )


@pages.post("/system/factory-reset")
def system_factory_reset() -> ResponseReturnValue:
    """Delete all settings after a typed confirmation and the current admin password."""
    shared = services()
    settings = shared.load()
    wait = shared.throttle.seconds_locked(client_key())
    if wait:
        return throttled_response(
            wait, "system.html", **_system_context(settings, "factory-reset", {})
        )
    form = request.form
    errors: dict[str, list[str]] = {}
    if form.get("confirm", "").strip() != FACTORY_RESET_WORD:
        errors["confirm"] = [f"Type {FACTORY_RESET_WORD} to confirm"]
    if not check_current_password(shared, settings, form.get("current_password", "")):
        errors["current_password"] = ["The current password is wrong"]
    if errors:
        return _render_system(settings, form="factory-reset", status=422, errors=errors)
    try:
        shared.hooks.factory_reset()
    except HookError as error:
        flash(f"The factory reset failed: {error}", "error")
        return redirect(url_for("pages.system"))
    shared.sessions.revoke_all()
    session.clear()
    return _page(
        "message.html",
        title="Factory reset",
        text="All settings were deleted. Reload this page to set the device up again.",
    )
