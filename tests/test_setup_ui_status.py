# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the status page and its JSON feed, with simulated deck states."""

# ruff: noqa: S106

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from setup_ui_helpers import Env, make_env, make_logged_in
from track_id_printer.selection import Reason
from track_id_printer.setup_ui import SESSION_TIMEOUT_S, HookError
from track_id_printer.setup_ui.hooks import sample_status
from track_id_printer.setup_ui.views_status import (
    REASON_TEXTS,
    build_view,
    format_duration,
    format_time,
)
from track_id_printer.status import (
    AnnouncerStatus,
    DeckStatus,
    MediaReadState,
    MediaStatus,
    PlayerStatus,
    PrinterStatus,
    PrintStatus,
    ServiceStatus,
    WifiStatus,
    to_dict,
)


def html_of(response) -> str:  # type: ignore[no-untyped-def]
    return str(response.get_data(as_text=True))


def deck(number: int, reason: Reason, **changes: object) -> DeckStatus:
    base = DeckStatus(
        device_number=number,
        reason=reason,
        selected=reason in (Reason.SELECTED, Reason.SELECTED_FALLBACK),
        playing=True,
        on_air=True,
        tempo_master=False,
        title=f"Sample Title {number}",
        artist=f"Example Artist {number}",
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def status_with(*decks: DeckStatus, **changes: object) -> dict[str, object]:
    base = ServiceStatus(
        version="9.9.9",
        uptime_s=93784.0,
        decks=decks,
        mixer_present=True,
        printable=any(d.selected for d in decks),
        cooldown_running=False,
        rate_limited=False,
        media=(MediaStatus(1, 3, MediaReadState.READING),),
        media_paused=False,
        printer=PrinterStatus("png", False, None),
        wifi=WifiStatus(enabled=True, state="client_connected"),
        healthy_reported=True,
    )
    result: dict[str, object] = to_dict(replace(base, **changes))  # type: ignore[arg-type]
    return result


def env_with(tmp_path: Path, data: dict[str, object]) -> Env:
    env = make_logged_in(tmp_path)
    env.hooks._status = data  # the page reads whatever the hooks return
    return env


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/status", "/status.json"])
def test_status_routes_need_a_login(tmp_path: Path, path: str) -> None:
    env = make_env(tmp_path)
    response = env.client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert b"Sample Title" not in response.data


def test_status_routes_are_read_only(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    for path in ("/status", "/status.json"):
        assert env.client.post(path, data={}).status_code in (403, 405)
    token = env.token("/status")
    for path in ("/status", "/status.json"):
        assert env.client.post(path, data={"csrf_token": token}).status_code == 405


def test_polling_does_not_keep_the_session_alive(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    for _ in range(10):
        env.clock.advance(SESSION_TIMEOUT_S / 8)
        response = env.client.get("/status.json")
        if response.status_code == 302:
            break
    else:
        pytest.fail("the session should have ended although the page kept polling")
    assert response.headers["Location"].endswith("/login")
    # A request of a person still extends it.
    other = make_logged_in(tmp_path / "second")
    for _ in range(10):
        other.clock.advance(SESSION_TIMEOUT_S / 2)
        assert other.client.get("/status").status_code == 200


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------


def test_page_shows_the_sample_status(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    page = html_of(env.client.get("/status"))
    for text in (
        "A press would print now.",
        "CDJ-900NXS",
        "DJM-900NXS2",
        "169.254.8.11",
        "Mixer",
        "USB drive",
        "export.pdb read, track data available",
        "export.pdb not found",
        "SD card",
        "Sample Title One",
        "Example Artist Two",
        "tempo master",
        "3 h 25 min",
        "Bluetooth printer: 02:00:00:00:00:01, channel 1",
        "reachable (checked 2026-01-02 22:43:20)",
        "2026-01-02 22:41:05",
        "paper out",
        "Access point open: track-id-printer-a1b2",
        "closes in 12 min 14 s",
        "Service healthy",
        "This device takes part in the DJ network as number 7.",
        "169.254.8.30",
    ):
        assert text in page, text
    assert 'aria-current="page">Status</a>' in page


def test_page_works_without_javascript_and_is_csp_compatible(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.client.get("/status")
    page = html_of(response)
    assert '<noscript><meta http-equiv="refresh" content="5"></noscript>' in page
    assert 'data-status-url="/status.json"' in page
    assert 'data-refresh-ms="2000"' in page
    assert "<style" not in page
    assert " style=" not in page
    assert "https://" not in page
    scripts = [line for line in page.splitlines() if "<script" in line]
    assert all('src="/static/app.js"' in line for line in scripts)
    policy = response.headers["Content-Security-Policy"]
    assert "script-src" not in policy
    assert policy.startswith("default-src 'self'")
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("reason", list(Reason))
def test_every_selection_reason_has_a_text_on_the_page(tmp_path: Path, reason: Reason) -> None:
    env = env_with(tmp_path, status_with(deck(1, reason)))
    page = html_of(env.client.get("/status"))
    assert REASON_TEXTS[reason.value] in page
    assert reason.value not in page.replace("selected_fallback", "")  # no raw codes shown


def test_reason_texts_cover_all_reasons() -> None:
    assert set(REASON_TEXTS) == {reason.value for reason in Reason}


def test_simulated_deck_states_with_a_mixer(tmp_path: Path) -> None:
    data = status_with(
        deck(1, Reason.SELECTED, tempo_master=True),
        deck(2, Reason.NOT_ON_AIR, on_air=False),
        deck(3, Reason.BEFORE_WINDOW),
        deck(4, Reason.NOT_PLAYING, playing=False, title=None, artist=None),
    )
    env = env_with(tmp_path, data)
    page = html_of(env.client.get("/status"))
    assert "A press would print now." in page
    assert "the mixer has this channel off air" in page
    assert "too early in the track" in page
    assert "the deck is not playing" in page
    assert "not known" in page  # deck 4 has no metadata yet


def test_nothing_qualifies(tmp_path: Path) -> None:
    env = env_with(tmp_path, status_with(deck(1, Reason.METADATA_MISSING, title=None)))
    page = html_of(env.client.get("/status"))
    assert "A press would print nothing: no deck qualifies" in page
    assert "title, artist or duration is not known yet" in page


def test_a_lost_clock_is_a_warning_with_a_link_to_the_system_page(tmp_path: Path) -> None:
    lost = status_with(deck(1, Reason.SELECTED), clock_set=False)
    page = html_of(env_with(tmp_path, lost).client.get("/status"))
    assert "Clock not set: the real-time clock lost the time (check its coin cell)." in page
    assert 'href="/system"' in page


def test_a_known_clock_shows_no_warning(tmp_path: Path) -> None:
    page = html_of(env_with(tmp_path, status_with(deck(1, Reason.SELECTED))).client.get("/status"))
    assert "Clock not set" not in page


def test_cooldown_and_rate_limit_explain_why_a_press_prints_nothing(tmp_path: Path) -> None:
    both = status_with(deck(1, Reason.SELECTED), cooldown_running=True, rate_limited=True)
    page = html_of(env_with(tmp_path, both).client.get("/status"))
    assert "the cooldown after the last print is running" in page
    assert "the receipt rate limit is reached" in page
    assert "A press would print now." not in page


def test_no_decks_players_or_media(tmp_path: Path) -> None:
    data = status_with(media=(), mixer_present=False)
    page = html_of(env_with(tmp_path, data).client.get("/status"))
    assert "No deck is sending status" in page
    assert "No players or mixers detected" in page
    assert "No medium with track data yet" in page


def test_media_states_and_pause(tmp_path: Path) -> None:
    media = (
        MediaStatus(1, 3, MediaReadState.READING),
        MediaStatus(2, 2, MediaReadState.READY),
        MediaStatus(3, 3, MediaReadState.FAILED, error="connection refused"),
    )
    page = html_of(
        env_with(tmp_path, status_with(media=media, media_paused=True)).client.get("/status")
    )
    assert "export.pdb found, reading" in page
    assert "export.pdb read, track data available" in page
    assert "trying again" in page
    assert "connection refused" in page
    assert "Reading is paused while a deck loads a track." in page


def test_read_progress_of_a_medium(tmp_path: Path) -> None:
    media = (
        MediaStatus(1, 3, MediaReadState.READING, bytes_read=3 * 1024 * 1024, total_bytes=12 << 20),
        MediaStatus(2, 3, MediaReadState.READING, bytes_read=0),
        MediaStatus(3, 2, MediaReadState.READY),
    )
    page = html_of(env_with(tmp_path, status_with(media=media)).client.get("/status"))
    assert "3.0 MiB of 12.0 MiB read (25 %)" in page
    assert "0 KiB read" in page
    rows = build_view(status_with(media=media), "UTC")["media"]
    assert [row["progress"] for row in rows] == [  # type: ignore[attr-defined]
        "3.0 MiB of 12.0 MiB read (25 %)",
        "0 KiB read",
        "",
    ]


def test_read_progress_copes_with_odd_data() -> None:
    odd = [
        {"state": "reading", "bytes_read": "x", "total_bytes": 10},
        {"state": "reading", "bytes_read": 5000, "total_bytes": 0},
        {"state": "reading", "bytes_read": 900, "total_bytes": 100},
        {"state": "failed", "bytes_read": 10, "total_bytes": 100},
    ]
    rows = build_view({"media": odd}, "UTC")["media"]
    assert [row["progress"] for row in rows] == [  # type: ignore[attr-defined]
        "",
        "5 KiB read",
        "1 KiB of 0 KiB read (100 %)",
        "",
    ]


def test_printer_and_wifi_texts(tmp_path: Path) -> None:
    last = PrintStatus(ok=False, at=datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC), detail="timeout")
    data = status_with(
        printer=PrinterStatus("serial", True, last),
        wifi=WifiStatus(enabled=True, state="access_point_expired"),
        players=(PlayerStatus(2, "Player <b>X</b>", "player", "169.254.1.2"),),
    )
    page = html_of(env_with(tmp_path, data).client.get("/status"))
    assert "Serial printer, printing now" in page
    assert "failed at 2026-05-06 07:08:09 (timeout)" in page
    assert "Wi-Fi stays off until the next power-up" in page
    assert "Player &lt;b&gt;X&lt;/b&gt;" in page


@pytest.mark.parametrize(
    ("state", "number", "text"),
    [
        ("waiting", None, "This device is waiting for players"),
        ("observing", None, "watching which numbers are in use"),
        ("claiming", 9, "This device is taking number 9 on the DJ network."),
        ("announcing", 12, "This device takes part in the DJ network as number 12."),
        ("silent", None, "every number from 7 to 15 is in use by other devices"),
        ("error", None, "could not send on the DJ network and tries again shortly"),
    ],
)
def test_the_device_itself_on_the_dj_network(
    tmp_path: Path, state: str, number: int | None, text: str
) -> None:
    data = status_with(announcer=AnnouncerStatus(state, number, "169.254.3.4"))
    page = html_of(env_with(tmp_path, data).client.get("/status"))
    assert text in page
    assert "Address: 169.254.3.4." in page


def test_collisions_and_errors_of_the_device_are_explained(tmp_path: Path) -> None:
    announcer = AnnouncerStatus(
        "observing",
        None,
        None,
        collisions=2,
        last_collision_number=7,
        last_error="sending failed: <boom>",
    )
    page = html_of(env_with(tmp_path, status_with(announcer=announcer)).client.get("/status"))
    assert "used this device&#39;s number 2 time(s) since the start, last number 7" in page
    assert "went silent and chose again" in page
    assert "sending failed: &lt;boom&gt;" in page
    assert "Address:" not in page


def test_a_device_without_interface_says_it_does_not_take_part(tmp_path: Path) -> None:
    page = html_of(env_with(tmp_path, status_with(announcer=None)).client.get("/status"))
    assert "does not take part in the DJ network (no Ethernet interface" in page


def test_build_view_presence_copes_with_odd_data() -> None:
    assert build_view({"version": "1"}, "UTC")["presence"] is None
    odd = build_view({"announcer": {"state": "nonsense", "device_number": "x"}}, "UTC")
    presence = odd["presence"]
    assert isinstance(presence, dict)
    assert presence["text"] == "nonsense"
    claiming = build_view({"announcer": {"state": "claiming", "collisions": True}}, "UTC")
    presence = claiming["presence"]
    assert isinstance(presence, dict)
    assert "number ?" in presence["text"]
    assert presence["collisions"] == ""


def test_an_unreachable_printer_is_a_hint_and_a_press_still_tries(tmp_path: Path) -> None:
    printer = PrinterStatus(
        "bluetooth",
        False,
        None,
        target="02:00:00:00:00:01, channel 1",
        checked=True,
        reachable=False,
        reachability_at=datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC),
        reachability_detail="TimeoutError: timed out",
        ready=False,
    )
    data = status_with(deck(1, Reason.SELECTED), printer=printer)
    page = html_of(env_with(tmp_path, data).client.get("/status"))
    assert "A press would print now." in page
    assert "The printer was not reachable at the last check; a press will still try." in page
    assert "prints nothing right now" not in page
    assert "not reachable (checked 2026-05-06 07:08:09): TimeoutError: timed out" in page


def test_a_printer_not_checked_yet(tmp_path: Path) -> None:
    printer = PrinterStatus("bluetooth", False, None, checked=True, ready=False)
    data = status_with(deck(1, Reason.SELECTED), printer=printer)
    page = html_of(env_with(tmp_path, data).client.get("/status"))
    assert "The printer has not been reached yet; a press will still try." in page
    assert "not checked yet" in page


@pytest.mark.parametrize(
    ("trust", "detail", "text"),
    [
        ("pending", "", "not renewed yet"),
        (
            "waiting",
            "the Bluetooth controller is not powered on",
            "waiting for the Bluetooth controller",
        ),
        ("trusted", "", "trusted since the last start"),
        (
            "failed",
            "the printer did not show up in a Bluetooth search",
            "renewal failed: the printer did not show up in a Bluetooth search; "
            "printing does not need it with most printers",
        ),
    ],
)
def test_the_renewal_of_the_bluetooth_trust_is_shown(
    tmp_path: Path, trust: str, detail: str, text: str
) -> None:
    printer = PrinterStatus(
        "bluetooth", False, None, checked=True, reachable=True, trust=trust, trust_detail=detail
    )
    data = status_with(deck(1, Reason.SELECTED), printer=printer)
    page = html_of(env_with(tmp_path, data).client.get("/status"))
    assert "Bluetooth trust" in page
    assert text in page
    assert ('class="error">renewal failed' in page) is (trust == "failed")


def test_png_files_show_no_reachability(tmp_path: Path) -> None:
    page = html_of(env_with(tmp_path, status_with(deck(1, Reason.SELECTED))).client.get("/status"))
    assert "PNG files (simulation)" in page
    assert "Reachable" not in page
    assert "Bluetooth trust" not in page
    assert "A press would print now." in page


def test_times_are_shown_in_the_configured_time_zone(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.post("/system/time-zone", {"time_zone": "Europe/Berlin"}, token_from="/system")
    page = html_of(env.client.get("/status"))
    assert "2026-01-02 23:41:05" in page  # sample is 22:41:05 UTC


def test_titles_are_escaped(tmp_path: Path) -> None:
    data = status_with(
        deck(1, Reason.SELECTED, title="<script>alert(1)</script>", artist="<i>x</i>")
    )
    env = env_with(tmp_path, data)
    page = html_of(env.client.get("/status"))
    assert "<script>alert" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    body = json.loads(env.client.get("/status.json").data)["html"]
    assert "<script>alert" not in body


def test_page_copes_with_missing_or_odd_data(tmp_path: Path) -> None:
    odd: list[dict[str, object]] = [
        {},
        {"decks": "nope", "printer": 5, "wifi": None},
        {"version": "1"},
    ]
    for number, data in enumerate(odd):
        env = env_with(tmp_path / str(number), data)
        assert env.client.get("/status").status_code == 200
        assert env.client.get("/status.json").status_code == 200
    empty = html_of(env_with(tmp_path / "empty", {}).client.get("/status"))
    assert "has not reported a status yet" in empty


def test_hook_error_gives_a_503_page_and_json(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)

    def broken() -> dict[str, object]:
        raise HookError("service is starting")

    env.hooks.status = broken  # type: ignore[method-assign]
    page = env.client.get("/status")
    assert page.status_code == 503
    assert "service is starting" in html_of(page)
    feed = env.client.get("/status.json")
    assert feed.status_code == 503
    assert feed.get_json() == {"error": "service is starting"}


# ---------------------------------------------------------------------------
# JSON feed
# ---------------------------------------------------------------------------


def test_json_feed_has_the_raw_status_and_the_rendered_body(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.client.get("/status.json")
    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert response.headers["Cache-Control"] == "no-store"
    payload = response.get_json()
    assert set(payload) == {"status", "html"}
    assert payload["status"] == sample_status()
    assert payload["status"]["decks"][1]["reason"] == "not_on_air"
    assert "A press would print now." in payload["html"]
    assert "<html" not in payload["html"]


def test_json_feed_follows_the_hooks(tmp_path: Path) -> None:
    env = env_with(tmp_path, status_with(deck(1, Reason.AFTER_WINDOW)))
    first = env.client.get("/status.json").get_json()
    assert "too late in the track" in first["html"]
    env.hooks._status = status_with(deck(1, Reason.SELECTED))
    second = env.client.get("/status.json").get_json()
    assert "A press would print now." in second["html"]
    assert second["status"]["decks"][0]["selected"] is True


def test_polling_does_not_note_activity(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.client.get("/status.json")
    env.client.get("/status")
    assert "note_activity" not in env.hooks.calls


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (None, "unknown"),
        (-1, "unknown"),
        (0, "0 s"),
        (59.9, "59 s"),
        (61, "1 min 1 s"),
        (3600, "1 h"),
        (3 * 3600 + 25 * 60 + 7, "3 h 25 min"),
        (93784, "1 d 2 h"),
    ],
)
def test_format_duration(seconds: float | None, text: str) -> None:
    assert format_duration(seconds) == text


def test_format_time_converts_aware_times_only() -> None:
    assert format_time("2026-01-02T22:41:05+00:00", "Europe/Berlin") == "2026-01-02 23:41:05"
    assert format_time("2026-01-02T22:41:05", "Europe/Berlin") == "2026-01-02 22:41:05"
    assert format_time("2026-01-02T22:41:05+00:00", "Not/AZone") == "2026-01-02 22:41:05"
    assert format_time("garbage", "UTC") == "garbage"
    assert format_time(None, "UTC") == "unknown"


def test_build_view_of_the_sample() -> None:
    view = build_view(sample_status(), "UTC")
    assert view["would_print"] is True
    assert view["healthy"] is True
    players = view["players"]
    assert isinstance(players, list)
    assert [p["kind"] for p in players] == ["Player", "Player", "Mixer"]
