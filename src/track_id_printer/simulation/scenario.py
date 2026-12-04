# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scenario files for the simulation: parsing and validation.

A scenario is a TOML file that describes players, an optional mixer, the media
with their track databases and a timeline of events (see
``examples/scenarios/README.md``). :func:`parse_scenario` validates a decoded
TOML document and raises :class:`ScenarioError` naming the offending key.
"""

from __future__ import annotations

import ipaddress
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from track_id_printer.controller import DEFAULT_TRACKLIST_LENGTH
from track_id_printer.library.pdb import ExportDatabase, PdbFormatError, TrackInfo, parse_export
from track_id_printer.prodj.packets import MIXER_DEVICE_NUMBER_MIN, TrackSlot
from track_id_printer.selection import SelectionSettings
from track_id_printer.ticket import (
    MAX_TRACKLIST_LENGTH,
    MIN_TRACKLIST_LENGTH,
    PAPER_58MM_DOTS,
    PAPER_80MM_DOTS,
    QrMode,
    ReceiptLayout,
    TrackField,
)

DEFAULT_COOLDOWN_S: Final = 10.0
_PAPER_DOTS: Final = {58: PAPER_58MM_DOTS, 80: PAPER_80MM_DOTS}
_SLOTS: Final = {"usb": TrackSlot.USB, "sd": TrackSlot.SD}
_MAX_COOLDOWN_S: Final = 120.0
_MAX_PDB_BYTES: Final = 64 * 1024 * 1024


class ScenarioError(ValueError):
    """The scenario is invalid; ``key`` names the offending key or file."""

    def __init__(self, key: str, message: str) -> None:
        """Remember the key and build a message that starts with it."""
        super().__init__(f"{key}: {message}")
        self.key = key


@dataclass(frozen=True, slots=True)
class ScenarioSettings:
    """Behaviour and receipt appearance used by the simulated device."""

    selection: SelectionSettings = field(default_factory=SelectionSettings)
    cooldown_s: float = DEFAULT_COOLDOWN_S
    layout: ReceiptLayout = field(default_factory=ReceiptLayout)
    event_name: str = ""
    tracklist: bool = False
    """Whether the double press prints the tracklist receipt."""
    tracklist_length: int = DEFAULT_TRACKLIST_LENGTH


@dataclass(frozen=True, slots=True)
class PlayerSpec:
    """A simulated player."""

    device_number: int
    ip: ipaddress.IPv4Address
    reports_beat_number: bool = True


@dataclass(frozen=True, slots=True)
class MediumSpec:
    """A medium in a player with the database that describes its tracks."""

    player: int
    slot: int
    database: ExportDatabase


@dataclass(frozen=True, slots=True)
class LoadEvent:
    """A deck loads a track from a medium."""

    at: float
    deck: int
    source_player: int
    slot: int
    track_id: int


@dataclass(frozen=True, slots=True)
class PlayEvent:
    """A deck starts playing."""

    at: float
    deck: int


@dataclass(frozen=True, slots=True)
class PauseEvent:
    """A deck pauses."""

    at: float
    deck: int


@dataclass(frozen=True, slots=True)
class OnAirEvent:
    """The mixer puts a deck on air or takes it off air."""

    at: float
    deck: int
    value: bool


@dataclass(frozen=True, slots=True)
class MasterEvent:
    """A deck becomes tempo master."""

    at: float
    deck: int


@dataclass(frozen=True, slots=True)
class PressEvent:
    """The button is pressed."""

    at: float


@dataclass(frozen=True, slots=True)
class DoublePressEvent:
    """The button is pressed twice: the tracklist receipt."""

    at: float


@dataclass(frozen=True, slots=True)
class EndEvent:
    """The simulation ends."""

    at: float


Event = (
    LoadEvent
    | PlayEvent
    | PauseEvent
    | OnAirEvent
    | MasterEvent
    | PressEvent
    | DoublePressEvent
    | EndEvent
)


@dataclass(frozen=True, slots=True)
class Scenario:
    """A validated scenario."""

    settings: ScenarioSettings
    players: tuple[PlayerSpec, ...]
    mixer_present: bool
    media: tuple[MediumSpec, ...]
    events: tuple[Event, ...]
    """Sorted by time."""


def load_scenario(path: Path) -> Scenario:
    """Read and validate a scenario file; ``pdb`` paths are relative to the file."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ScenarioError(str(path), f"cannot read file ({error.strerror or error})") from error
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ScenarioError(str(path), f"invalid TOML ({error})") from error
    return parse_scenario(data, base_dir=path.parent)


