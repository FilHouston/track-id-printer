# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the JSON-safe conversion of the service status."""

from __future__ import annotations

import json
from dataclasses import replace

from track_id_printer.selection import Reason
from track_id_printer.setup_ui.hooks import sample_status
from track_id_printer.status import (
    DeckStatus,
    MediaReadState,
    MediaStatus,
    PrinterStatus,
    ServiceStatus,
    WifiStatus,
    to_dict,
)


def minimal_status() -> ServiceStatus:
    return ServiceStatus(
        version="1.0",
        uptime_s=5.0,
        decks=(DeckStatus(1, Reason.BEFORE_WINDOW, False, True, True, False, None, None),),
        mixer_present=False,
        printable=False,
        cooldown_running=False,
        rate_limited=False,
        media=(MediaStatus(1, 3, MediaReadState.READING),),
        media_paused=True,
        printer=PrinterStatus("png", False, None),
        wifi=WifiStatus(enabled=False, state="disabled"),
        healthy_reported=False,
    )


def test_clock_set_defaults_to_true_and_is_in_the_dict() -> None:
    assert to_dict(minimal_status())["clock_set"] is True
    assert to_dict(replace(minimal_status(), clock_set=False))["clock_set"] is False


def test_to_dict_is_json_safe_and_keeps_the_structure() -> None:
    data = to_dict(minimal_status())
    assert json.loads(json.dumps(data)) == data
    assert data["decks"] == [
        {
            "device_number": 1,
            "reason": "before_window",
            "selected": False,
            "playing": True,
            "on_air": True,
            "tempo_master": False,
            "title": None,
            "artist": None,
        }
    ]
    assert data["media"][0]["state"] == "reading"
    assert data["printer"] == {
        "backend": "png",
        "busy": False,
        "last": None,
        "target": "",
        "checked": False,
        "reachable": None,
        "reachability_at": None,
        "reachability_detail": "",
        "ready": True,
        "trust": "",
        "trust_detail": "",
    }
    assert data["players"] == []
    assert data["recent_prints"] == []


def test_sample_status_has_every_key_of_the_service_status() -> None:
    sample = sample_status()
    assert set(sample) == set(to_dict(minimal_status()))
    assert json.loads(json.dumps(sample)) == sample
    printer = sample["printer"]
    assert isinstance(printer, dict)
    assert printer["last"]["at"].startswith("2026-01-02T22:41:05")
