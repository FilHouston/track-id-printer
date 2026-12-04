# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The receipt designer: profiles, logo and font uploads, live preview and test print."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Final

from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue

from track_id_printer.settings import LoadStatus, Settings, SettingsValidationError
from track_id_printer.settings.schema import BUNDLED_FONTS, MAX_PROFILES
from track_id_printer.settings.transfer import MAX_FONT_BYTES, MAX_LOGO_BYTES
from track_id_printer.setup_ui.app import Services, services
from track_id_printer.setup_ui.assets import (
    UploadError,
    ValidAsset,
    check_total_size,
    read_limited,
    unreferenced_assets,
    validate_font,
    validate_logo,
)
from track_id_printer.setup_ui.forms import FormResult
from track_id_printer.setup_ui.forms_receipt import (
    ProfileError,
    activate_profile,
    apply_profile,
    create_profile,
    delete_profile,
    duplicate_profile,
    find_profile,
    profile_values,
    rename_profile,
    replace_profile,
)
from track_id_printer.setup_ui.hooks import HookError
from track_id_printer.setup_ui.preview import receipt_preview, to_png, tracklist_preview
from track_id_printer.ticket import LABEL_LANGUAGES, TrackField

_LOGGER = logging.getLogger(__name__)

designer = Blueprint("designer", __name__)

FIELD_LABELS: Final = (
    (TrackField.ALBUM, "Album"),
    (TrackField.LABEL, "Label"),
    (TrackField.GENRE, "Genre"),
    (TrackField.BPM, "BPM"),
    (TrackField.KEY, "Key"),
    (TrackField.YEAR, "Year"),
)
FONT_NAMES: Final = {"default": "IBM Plex Sans (bundled)"}
DATE_FORMATS: Final = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y", "%d %b %Y")
LANGUAGE_NAMES: Final = {"en": "English", "de": "German"}


def _profile_name() -> str:
    """Return the profile a request is about; the active one if none is named."""
    named = request.form.get("profile") or request.args.get("profile")
    return named if named else services().load().receipt.active_profile


def _page(settings: Settings, name: str, result: FormResult | None = None) -> Response:
    try:
        index = find_profile(settings, name)
    except KeyError:
        abort(404)
    profile = settings.receipt.profiles[index]
    values = profile_values(profile)
    errors: dict[str, list[str]] = {}
    if result is not None:
        values = {**values, **result.values}
        errors = result.errors
    html = render_template(
        "receipt.html",
        profile=profile,
        profile_names=[p.name for p in settings.receipt.profiles],
        active_profile=settings.receipt.active_profile,
        max_profiles=MAX_PROFILES,
        values=values,
        errors=errors,
        failed_form="profile" if result is not None else "",
        font_options=[(font, FONT_NAMES.get(font, font)) for font in BUNDLED_FONTS],
        language_options=[(code, LANGUAGE_NAMES[code]) for code in LABEL_LANGUAGES],
        date_formats=DATE_FORMATS,
        track_fields=FIELD_LABELS,
        paper_width_mm=settings.printer.paper_width_mm,
        paper_width_dots=settings.printer.paper_width_dots,
        tracklist_enabled=settings.tracklist.enabled,
        logo_limit_kib=MAX_LOGO_BYTES // 1024,
        font_limit_kib=MAX_FONT_BYTES // 1024,
    )
    return Response(html, status=422 if result is not None else 200)


def _back(name: str) -> ResponseReturnValue:
    return redirect(url_for("designer.index", profile=name))


def _prune(shared: Services) -> None:
    """Delete logo and font files that no profile refers to any more.

    Runs under the settings lock, so an upload that wrote its file but has not
    saved the profile yet is never mistaken for a leftover.
    """
    with shared.lock:
        result = shared.store.load()
        if result.status is LoadStatus.DEFAULTS_INVALID:
            return
        stale = unreferenced_assets(result.settings, shared.store.assets_dir)
        try:
            shared.store.remove_assets(stale)
        except OSError as error:
            _LOGGER.warning("unused assets could not be removed: %s", error)