def parse_scenario(data: Mapping[str, Any], *, base_dir: Path | None = None) -> Scenario:
    """Validate a decoded TOML document.

    Raises:
        ScenarioError: a key is missing, has the wrong type or an invalid value.

    """
    _only_keys(data, {"settings", "players", "mixer", "media", "events"}, "scenario")
    settings = _parse_settings(_optional_table(data, "settings"))
    players = tuple(
        _parse_player(item, f"players[{index}]")
        for index, item in enumerate(_table_array(data, "players"))
    )
    if not players:
        raise ScenarioError("players", "at least one player is required")
    numbers = [player.device_number for player in players]
    if len(set(numbers)) != len(numbers):
        raise ScenarioError("players", "device numbers must be unique")
    mixer = _optional_table(data, "mixer")
    _only_keys(mixer, {"present"}, "mixer")
    mixer_present = _bool(mixer, "present", "mixer", default=True) if mixer else False
    media = tuple(
        _parse_medium(item, f"media[{index}]", set(numbers), base_dir)
        for index, item in enumerate(_table_array(data, "media"))
    )
    events = _parse_events(_table_array(data, "events"), set(numbers))
    return Scenario(settings, players, mixer_present, media, events)


# -- settings


def _parse_settings(table: Mapping[str, Any]) -> ScenarioSettings:
    path = "settings"
    _only_keys(
        table,
        {
            "max_tracks",
            "min_percent",
            "max_percent",
            "cooldown_s",
            "paper_width_mm",
            "header_text",
            "footer_text",
            "event_name",
            "qr_mode",
            "qr_url",
            "track_fields",
            "tracklist",
            "tracklist_length",
        },
        path,
    )
    defaults = SelectionSettings()
    max_tracks = _int(table, "max_tracks", path, default=defaults.max_tracks)
    if not 1 <= max_tracks <= 2:
        raise ScenarioError(f"{path}.max_tracks", "must be 1 or 2")
    min_percent = _number(table, "min_percent", path, default=defaults.min_percent)
    max_percent = _number(table, "max_percent", path, default=defaults.max_percent)
    if not 0 <= min_percent < max_percent <= 100:
        raise ScenarioError(path, "min_percent and max_percent must satisfy 0 <= min < max <= 100")
    cooldown_s = _number(table, "cooldown_s", path, default=DEFAULT_COOLDOWN_S)
    if not 0 <= cooldown_s <= _MAX_COOLDOWN_S:
        raise ScenarioError(f"{path}.cooldown_s", f"must be between 0 and {_MAX_COOLDOWN_S:g}")
    width_mm = _int(table, "paper_width_mm", path, default=58)
    if width_mm not in _PAPER_DOTS:
        raise ScenarioError(f"{path}.paper_width_mm", "must be 58 or 80")
    qr_name = _str(table, "qr_mode", path, default="off")
    try:
        qr_mode = QrMode(qr_name)
    except ValueError:
        raise ScenarioError(f"{path}.qr_mode", 'must be "off", "fixed" or "template"') from None
    tracklist_length = _int(table, "tracklist_length", path, default=DEFAULT_TRACKLIST_LENGTH)
    if not MIN_TRACKLIST_LENGTH <= tracklist_length <= MAX_TRACKLIST_LENGTH:
        raise ScenarioError(
            f"{path}.tracklist_length",
            f"must be between {MIN_TRACKLIST_LENGTH} and {MAX_TRACKLIST_LENGTH}",
        )
    layout = ReceiptLayout(
        paper_width_dots=_PAPER_DOTS[width_mm],
        header_text=_str(table, "header_text", path, default=""),
        footer_text=_str(table, "footer_text", path, default=""),
        fields=_parse_track_fields(table, path),
        qr_mode=qr_mode,
        qr_url=_str(table, "qr_url", path, default=""),
    )
    return ScenarioSettings(
        selection=SelectionSettings(max_tracks, min_percent, max_percent),
        cooldown_s=cooldown_s,
        layout=layout,
        event_name=_str(table, "event_name", path, default=""),
        tracklist=_bool(table, "tracklist", path, default=False),
        tracklist_length=tracklist_length,
    )


