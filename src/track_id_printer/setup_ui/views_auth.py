# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""First-run setup, login and logout."""

from __future__ import annotations

import ipaddress
import logging
from dataclasses import replace

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from flask.typing import ResponseReturnValue

from track_id_printer.network.credentials import ACCESS_POINT_ADDRESS, ACCESS_POINT_CIDR
from track_id_printer.settings import (
    Settings,
    SettingsValidationError,
    hash_password,
    provision_first_start,
    validate_settings,
    verify_password,
)
from track_id_printer.settings.passwords import (
    MAX_ADMIN_PASSWORD_LENGTH,
    check_admin_password,
)
from track_id_printer.setup_ui.app import (
    Services,
    end_session,
    error_page,
    services,
    start_session,
)
from track_id_printer.setup_ui.forms import Errors, field_name
from track_id_printer.setup_ui.timezones import time_zone_names

_LOGGER = logging.getLogger(__name__)

auth = Blueprint("auth", __name__)


ACCESS_POINT_HINT = (
    f"You can now close the sign-in window and open http://{ACCESS_POINT_ADDRESS} "
    "in your browser, for example to upload a logo."
)


def finish_login() -> None:
    """Release the client from the captive portal and, on the access point, say how to go on."""
    address = request.remote_addr
    services().release_client(address)
    try:
        on_access_point = ipaddress.ip_address(address or "") in ipaddress.ip_network(
            ACCESS_POINT_CIDR, strict=False
        )
    except ValueError:
        on_access_point = False
    if on_access_point:
        flash(ACCESS_POINT_HINT, "info")


class _AlreadyConfiguredError(Exception):
    """The admin password was set by someone else while the form was open."""


def client_key() -> str:
    """Identify the client for login throttling."""
    return request.remote_addr or "unknown"


def throttled_response(wait: int, template: str, **context: object) -> Response:
    """Answer 429 with the page and a ``Retry-After`` header."""
    html = render_template(
        template, lock_message=f"Too many failed attempts. Try again in {wait} s.", **context
    )
    return Response(html, status=429, headers={"Retry-After": str(wait)})


def check_current_password(shared: Services, settings: Settings, password: str) -> bool:
    """Verify the admin password and update the throttle; the caller checked for a lock."""
    key = client_key()
    ok = len(password) <= MAX_ADMIN_PASSWORD_LENGTH and verify_password(
        password, settings.system.admin_password_hash
    )
    if ok:
        shared.throttle.record_success(key)
    else:
        shared.throttle.record_failure(key)
    return ok


@auth.get("/login")
def login() -> ResponseReturnValue:
    """Show the login form."""
    return render_template("login.html")


@auth.post("/login")
def login_submit() -> ResponseReturnValue:
    """Check the password; five failures lock the client for a minute."""
    shared = services()
    wait = shared.throttle.seconds_locked(client_key())
    if wait:
        return throttled_response(wait, "login.html")
    settings = shared.load()
    if check_current_password(shared, settings, request.form.get("password", "")):
        start_session(settings)
        finish_login()
        return redirect(url_for("pages.home"))
    wait = shared.throttle.seconds_locked(client_key())
    if wait:
        return throttled_response(wait, "login.html")
    return Response(render_template("login.html", error="Wrong password."), status=401)


@auth.post("/logout")
def logout() -> ResponseReturnValue:
    """End the session; the server forgets it, so a copied cookie is useless."""
    end_session()
    return redirect(url_for("auth.login"))


@auth.get("/first-run")
def first_run() -> ResponseReturnValue:
    """Show the first-run form: admin password, Wi-Fi country and time zone."""
    return render_first_run({"time_zone": services().load().system.time_zone}, {})


def render_first_run(
    values: dict[str, str],
    errors: Errors,
    *,
    status: int = 200,
    update_errors: tuple[str, ...] = (),
) -> Response:
    """Render the first-run form, with the software update form below it."""
    page = render_template(
        "first_run.html",
        values=values,
        errors=errors,
        time_zones=time_zone_names(),
        update_support=services().updates,
        update_errors=update_errors,
    )
    return Response(page, status=status)


@auth.post("/first-run")
def first_run_submit() -> ResponseReturnValue:
    """Store the admin password, Wi-Fi country and time zone."""
    shared = services()
    form = request.form
    password = form.get("password", "")
    errors: Errors = {}
    problem = check_admin_password(password)
    if problem:
        errors["password"] = [f"Password {problem}"]
    elif password != form.get("password_confirm", ""):
        errors["password_confirm"] = ["The two passwords differ"]
    country = form.get("wifi_country", "").strip().upper()
    time_zone = form.get("time_zone", "").strip()

    def change(current: Settings) -> Settings:
        if current.system.admin_password_hash is not None:
            raise _AlreadyConfiguredError
        network = replace(current.network, wifi_country=country)
        system = replace(current.system, time_zone=time_zone)
        candidate = replace(current, network=network, system=system)
        for issue in validate_settings(candidate):
            field = field_name(issue.path)
            if field in ("wifi_country", "time_zone"):
                errors.setdefault(field, []).append(issue.message)
        if errors:
            raise SettingsValidationError([])
        # Hashing is slow on purpose, so it only runs for a valid form.
        hashed = replace(system, admin_password_hash=hash_password(password))
        return provision_first_start(replace(candidate, system=hashed))

    try:
        saved = shared.update(change)
    except _AlreadyConfiguredError:
        return redirect(url_for("pages.home"))
    except SettingsValidationError:
        return render_first_run(
            {"wifi_country": country, "time_zone": time_zone}, errors, status=422
        )
    except OSError as error:
        # Shown as well: before the first save nobody can log in to read the status page.
        _LOGGER.exception("first-time setup could not be saved")
        return error_page(500, f"The settings could not be saved: {error}")
    start_session(saved)
    finish_login()
    return redirect(url_for("pages.home"))