# ---------------------------------------------------------------------------
# Page and saving
# ---------------------------------------------------------------------------


@designer.get("/receipt")
def index() -> ResponseReturnValue:
    """Show the designer for one profile (default: the active one) with the live preview."""
    return _page(services().load(), _profile_name())


@designer.post("/receipt")
def save() -> ResponseReturnValue:
    """Save the layout settings of one profile."""
    shared = services()
    name = _profile_name()
    outcome: list[FormResult] = []

    def change(current: Settings) -> Settings:
        result = apply_profile(current, name, request.form)
        outcome.append(result)
        if result.settings is None:
            raise SettingsValidationError([])
        return result.settings

    try:
        shared.update(change)
    except KeyError:
        abort(404)
    except SettingsValidationError:
        return _page(shared.load(), name, outcome[-1])
    except OSError as error:
        flash(f"The settings could not be saved: {error.strerror or error}", "error")
        return _back(name)
    flash("Receipt layout saved.", "success")
    return _back(name)


# ---------------------------------------------------------------------------
# Profile list
# ---------------------------------------------------------------------------


def _list_action(
    action: Callable[[Settings], tuple[Settings, str]], success: str
) -> ResponseReturnValue:
    """Run a profile list action; ``action`` returns the settings and the profile to show next."""
    shared = services()
    shown: list[str] = []

    def change(current: Settings) -> Settings:
        new, name = action(current)
        shown.append(name)
        return new

    try:
        shared.update(change)
    except KeyError:
        abort(404)
    except ProfileError as error:
        flash(str(error), "error")
        return _back(_profile_name())
    except SettingsValidationError as error:
        flash(str(error.issues[0]) if error.issues else "The settings are invalid.", "error")
        return _back(_profile_name())
    except OSError as error:
        flash(f"The settings could not be saved: {error.strerror or error}", "error")
        return _back(_profile_name())
    _prune(shared)
    flash(success, "success")
    return _back(shown[0])


@designer.post("/receipt/profiles/new")
def profile_new() -> ResponseReturnValue:
    """Add a profile with the default layout."""
    raw = request.form.get("new_name", "")
    return _list_action(lambda current: create_profile(current, raw), "Profile created.")


@designer.post("/receipt/profiles/rename")
def profile_rename() -> ResponseReturnValue:
    """Rename a profile."""
    source, raw = _profile_name(), request.form.get("new_name", "")
    return _list_action(lambda current: rename_profile(current, source, raw), "Profile renamed.")


@designer.post("/receipt/profiles/duplicate")
def profile_duplicate() -> ResponseReturnValue:
    """Copy a profile under a new name."""
    source, raw = _profile_name(), request.form.get("new_name", "")
    return _list_action(
        lambda current: duplicate_profile(current, source, raw), "Profile duplicated."
    )


@designer.post("/receipt/profiles/delete")
def profile_delete() -> ResponseReturnValue:
    """Delete a profile that is not active; its unused logo and font files go with it."""
    source = _profile_name()

    def action(current: Settings) -> tuple[Settings, str]:
        new = delete_profile(current, source)
        return new, new.receipt.active_profile

    return _list_action(action, "Profile deleted.")


@designer.post("/receipt/profiles/activate")
def profile_activate() -> ResponseReturnValue:
    """Make a profile the one that is printed."""
    source = _profile_name()
    return _list_action(
        lambda current: (activate_profile(current, source), source), "Profile is now active."
    )


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------