def _parse_track_fields(table: Mapping[str, Any], path: str) -> frozenset[TrackField]:
    names = table.get("track_fields", [])
    key = f"{path}.track_fields"
    if not isinstance(names, list):
        raise ScenarioError(key, "must be a list of field names")
    fields: set[TrackField] = set()
    for name in names:
        try:
            fields.add(TrackField(name))
        except ValueError:
            allowed = ", ".join(f'"{f.value}"' for f in TrackField)
            raise ScenarioError(key, f"unknown field {name!r}, expected one of {allowed}") from None
    return frozenset(fields)


# -- players and media


def _parse_player(table: Mapping[str, Any], path: str) -> PlayerSpec:
    _only_keys(table, {"device_number", "ip", "reports_beat_number"}, path)
    number = _int(table, "device_number", path)
    if not 1 <= number < MIXER_DEVICE_NUMBER_MIN:
        raise ScenarioError(f"{path}.device_number", f"must be 1 to {MIXER_DEVICE_NUMBER_MIN - 1}")
    ip_text = _str(table, "ip", path)
    try:
        ip = ipaddress.IPv4Address(ip_text)
    except ValueError:
        raise ScenarioError(f"{path}.ip", f"{ip_text!r} is not an IPv4 address") from None
    return PlayerSpec(number, ip, _bool(table, "reports_beat_number", path, default=True))


def _parse_medium(
    table: Mapping[str, Any], path: str, players: set[int], base_dir: Path | None
) -> MediumSpec:
    _only_keys(table, {"player", "slot", "tracks", "pdb"}, path)
    player = _int(table, "player", path)
    if player not in players:
        raise ScenarioError(f"{path}.player", f"player {player} is not declared in [[players]]")
    slot_name = _str(table, "slot", path)
    if slot_name not in _SLOTS:
        raise ScenarioError(f"{path}.slot", 'must be "usb" or "sd"')
    if ("tracks" in table) == ("pdb" in table):
        raise ScenarioError(path, 'exactly one of "tracks" and "pdb" is required')
    if "pdb" in table:
        database = _read_pdb(_str(table, "pdb", path), f"{path}.pdb", base_dir)
    else:
        database = _parse_tracks(table["tracks"], f"{path}.tracks")
    return MediumSpec(player, _SLOTS[slot_name], database)


def _read_pdb(name: str, key: str, base_dir: Path | None) -> ExportDatabase:
    path = (base_dir or Path()) / name
    try:
        with path.open("rb") as handle:
            data = handle.read(_MAX_PDB_BYTES + 1)
    except OSError as error:
        raise ScenarioError(key, f"cannot read {str(path)!r} ({error.strerror})") from error
    if len(data) > _MAX_PDB_BYTES:
        raise ScenarioError(key, "file is too large")
    try:
        return parse_export(data)
    except PdbFormatError as error:
        raise ScenarioError(key, f"not a usable export.pdb ({error})") from error


def _parse_tracks(value: object, key: str) -> ExportDatabase:
    if not isinstance(value, list):
        raise ScenarioError(key, "must be a list of tables")
    tracks: dict[int, TrackInfo] = {}
    for index, item in enumerate(value):
        path = f"{key}[{index}]"
        if not isinstance(item, dict):
            raise ScenarioError(path, "must be a table")
        _only_keys(item, {"id", "title", "artist", "album", "bpm", "duration_s"}, path)
        track_id = _int(item, "id", path)
        if track_id <= 0:
            raise ScenarioError(f"{path}.id", "must be positive")
        if track_id in tracks:
            raise ScenarioError(f"{path}.id", f"duplicate track id {track_id}")
        duration = _int(item, "duration_s", path)
        if duration <= 0:
            raise ScenarioError(f"{path}.duration_s", "must be positive")
        bpm = _optional_number(item, "bpm", path)
        if bpm is not None and bpm <= 0:
            raise ScenarioError(f"{path}.bpm", "must be positive")
        album = _str(item, "album", path, default="")
        tracks[track_id] = TrackInfo(
            rekordbox_id=track_id,
            title=_nonempty(item, "title", path),
            artist=_nonempty(item, "artist", path),
            album=album or None,
            bpm=bpm,
            duration_s=duration,
        )
    return ExportDatabase(tracks)


# -- events


