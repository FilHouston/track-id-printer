# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for scenario parsing, the simulator and the ``simulate`` command."""

from __future__ import annotations

import copy
import queue
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from pdb_builder import SynthArtist, SynthTrack, build_export
from track_id_printer.__main__ import main
from track_id_printer.controller import PressOutcome
from track_id_printer.selection import Reason
from track_id_printer.simulation import (
    ScenarioError,
    Simulator,
    load_scenario,
    parse_scenario,
)

EXAMPLES = Path(__file__).resolve().parent.parent / "examples" / "scenarios"
START = datetime(2026, 12, 4, 23, 0)

NIGHT = "Night Drive (Extended Mix)"
SECOND = "Second Light"
GLASS = "Glass Hours"

# Expected titles per press for every example scenario (empty: nothing printed).
EXPECTED: dict[str, list[tuple[str, ...]]] = {
    "single-deck.toml": [(NIGHT,), (), (NIGHT,)],
    "transition.toml": [(NIGHT, SECOND), (SECOND,)],
    "mixed-out-master-with-mixer.toml": [(SECOND,)],
    "mixed-out-master-without-mixer.toml": [(SECOND,)],
    "track-just-started.toml": [(GLASS,)],
    "fresh-on-air-deck-with-mixer.toml": [(SECOND,)],
    "no-metadata.toml": [()],
    "tracklist.toml": [],
}


def run(path: Path, out: Path) -> Any:
    return Simulator(load_scenario(path), out, log=lambda _line: None, start=START).run()