def _upload(
    field_name: str,
    attribute: str,
    limit: int,
    validate: Callable[[bytes], ValidAsset],
    success: str,
) -> ResponseReturnValue:
    """Validate an uploaded file completely, then store it and point the profile at it."""
    shared = services()
    name = _profile_name()
    upload = request.files.get(field_name)
    try:
        asset = validate(read_limited(upload.stream if upload is not None else None, limit))

        def change(current: Settings) -> Settings:
            candidate = replace_profile(current, name, **{attribute: asset.name})
            check_total_size(candidate, shared.store.assets_dir, asset)
            shared.store.write_assets({asset.name: asset.data})
            return candidate

        shared.update(change)
    except KeyError:
        abort(404)
    except UploadError as error:
        flash(str(error), "error")
        return _back(name)
    except (ProfileError, SettingsValidationError) as error:
        flash(str(error), "error")
        return _back(name)
    except OSError as error:
        flash(f"The file could not be saved: {error.strerror or error}", "error")
        _prune(shared)
        return _back(name)
    _prune(shared)
    flash(success, "success")
    return _back(name)


def _clear(attribute: str, success: str) -> ResponseReturnValue:
    name = _profile_name()
    shared = services()
    try:
        shared.update(lambda current: replace_profile(current, name, **{attribute: None}))
    except KeyError:
        abort(404)
    except OSError as error:
        flash(f"The settings could not be saved: {error.strerror or error}", "error")
        return _back(name)
    _prune(shared)
    flash(success, "success")
    return _back(name)


@designer.post("/receipt/logo")
def logo_upload() -> ResponseReturnValue:
    """Upload a PNG or JPEG logo for a profile."""
    return _upload("logo", "logo_file", MAX_LOGO_BYTES, validate_logo, "Logo uploaded.")


@designer.post("/receipt/logo/remove")
def logo_remove() -> ResponseReturnValue:
    """Remove the logo of a profile."""
    return _clear("logo_file", "Logo removed.")


@designer.post("/receipt/font")
def font_upload() -> ResponseReturnValue:
    """Upload a TrueType or OpenType font for a profile."""
    return _upload("font", "font_file", MAX_FONT_BYTES, validate_font, "Font uploaded.")


@designer.post("/receipt/font/remove")
def font_remove() -> ResponseReturnValue:
    """Go back to the bundled font for a profile."""
    return _clear("font_file", "Uploaded font removed.")


# ---------------------------------------------------------------------------
# Preview and test print
# ---------------------------------------------------------------------------


def _problems(result: FormResult) -> str:
    lines = [f"{name}: {', '.join(texts)}" for name, texts in sorted(result.errors.items())]
    return "; ".join(lines)


def _text(message: str, status: int) -> Response:
    return Response(message, status=status, mimetype="text/plain")


@designer.route("/receipt/preview.png", methods=["GET", "POST"])
def preview() -> ResponseReturnValue:
    """Render a preview with the print renderer and invented tracks.

    GET shows the saved profile. POST shows the form as it is now (a draft that
    is not saved) and answers 422 with a text if the draft is invalid.
    ``kind=tracklist`` shows the tracklist receipt, if that feature is on.
    """
    shared = services()
    settings = shared.load()
    name = _profile_name()
    kind = request.args.get("kind", "receipt")
    if kind not in ("receipt", "tracklist") or (
        kind == "tracklist" and not settings.tracklist.enabled
    ):
        abort(404)
    try:
        index = find_profile(settings, name)
    except KeyError:
        abort(404)
    if request.method == "POST":
        result = apply_profile(settings, name, request.form)
        if result.settings is None:
            return _text(f"The form has problems: {_problems(result)}", 422)
        settings = result.settings
    profile = settings.receipt.profiles[index]
    render = tracklist_preview if kind == "tracklist" else receipt_preview
    try:
        with shared.preview_lock:
            png = to_png(render(settings, shared.store.assets_dir, profile))
    except (ValueError, OSError) as error:
        _LOGGER.warning("preview failed: %s", error)
        return _text("The preview could not be rendered.", 422)
    return Response(png, mimetype="image/png", headers={"Cache-Control": "no-store"})


@designer.post("/receipt/test-print")
def test_print() -> ResponseReturnValue:
    """Print a test receipt with the saved active profile."""
    try:
        services().hooks.test_print()
    except HookError as error:
        flash(f"The test print failed: {error}", "error")
    else:
        flash("Test print started with the saved active profile.", "success")
    return _back(_profile_name())