def _parse_events(items: list[dict[str, Any]], players: set[int]) -> tuple[Event, ...]:
    events: list[Event] = []
    loaded: set[int] = set()
    previous = 0.0
    for index, item in enumerate(items):
        path = f"events[{index}]"
        at = _number(item, "at", path)
        if at < 0:
            raise ScenarioError(f"{path}.at", "must not be negative")
        if at < previous:
            raise ScenarioError(
                f"{path}.at", f"events must be sorted by time ({at:g} < {previous:g})"
            )
        previous = at
        event = _parse_event(item, path, at, players)
        if isinstance(event, LoadEvent):
            loaded.add(event.deck)
        elif isinstance(event, PlayEvent | PauseEvent) and event.deck not in loaded:
            raise ScenarioError(f"{path}.deck", f"deck {event.deck} has no track loaded yet")
        events.append(event)
    return tuple(events)


def _parse_event(item: Mapping[str, Any], path: str, at: float, players: set[int]) -> Event:
    kind = _str(item, "type", path)
    if kind == "press":
        _only_keys(item, {"at", "type"}, path)
        return PressEvent(at)
    if kind == "press_double":
        _only_keys(item, {"at", "type"}, path)
        return DoublePressEvent(at)
    if kind == "end":
        _only_keys(item, {"at", "type"}, path)
        return EndEvent(at)
    if kind not in {"load", "play", "pause", "on_air", "master"}:
        raise ScenarioError(
            f"{path}.type",
            'must be one of "load", "play", "pause", "on_air", "master", "press", '
            '"press_double", "end"',
        )
    extra = {"load": {"source_player", "slot", "track_id"}, "on_air": {"value"}}.get(kind, set())
    _only_keys(item, {"at", "type", "deck"} | extra, path)
    deck = _int(item, "deck", path)
    if deck not in players:
        raise ScenarioError(f"{path}.deck", f"player {deck} is not declared in [[players]]")
    if kind == "play":
        return PlayEvent(at, deck)
    if kind == "pause":
        return PauseEvent(at, deck)
    if kind == "master":
        return MasterEvent(at, deck)
    if kind == "on_air":
        return OnAirEvent(at, deck, _bool(item, "value", path))
    source_player = _int(item, "source_player", path)
    if source_player not in players:
        raise ScenarioError(
            f"{path}.source_player", f"player {source_player} is not declared in [[players]]"
        )
    slot_name = _str(item, "slot", path)
    if slot_name not in _SLOTS:
        raise ScenarioError(f"{path}.slot", 'must be "usb" or "sd"')
    return LoadEvent(at, deck, source_player, _SLOTS[slot_name], _int(item, "track_id", path))


# -- typed access to TOML tables

_MISSING: Final = object()


def _only_keys(table: Mapping[str, Any], allowed: set[str], path: str) -> None:
    for key in table:
        if key not in allowed:
            raise ScenarioError(f"{path}.{key}" if path != "scenario" else key, "unknown key")


def _optional_table(data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ScenarioError(key, "must be a table")
    return value


def _table_array(data: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ScenarioError(key, "must be an array of tables ([[" + key + "]])")
    return value


def _get(table: Mapping[str, Any], key: str, path: str, default: object) -> object:
    if key in table:
        return table[key]
    if default is _MISSING:
        raise ScenarioError(f"{path}.{key}", "missing required key")
    return default


def _int(table: Mapping[str, Any], key: str, path: str, *, default: object = _MISSING) -> int:
    value = _get(table, key, path, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ScenarioError(f"{path}.{key}", "must be an integer")
    return value


def _optional_number(table: Mapping[str, Any], key: str, path: str) -> float | None:
    if table.get(key) is None:
        return None
    return _number(table, key, path)


def _number(table: Mapping[str, Any], key: str, path: str, *, default: object = _MISSING) -> float:
    value = _get(table, key, path, default)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ScenarioError(f"{path}.{key}", "must be a number")
    return float(value)


def _str(table: Mapping[str, Any], key: str, path: str, *, default: object = _MISSING) -> str:
    value = _get(table, key, path, default)
    if not isinstance(value, str):
        raise ScenarioError(f"{path}.{key}", "must be a string")
    return value


def _nonempty(table: Mapping[str, Any], key: str, path: str) -> str:
    value = _str(table, key, path)
    if not value.strip():
        raise ScenarioError(f"{path}.{key}", "must not be empty")
    return value


def _bool(table: Mapping[str, Any], key: str, path: str, *, default: object = _MISSING) -> bool:
    value = _get(table, key, path, default)
    if not isinstance(value, bool):
        raise ScenarioError(f"{path}.{key}", "must be true or false")
    return value
