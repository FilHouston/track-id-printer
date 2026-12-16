# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The status page and its JSON feed.

``SetupHooks.status()`` returns the dictionary of
:func:`track_id_printer.status.to_dict`. This module turns it into readable
rows; every key is optional, so a partial dictionary shows less instead of
failing.

Live update: ``/status.json`` returns the raw status and the rendered page
body; ``app.js`` polls it every two seconds and replaces the body. Without
JavaScript a ``<noscript>`` meta refresh reloads the page every five seconds.
A content security policy limits scripts, styles, images, frames and form
targets; it does not restrict a meta refresh, which only navigates to the same
address.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Blueprint, Response, jsonify, render_template
from flask.typing import ResponseReturnValue

from track_id_printer.setup_ui.app import services
from track_id_printer.setup_ui.hooks import HookError

status_page = Blueprint("status_page", __name__)

REFRESH_MS: Final = 2000
NOSCRIPT_REFRESH_S: Final = 5

REASON_TEXTS: Final = {
    "selected": "Would print: this track qualifies.",
    "selected_fallback": "Would print: no deck met all rules, so the best guess is used.",
    "not_playing": "Not printed: the deck is not playing.",
    "metadata_missing": "Not printed: title, artist or duration is not known yet.",
    "not_on_air": "Not printed: the mixer has this channel off air.",
    "before_window": "Not printed: too early in the track (before the mid-track window).",
    "after_window": "Not printed: too late in the track (after the mid-track window).",
    "duplicate": "Not printed: the same track is already counted on another deck.",
    "over_limit": "Not printed: more tracks than allowed on one receipt.",
}
MEDIA_STATE_TEXTS: Final = {
    "reading": "export.pdb found, reading",
    "ready": "export.pdb read, track data available",
    "failed": "export.pdb could not be read, trying again",
}
SLOT_NAMES: Final = {1: "CD", 2: "SD card", 3: "USB drive", 4: "rekordbox"}
WIFI_TEXTS: Final = {
    "disabled": "Wi-Fi is not in use",
    "off": "Wi-Fi is off",
    "scanning": "Looking for a known network",
    "client_connecting": "Connecting to a known network",
    "client_connected": "Connected to a known network",
    "access_point": "Access point open",
    "access_point_expired": "Access point closed; Wi-Fi stays off until the next power-up",
}
BACKEND_TEXTS: Final = {
    "bluetooth": "Bluetooth printer",
    "serial": "Serial printer",
    "png": "PNG files (simulation)",
}
NOT_TAKING_PART_TEXT: Final = (
    "This device does not take part in the DJ network (no Ethernet interface is configured)."
)
PRESENCE_TEXTS: Final = {
    "waiting": "This device is waiting for players: none heard yet, or it has no address "
    "in their network.",
    "observing": "This device is watching which numbers are in use before it takes one.",
    "claiming": "This device is taking number {number} on the DJ network.",
    "announcing": "This device takes part in the DJ network as number {number}.",
    "silent": "This device is silent: every number from 7 to 15 is in use by other devices, "
    "so the players may not send it their status.",
    "error": "This device could not send on the DJ network and tries again shortly.",
}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _items(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _flag(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def format_duration(seconds: float | None) -> str:
    """Format seconds as ``2 d 3 h 4 min`` (the two largest units that are not zero)."""
    if seconds is None or seconds < 0:
        return "unknown"
    total = int(seconds)
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    parts = [(days, "d"), (hours, "h"), (minutes, "min"), (secs, "s")]
    shown = [f"{amount} {unit}" for amount, unit in parts if amount][:2]
    return " ".join(shown) if shown else "0 s"


def format_size(size: float) -> str:
    """Format a byte count as KiB below one MiB and as MiB with one decimal above."""
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KiB"
    return f"{size / (1024 * 1024):.1f} MiB"


def format_read_progress(item: Mapping[str, Any]) -> str:
    """Describe how much of a medium's ``export.pdb`` is read; empty if nothing is known."""
    done = _number(item.get("bytes_read"))
    total = _number(item.get("total_bytes"))
    if done is None or done < 0:
        return ""
    if total is None or total <= 0:
        return f"{format_size(done)} read"
    percent = min(100, int(100 * done // total))
    return f"{format_size(done)} of {format_size(total)} read ({percent} %)"


def format_time(raw: object, time_zone: str) -> str:
    """Format an ISO time in the configured zone; the raw text if it cannot be read."""
    text = _text(raw)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return text or "unknown"
    if moment.tzinfo is not None:
        with contextlib.suppress(ValueError, OSError, ZoneInfoNotFoundError):
            moment = moment.astimezone(ZoneInfo(time_zone))
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _print_row(raw: Mapping[str, Any], time_zone: str) -> dict[str, object]:
    return {
        "ok": raw.get("ok") is True,
        "at": format_time(raw.get("at"), time_zone),
        "detail": _text(raw.get("detail")),
    }


def _presence(data: Mapping[str, Any]) -> dict[str, str] | None:
    """How the device itself takes part in the DJ network; ``None`` if not reported."""
    if "announcer" not in data:
        return None
    raw = data.get("announcer")
    if not isinstance(raw, Mapping):
        return {"text": NOT_TAKING_PART_TEXT, "address": "", "error": "", "collisions": ""}
    state = _text(raw.get("state"))
    number = raw.get("device_number")
    template = PRESENCE_TEXTS.get(state, state or "unknown")
    text = template.format(number=number if isinstance(number, int) else "?")
    collisions = raw.get("collisions")
    last = raw.get("last_collision_number")
    conflict = ""
    if isinstance(collisions, int) and not isinstance(collisions, bool) and collisions > 0:
        conflict = (
            f"Another device used this device's number {collisions} time(s) since the start"
            + (f", last number {last}" if isinstance(last, int) else "")
            + "; each time this device went silent and chose again."
        )
    return {
        "text": text,
        "address": _text(raw.get("address")),
        "error": _text(raw.get("last_error")),
        "collisions": conflict,
    }


def _verdict(data: Mapping[str, Any]) -> tuple[bool, str]:
    """Whether a press would print right now, and what the user should read."""
    printable = data.get("printable") is True
    printer = _mapping(data.get("printer"))
    notes = []
    if data.get("cooldown_running") is True:
        notes.append("the cooldown after the last print is running, so presses are ignored")
    if data.get("rate_limited") is True:
        notes.append("the receipt rate limit is reached")
    if notes:
        return False, "A press prints nothing right now: " + " and ".join(notes) + "."
    if printable:
        text = "A press would print now."
        if printer.get("ready") is False:
            # The state is only a hint: a press tries to print whatever it says.
            if printer.get("reachable") is False:
                text += " The printer was not reachable at the last check; a press will still try."
            else:
                text += " The printer has not been reached yet; a press will still try."
        return True, text
    return False, "A press would print nothing: no deck qualifies (see the reasons below)."


def _reachability(printer: Mapping[str, Any], time_zone: str) -> str:
    """Describe what the last connection to the printer showed; empty if it is not checked."""
    if printer.get("checked") is not True:
        return ""
    reachable = printer.get("reachable")
    at = printer.get("reachability_at")
    when = f" (checked {format_time(at, time_zone)})" if at else ""
    if reachable is True:
        return f"reachable{when}"
    if reachable is False:
        detail = _text(printer.get("reachability_detail"))
        hint = "switched off, out of range, connected to another device or the address is wrong"
        return f"not reachable{when}: {detail or hint}"
    return "not checked yet"


_TRUST_TEXTS: dict[str, str] = {
    "pending": "not renewed yet",
    "waiting": "waiting for the Bluetooth controller",
    "trusted": "trusted since the last start",
    "failed": "renewal failed",
}


def _trust(printer: Mapping[str, Any]) -> str:
    """Describe the renewal of the printer's Bluetooth trust; empty if there is none."""
    state = _text(printer.get("trust"))
    if not state:
        return ""
    text = _TRUST_TEXTS.get(state, state)
    detail = _text(printer.get("trust_detail"))
    if state == "failed":
        text += f": {detail or 'see the journal'}; printing does not need it with most printers"
    return text


def build_view(data: Mapping[str, Any], time_zone: str) -> dict[str, object]:
    """Turn the status dictionary into what the template shows."""
    would_print, verdict = _verdict(data)
    decks = []
    for deck in _items(data.get("decks")):
        reason = _text(deck.get("reason"))
        decks.append(
            {
                "device": deck.get("device_number"),
                "title": _text(deck.get("title")),
                "artist": _text(deck.get("artist")),
                "playing": deck.get("playing") is True,
                "on_air": deck.get("on_air") is True,
                "master": deck.get("tempo_master") is True,
                "selected": deck.get("selected") is True,
                "reason": REASON_TEXTS.get(reason, reason or "No reason reported."),
            }
        )
    media = []
    for item in _items(data.get("media")):
        state = _text(item.get("state"))
        slot = item.get("slot")
        media.append(
            {
                "player": item.get("source_player"),
                "slot": SLOT_NAMES.get(slot, f"slot {slot}") if isinstance(slot, int) else "slot",
                "state": state,
                "state_text": MEDIA_STATE_TEXTS.get(state, state or "unknown"),
                "progress": format_read_progress(item) if state == "reading" else "",
                "error": _text(item.get("error")),
            }
        )
    players = [
        {
            "device": item.get("device_number"),
            "name": _text(item.get("name")) or "unknown model",
            "kind": "Mixer" if item.get("kind") == "mixer" else "Player",
            "address": _text(item.get("address")),
        }
        for item in _items(data.get("players"))
    ]
    printer = _mapping(data.get("printer"))
    last = _mapping(printer.get("last"))
    recent = [_print_row(item, time_zone) for item in _items(data.get("recent_prints"))]
    wifi = _mapping(data.get("wifi"))
    wifi_state = _text(wifi.get("state"))
    remaining = _number(wifi.get("access_point_remaining_s"))
    return {
        "has_data": bool(data),
        "clock_set": data.get("clock_set") is not False,
        "version": _text(data.get("version")),
        "uptime": format_duration(_number(data.get("uptime_s"))),
        "healthy": _flag(data.get("healthy_reported")),
        "would_print": would_print,
        "verdict": verdict,
        "mixer_present": _flag(data.get("mixer_present")),
        "media_paused": data.get("media_paused") is True,
        "decks": decks,
        "players": players,
        "presence": _presence(data),
        "media": media,
        "printer_backend": BACKEND_TEXTS.get(_text(printer.get("backend")), "unknown"),
        "printer_busy": printer.get("busy") is True,
        "printer_target": _text(printer.get("target")),
        "printer_reachability": _reachability(printer, time_zone),
        "printer_reachable": printer.get("reachable") is True,
        "printer_trust": _trust(printer),
        "printer_trust_failed": printer.get("trust") == "failed",
        "last_print": _print_row(last, time_zone) if last else None,
        "recent_prints": recent,
        "wifi_text": WIFI_TEXTS.get(wifi_state, wifi_state or "unknown"),
        "wifi_ssid": _text(wifi.get("access_point_ssid")),
        "wifi_remaining": format_duration(remaining) if remaining is not None else "",
    }


def _render_body() -> tuple[str, Mapping[str, Any]]:
    shared = services()
    data = shared.hooks.status()
    view = build_view(data, shared.load().system.time_zone)
    return render_template("_status_body.html", view=view), data


@status_page.get("/status")
def page() -> ResponseReturnValue:
    """Show what the device sees and why it would or would not print."""
    try:
        body, _ = _render_body()
    except HookError as error:
        body = render_template("_status_body.html", view=build_view({}, "UTC"))
        return Response(
            render_template(
                "status.html",
                body=body,
                refresh_ms=REFRESH_MS,
                noscript_s=NOSCRIPT_REFRESH_S,
                problem=str(error),
            ),
            status=503,
        )
    return Response(
        render_template(
            "status.html",
            body=body,
            refresh_ms=REFRESH_MS,
            noscript_s=NOSCRIPT_REFRESH_S,
            problem="",
        )
    )


@status_page.get("/status.json")
def data() -> ResponseReturnValue:
    """Return the status as JSON: ``status`` (raw) and ``html`` (the rendered page body)."""
    try:
        body, raw = _render_body()
    except HookError as error:
        return jsonify({"error": str(error)}), 503
    return jsonify({"status": raw, "html": body})