def test_every_example_has_an_expectation() -> None:
    assert {p.name for p in EXAMPLES.glob("*.toml")} == set(EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_example_scenario(name: str, tmp_path: Path) -> None:
    result = run(EXAMPLES / name, tmp_path)
    assert [record.printed_titles for record in result.presses] == EXPECTED[name]
    printed = [record for record in (*result.presses, *result.tracklists) if record.result.printed]
    assert len(result.files) == len(printed)
    for path in result.files:
        assert path.parent == tmp_path
        assert path.suffix == ".png"
        assert path.stat().st_size > 0
    assert sorted(tmp_path.glob("*.png")) == sorted(result.files)


def test_tracklist_example(tmp_path: Path) -> None:
    result = run(EXAMPLES / "tracklist.toml", tmp_path)
    assert len(result.tracklists) == 1
    record = result.tracklists[0]
    assert record.at == 225.0
    assert record.result.outcome is PressOutcome.PRINTED
    assert record.printed_titles == (GLASS, SECOND, NIGHT)
    assert [entry.played_at for entry in record.result.entries] == [
        START + timedelta(seconds=151),
        START + timedelta(seconds=76),
        START + timedelta(seconds=1),
    ]
    assert record.line.startswith("t=  225.0s  tracklist: printed")
    assert result.presses == ()
    assert len(result.files) == 1
    assert result.files[0].suffix == ".png"


def test_double_press_with_the_feature_off_prints_nothing(tmp_path: Path) -> None:
    data = scenario_data()
    data["events"][-1] = {"at": 60.0, "type": "press_double"}
    result = Simulator(parse_scenario(data), tmp_path, log=lambda _l: None, start=START).run()
    assert [r.result.outcome for r in result.tracklists] == [PressOutcome.NOTHING_TO_PRINT]
    assert result.files == ()


def test_tracklist_settings_are_parsed_and_validated() -> None:
    data = scenario_data()
    assert not parse_scenario(data).settings.tracklist
    data["settings"] = {"tracklist": True, "tracklist_length": 5}
    settings = parse_scenario(data).settings
    assert (settings.tracklist, settings.tracklist_length) == (True, 5)
    for key, value in (("tracklist_length", 2), ("tracklist_length", 21), ("tracklist", "on")):
        data["settings"] = {key: value}
        with pytest.raises(ScenarioError) as excinfo:
            parse_scenario(data)
        assert excinfo.value.key == f"settings.{key}"


def test_press_double_takes_no_extra_keys() -> None:
    data = scenario_data()
    data["events"][-1] = {"at": 60.0, "type": "press_double", "deck": 1}
    with pytest.raises(ScenarioError) as excinfo:
        parse_scenario(data)
    assert excinfo.value.key == "events[2].deck"


def test_single_deck_cooldown_and_reasons(tmp_path: Path) -> None:
    result = run(EXAMPLES / "single-deck.toml", tmp_path)
    outcomes = [record.result.outcome for record in result.presses]
    assert outcomes == [PressOutcome.PRINTED, PressOutcome.COOLDOWN, PressOutcome.PRINTED]


@pytest.mark.parametrize(
    ("name", "press_index", "deck", "reason"),
    [
        ("transition.toml", 0, 1, Reason.SELECTED),
        ("transition.toml", 1, 1, Reason.NOT_ON_AIR),
        ("mixed-out-master-with-mixer.toml", 0, 1, Reason.NOT_ON_AIR),
        ("mixed-out-master-without-mixer.toml", 0, 1, Reason.AFTER_WINDOW),
        ("track-just-started.toml", 0, 1, Reason.SELECTED_FALLBACK),
        ("fresh-on-air-deck-with-mixer.toml", 0, 1, Reason.NOT_ON_AIR),
        ("fresh-on-air-deck-with-mixer.toml", 0, 2, Reason.SELECTED_FALLBACK),
        ("no-metadata.toml", 0, 1, Reason.METADATA_MISSING),
        ("no-metadata.toml", 0, 2, Reason.METADATA_MISSING),
    ],
)
def test_example_reasons(
    name: str, press_index: int, deck: int, reason: Reason, tmp_path: Path
) -> None:
    result = run(EXAMPLES / name, tmp_path)
    assert result.presses[press_index].result.selection.reasons[deck] is reason


def test_transition_marks_the_master(tmp_path: Path) -> None:
    result = run(EXAMPLES / "transition.toml", tmp_path)
    content = result.presses[0].result.content
    assert content is not None
    assert [(t.title, t.is_master) for t in content.tracks] == [(NIGHT, True), (SECOND, False)]
    assert content.printed_at == datetime(2026, 12, 4, 23, 2, 30)
    assert content.event_name == "Example Night"


def test_press_line_content(tmp_path: Path) -> None:
    lines: list[str] = []
    Simulator(
        load_scenario(EXAMPLES / "transition.toml"), tmp_path, log=lines.append, start=START
    ).run()
    assert len(lines) == 2
    assert lines[0].startswith("t=  150.0s  press: printed")
    assert f"{NIGHT} - Example Artist; {SECOND} - Another Artist" in lines[0]
    assert "deck 2: selected" in lines[0]
    assert "deck 1: not_on_air" in lines[1]


def test_no_beat_numbers_still_selects(tmp_path: Path) -> None:
    data = scenario_data()
    data["players"][0]["reports_beat_number"] = False
    result = Simulator(parse_scenario(data), tmp_path, log=lambda _l: None, start=START).run()
    assert [r.printed_titles for r in result.presses] == [("Title A",)]


def test_decks_not_on_air_are_ignored_with_mixer(tmp_path: Path) -> None:
    data = scenario_data()
    data["mixer"] = {"present": True}
    result = Simulator(parse_scenario(data), tmp_path, log=lambda _l: None, start=START).run()
    # No on_air event: with a mixer the deck is not audible, so nothing is printed.
    record = result.presses[0]
    assert record.result.selection.reasons[1] is Reason.NOT_ON_AIR
    assert record.printed_titles == ()


def test_track_that_ends_stops_the_deck(tmp_path: Path) -> None:
    data = scenario_data()
    data["events"][-1]["at"] = 500.0  # press after the 300 s track has ended
    result = Simulator(parse_scenario(data), tmp_path, log=lambda _l: None, start=START).run()
    assert result.presses[0].result.outcome is PressOutcome.NOTHING_TO_PRINT


def test_end_event_stops_the_run(tmp_path: Path) -> None:
    data = scenario_data()
    data["events"].append({"at": 60.0, "type": "end"})
    data["events"].append({"at": 70.0, "type": "press"})
    result = Simulator(parse_scenario(data), tmp_path, log=lambda _l: None, start=START).run()
    assert len(result.presses) == 1
    assert result.duration_s == 60.0


def test_interactive_mode_presses_on_keys(tmp_path: Path) -> None:
    data = scenario_data()
    data["events"] = [e for e in data["events"] if e["type"] != "press"]
    keys: queue.Queue[str | None] = queue.Queue()
    simulator = Simulator(parse_scenario(data), tmp_path, log=lambda _l: None, start=START)
    ticks = 0

    def fake_sleep(_seconds: float) -> None:
        nonlocal ticks
        ticks += 1
        if ticks == 5:
            keys.put("\n")  # processed after step 5 (simulated 1.0 s)
        if ticks == 10:
            keys.put("q\n")

    clock_value = 0.0

    def fake_clock() -> float:
        return clock_value

    result = simulator.run_interactive(keys, clock=fake_clock, sleep=fake_sleep)
    assert len(result.presses) == 1
    assert result.presses[0].at == pytest.approx(1.0)
    assert result.presses[0].printed_titles == ("Title A",)


def run_with_keys(
    tmp_path: Path, scheduled: dict[int, str], *, tracklist: bool = False
) -> tuple[list[str], list[Path]]:
    """Run interactively; ``scheduled`` maps the sleep tick at which a key is typed to the key."""
    data = scenario_data()
    data["events"] = [e for e in data["events"] if e["type"] != "press"]
    if tracklist:
        data["settings"] = {"tracklist": True}
    lines: list[str] = []
    keys: queue.Queue[str | None] = queue.Queue()
    simulator = Simulator(parse_scenario(data), tmp_path, log=lines.append, start=START)
    ticks = 0

    def fake_sleep(_seconds: float) -> None:
        nonlocal ticks
        ticks += 1
        if ticks in scheduled:
            keys.put(scheduled[ticks])

    result = simulator.run_interactive(keys, clock=lambda: 0.0, sleep=fake_sleep)
    return lines, list(result.files)


def test_interactive_long_press_prints_the_credentials_with_a_fake_access_point(
    tmp_path: Path,
) -> None:
    lines, files = run_with_keys(tmp_path, {5: "l\n", 10: "q\n"})
    assert len(lines) == 1
    assert "long press: credentials receipt" in lines[0]
    assert "track-id-printer-SIM1" in lines[0]
    (receipt,) = files
    with Image.open(receipt) as image:
        assert image.width == 384
        assert image.height > 50


def test_interactive_double_press_prints_the_tracklist_when_enabled(tmp_path: Path) -> None:
    lines, files = run_with_keys(tmp_path, {5: "d\n", 10: "q\n"}, tracklist=True)
    assert len(lines) == 1
    assert lines[0].split("tracklist:")[1].strip().startswith("nothing to print")
    assert files == []  # nothing has been played long enough yet


def test_interactive_keys_are_press_double_long_and_quit(tmp_path: Path) -> None:
    lines, _ = run_with_keys(tmp_path, {5: "\n", 6: "D\n", 7: "l\n", 8: "x\n", 20: "q\n"})
    kinds = [line.split("s  ", 1)[1].split(":")[0] for line in lines]
    assert kinds == ["press", "tracklist", "long press"]  # "x" is ignored


# --- Scenario parsing and validation ----------------------------------------------------


def scenario_data() -> dict[str, Any]:
    """A minimal valid scenario as decoded TOML; tests change one key at a time."""
    return copy.deepcopy(
        {
            "players": [{"device_number": 1, "ip": "169.254.10.1"}],
            "media": [
                {
                    "player": 1,
                    "slot": "usb",
                    "tracks": [
                        {
                            "id": 1,
                            "title": "Title A",
                            "artist": "Artist A",
                            "bpm": 128.0,
                            "duration_s": 300,
                        },
                    ],
                }
            ],
            "events": [
                {
                    "at": 0.0,
                    "type": "load",
                    "deck": 1,
                    "source_player": 1,
                    "slot": "usb",
                    "track_id": 1,
                },
                {"at": 1.0, "type": "play", "deck": 1},
                {"at": 60.0, "type": "press"},
            ],
        }
    )


def test_minimal_scenario_parses() -> None:
    scenario = parse_scenario(scenario_data())
    assert [p.device_number for p in scenario.players] == [1]
    assert not scenario.mixer_present
    assert scenario.settings.cooldown_s == 10.0
    assert scenario.players[0].reports_beat_number
    assert len(scenario.events) == 3


def test_settings_are_parsed() -> None:
    data = scenario_data()
    data["settings"] = {
        "max_tracks": 1,
        "min_percent": 20,
        "max_percent": 80,
        "cooldown_s": 3,
        "paper_width_mm": 80,
        "event_name": "Example Night",
        "qr_mode": "fixed",
        "qr_url": "https://www.example.org",
        "track_fields": ["bpm"],
    }
    settings = parse_scenario(data).settings
    assert settings.selection.max_tracks == 1
    assert (settings.selection.min_percent, settings.selection.max_percent) == (20.0, 80.0)
    assert settings.cooldown_s == 3.0
    assert settings.layout.paper_width_dots == 576
    assert settings.event_name == "Example Night"
    assert settings.layout.qr_url == "https://www.example.org"


def test_mixer_table() -> None:
    data = scenario_data()
    data["mixer"] = {"present": True}
    assert parse_scenario(data).mixer_present
    data["mixer"] = {"present": False}
    assert not parse_scenario(data).mixer_present


def set_key(data: dict[str, Any], path: str, value: Any) -> None:
    *parents, last = path.split(".")
    node: Any = data
    for part in parents:
        node = node[int(part)] if isinstance(node, list) else node.setdefault(part, {})
    if isinstance(node, list):
        node[int(last)] = value
    else:
        node[last] = value


def drop_key(data: dict[str, Any], path: str) -> None:
    *parents, last = path.split(".")
    node: Any = data
    for part in parents:
        node = node[int(part)] if isinstance(node, list) else node[part]
    del node[last]


INVALID: list[tuple[str, str, Any]] = [
    # (path to change, expected key in the error, new value; "<drop>" removes the key)
    ("players.0.device_number", "players[0].device_number", 0),
    ("players.0.device_number", "players[0].device_number", 33),
    ("players.0.device_number", "players[0].device_number", "one"),
    ("players.0.device_number", "players[0].device_number", True),
    ("players.0.ip", "players[0].ip", "not-an-ip"),
    ("players.0.ip", "players[0].ip", 5),
    ("players.0.reports_beat_number", "players[0].reports_beat_number", "yes"),
    ("players.0.color", "players[0].color", "red"),
    ("players", "players", []),
    ("settings.max_tracks", "settings.max_tracks", 3),
    ("settings.max_tracks", "settings.max_tracks", "2"),
    ("settings.min_percent", "settings", 95),
    ("settings.cooldown_s", "settings.cooldown_s", -1),
    ("settings.cooldown_s", "settings.cooldown_s", 500),
    ("settings.paper_width_mm", "settings.paper_width_mm", 60),
    ("settings.qr_mode", "settings.qr_mode", "always"),
    ("settings.track_fields", "settings.track_fields", ["color"]),
    ("settings.track_fields", "settings.track_fields", "bpm"),
    ("settings.header_text", "settings.header_text", 5),
    ("settings.unknown", "settings.unknown", 1),
    ("mixer.present", "mixer.present", "yes"),
    ("media.0.player", "media[0].player", 9),
    ("media.0.slot", "media[0].slot", "cd"),
    ("media.0.pdb", "media[0]", "export.pdb"),
    ("media.0.tracks", "media[0].tracks", "none"),
    ("media.0.tracks.0.id", "media[0].tracks[0].id", 0),
    ("media.0.tracks.0.id", "media[0].tracks[0].id", "x"),
    ("media.0.tracks.0.title", "media[0].tracks[0].title", ""),
    ("media.0.tracks.0.artist", "media[0].tracks[0].artist", 3),
    ("media.0.tracks.0.bpm", "media[0].tracks[0].bpm", -5),
    ("media.0.tracks.0.duration_s", "media[0].tracks[0].duration_s", 0),
    ("media.0.tracks.0.duration_s", "media[0].tracks[0].duration_s", 12.5),
    ("media.0.tracks.0.year", "media[0].tracks[0].year", 2020),
    ("events.0.at", "events[0].at", -1.0),
    ("events.0.at", "events[0].at", "soon"),
    ("events.0.at", "events[1].at", 5.0),
    ("events.0.type", "events[0].type", "stop"),
    ("events.0.deck", "events[0].deck", 7),
    ("events.0.source_player", "events[0].source_player", 7),
    ("events.0.slot", "events[0].slot", "cd"),
    ("events.0.track_id", "events[0].track_id", "1"),
    ("events.0.extra", "events[0].extra", 1),
    ("events.2.extra", "events[2].extra", 1),
]


@pytest.mark.parametrize(("path", "key", "value"), INVALID)
def test_invalid_scenario_names_the_key(path: str, key: str, value: Any) -> None:
    data = scenario_data()
    set_key(data, path, value)
    with pytest.raises(ScenarioError) as excinfo:
        parse_scenario(data)
    assert excinfo.value.key == key
    assert str(excinfo.value).startswith(f"{key}: ")


@pytest.mark.parametrize(
    ("path", "key"),
    [
        ("players.0.device_number", "players[0].device_number"),
        ("players.0.ip", "players[0].ip"),
        ("media.0.player", "media[0].player"),
        ("media.0.slot", "media[0].slot"),
        ("media.0.tracks.0.id", "media[0].tracks[0].id"),
        ("media.0.tracks.0.title", "media[0].tracks[0].title"),
        ("media.0.tracks.0.artist", "media[0].tracks[0].artist"),
        ("media.0.tracks.0.duration_s", "media[0].tracks[0].duration_s"),
        ("events.0.at", "events[0].at"),
        ("events.0.type", "events[0].type"),
        ("events.0.deck", "events[0].deck"),
        ("events.0.source_player", "events[0].source_player"),
        ("events.0.slot", "events[0].slot"),
        ("events.0.track_id", "events[0].track_id"),
    ],
)
def test_missing_required_key(path: str, key: str) -> None:
    data = scenario_data()
    drop_key(data, path)
    with pytest.raises(ScenarioError) as excinfo:
        parse_scenario(data)
    assert excinfo.value.key == key


def test_unknown_top_level_key() -> None:
    data = scenario_data()
    data["player"] = []
    with pytest.raises(ScenarioError) as excinfo:
        parse_scenario(data)
    assert excinfo.value.key == "player"


def test_duplicate_players_and_tracks() -> None:
    data = scenario_data()
    data["players"].append({"device_number": 1, "ip": "169.254.10.9"})
    with pytest.raises(ScenarioError, match="unique"):
        parse_scenario(data)
    data = scenario_data()
    data["media"][0]["tracks"].append(copy.deepcopy(data["media"][0]["tracks"][0]))
    with pytest.raises(ScenarioError, match="duplicate"):
        parse_scenario(data)


def test_events_must_be_sorted() -> None:
    data = scenario_data()
    data["events"][2]["at"] = 0.5
    with pytest.raises(ScenarioError) as excinfo:
        parse_scenario(data)
    assert excinfo.value.key == "events[2].at"


def test_play_before_load_is_rejected() -> None:
    data = scenario_data()
    del data["events"][0]
    with pytest.raises(ScenarioError) as excinfo:
        parse_scenario(data)
    assert excinfo.value.key == "events[0].deck"


def test_medium_needs_exactly_one_source() -> None:
    data = scenario_data()
    del data["media"][0]["tracks"]
    with pytest.raises(ScenarioError) as excinfo:
        parse_scenario(data)
    assert excinfo.value.key == "media[0]"


def test_pdb_medium_is_relative_to_the_scenario(tmp_path: Path) -> None:
    built = build_export(
        [SynthTrack(7, "Synthetic Title", artist_id=1, duration_s=240, bpm_x100=12800)],
        [SynthArtist(1, "Synthetic Artist")],
    )
    (tmp_path / "export.pdb").write_bytes(built.data)
    path = tmp_path / "scenario.toml"
    path.write_text(
        """
[[players]]
device_number = 1
ip = "169.254.10.1"

[[media]]
player = 1
slot = "sd"
pdb = "export.pdb"

[[events]]
at = 0.0
type = "load"
deck = 1
source_player = 1
slot = "sd"
track_id = 7

[[events]]
at = 0.0
type = "play"
deck = 1

[[events]]
at = 60.0
type = "press"
""",
        encoding="utf-8",
    )
    result = run(path, tmp_path / "out")
    assert [r.printed_titles for r in result.presses] == [("Synthetic Title",)]


def test_pdb_errors_name_the_key(tmp_path: Path) -> None:
    (tmp_path / "bad.pdb").write_bytes(b"not a database")
    for name in ("bad.pdb", "missing.pdb"):
        data = scenario_data()
        del data["media"][0]["tracks"]
        data["media"][0]["pdb"] = name
        with pytest.raises(ScenarioError) as excinfo:
            parse_scenario(data, base_dir=tmp_path)
        assert excinfo.value.key == "media[0].pdb"


def test_load_scenario_reports_file_problems(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match="cannot read"):
        load_scenario(tmp_path / "missing.toml")
    broken = tmp_path / "broken.toml"
    broken.write_text("players = [", encoding="utf-8")
    with pytest.raises(ScenarioError, match="invalid TOML"):
        load_scenario(broken)


# --- Command line -------------------------------------------------------------------------


def test_cli_simulate_writes_receipts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "receipts"
    assert main(["simulate", str(EXAMPLES / "transition.toml"), "--out", str(out)]) == 0
    assert len(list(out.glob("receipt-*.png"))) == 2
    stdout = capsys.readouterr().out
    assert "press: printed" in stdout
    assert "2 receipt(s) written" in stdout


def test_cli_simulate_without_print_creates_nothing(tmp_path: Path) -> None:
    out = tmp_path / "receipts"
    assert main(["simulate", str(EXAMPLES / "no-metadata.toml"), "--out", str(out)]) == 0
    assert not out.exists()


def test_cli_scenario_error_exits_with_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    scenario = tmp_path / "bad.toml"
    scenario.write_text('[[players]]\ndevice_number = 99\nip = "169.254.0.1"\n', encoding="utf-8")
    assert main(["simulate", str(scenario), "--out", str(tmp_path / "out")]) == 2
    captured = capsys.readouterr()
    assert "players[0].device_number" in captured.err
    assert captured.out == ""


def test_cli_missing_file_exits_with_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["simulate", str(tmp_path / "nope.toml")]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_cli_requires_a_scenario() -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["simulate"])
    assert excinfo.value.code == 2
