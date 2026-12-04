# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for parsing Pro DJ Link packets."""

from __future__ import annotations

import ipaddress
import random

import pytest

from packet_builders import build_keep_alive, build_mixer_status, build_player_status
from track_id_printer.prodj.packets import (
    KEEP_ALIVE_PORT,
    STATUS_PORT,
    KeepAlive,
    MixerStatus,
    PlayerStatus,
    PlayState,
    TrackSlot,
    TrackType,
    parse_keep_alive,
    parse_mixer_status,
    parse_packet,
    parse_player_status,
)

# --- keep-alive ---------------------------------------------------------------


def test_keep_alive_fields() -> None:
    packet = parse_keep_alive(
        build_keep_alive(
            device_number=3, name="CDJ-TEST", mac="02:aa:bb:cc:dd:ee", ip="169.254.1.3"
        )
    )
    assert packet == KeepAlive(
        device_number=3,
        name="CDJ-TEST",
        mac="02:aa:bb:cc:dd:ee",
        ip=ipaddress.IPv4Address("169.254.1.3"),
    )
    assert not packet.is_mixer


def test_keep_alive_name_uses_full_20_bytes() -> None:
    packet = parse_keep_alive(build_keep_alive(name="A" * 20))
    assert packet is not None
    assert packet.name == "A" * 20


def test_keep_alive_non_ascii_name_does_not_raise() -> None:
    data = bytearray(build_keep_alive(name=""))
    data[0x0C:0x10] = b"\xff\xfeAB"
    packet = parse_keep_alive(bytes(data))
    assert packet is not None
    assert packet.name.endswith("AB")


@pytest.mark.parametrize(
    ("device_number", "is_mixer"), [(1, False), (6, False), (32, False), (33, True), (40, True)]
)
def test_keep_alive_mixer_range(device_number: int, is_mixer: bool) -> None:
    packet = parse_keep_alive(build_keep_alive(device_number=device_number))
    assert packet is not None
    assert packet.is_mixer is is_mixer


def test_keep_alive_longer_packet_is_accepted() -> None:
    assert parse_keep_alive(build_keep_alive(length=0x60)) is not None


@pytest.mark.parametrize(
    "data",
    [
        build_keep_alive(length=0x35),
        build_keep_alive(device_number=0),
        build_player_status(),
    ],
    ids=["too-short", "device-zero", "wrong-type"],
)
def test_keep_alive_rejects(data: bytes) -> None:
    assert parse_keep_alive(data) is None


# --- player status ------------------------------------------------------------


def test_player_status_fields() -> None:
    packet = parse_player_status(
        build_player_status(
            device_number=2,
            source_player=1,
            slot=TrackSlot.USB,
            track_type=TrackType.REKORDBOX,
            rekordbox_id=0x01020304,
            play_state=PlayState.PLAYING,
            on_air=True,
            tempo_master=True,
            play_flag=True,
            pitch_raw=0x108000,
            bpm_raw=12850,
            beat_number_raw=97,
            length=0xD4,
        )
    )
    assert packet == PlayerStatus(
        device_number=2,
        track_source_player=1,
        track_slot=TrackSlot.USB,
        track_type=TrackType.REKORDBOX,
        rekordbox_id=0x01020304,
        play_state=PlayState.PLAYING,
        on_air=True,
        tempo_master=True,
        play_flag=True,
        pitch=1.03125,
        bpm=128.5,
        beat_number=97,
        packet_length=0xD4,
    )
    assert packet.effective_bpm == pytest.approx(128.5 * 1.03125)


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ({}, (False, False, False)),
        ({"on_air": True}, (True, False, False)),
        ({"tempo_master": True}, (False, True, False)),
        ({"play_flag": True}, (False, False, True)),
        ({"on_air": True, "tempo_master": True, "play_flag": True}, (True, True, True)),
    ],
)
def test_player_status_flags(flags: dict[str, bool], expected: tuple[bool, bool, bool]) -> None:
    kwargs: dict[str, bool] = {"on_air": False, "tempo_master": False, "play_flag": False}
    kwargs.update(flags)
    packet = parse_player_status(build_player_status(**kwargs))
    assert packet is not None
    assert (packet.on_air, packet.tempo_master, packet.play_flag) == expected


@pytest.mark.parametrize(
    ("play_state", "play_flag", "is_playing", "is_loading"),
    [
        (PlayState.NO_TRACK, False, False, False),
        (PlayState.LOADING, False, False, True),
        (PlayState.PLAYING, True, True, False),
        (PlayState.LOOPING, True, True, False),
        (PlayState.PAUSED, False, False, False),
        (PlayState.PAUSED_AT_CUE, False, False, False),
        (PlayState.CUE_PLAYING, True, False, False),
        (PlayState.PLAYING, False, False, False),
        (0x7F, True, False, False),
    ],
)
def test_player_status_play_states(
    play_state: int, play_flag: bool, is_playing: bool, is_loading: bool
) -> None:
    packet = parse_player_status(build_player_status(play_state=play_state, play_flag=play_flag))
    assert packet is not None
    assert packet.play_state == play_state
    assert packet.is_playing is is_playing
    assert packet.is_loading is is_loading


@pytest.mark.parametrize(
    ("slot", "track_type", "rekordbox_id", "source_player", "expected"),
    [
        (TrackSlot.USB, TrackType.REKORDBOX, 5, 1, True),
        (TrackSlot.SD, TrackType.REKORDBOX, 5, 1, True),
        (TrackSlot.CD, TrackType.REKORDBOX, 5, 1, False),
        (TrackSlot.REKORDBOX, TrackType.REKORDBOX, 5, 17, False),
        (TrackSlot.USB, TrackType.UNANALYZED, 5, 1, False),
        (TrackSlot.USB, TrackType.CD_DIGITAL_AUDIO, 5, 1, False),
        (TrackSlot.USB, TrackType.REKORDBOX, 0, 1, False),
        (TrackSlot.USB, TrackType.REKORDBOX, 5, 0, False),
        (TrackSlot.EMPTY, TrackType.NONE, 0, 0, False),
    ],
)
def test_player_status_has_rekordbox_track(
    slot: int, track_type: int, rekordbox_id: int, source_player: int, expected: bool
) -> None:
    packet = parse_player_status(
        build_player_status(
            slot=slot,
            track_type=track_type,
            rekordbox_id=rekordbox_id,
            source_player=source_player,
        )
    )
    assert packet is not None
    assert packet.has_rekordbox_track is expected


@pytest.mark.parametrize(
    ("pitch_raw", "expected"),
    [(0x100000, 1.0), (0x000000, 0.0), (0x200000, 2.0), (0x0F0000, 0.9375)],
)
def test_player_status_pitch(pitch_raw: int, expected: float) -> None:
    packet = parse_player_status(build_player_status(pitch_raw=pitch_raw))
    assert packet is not None
    assert packet.pitch == pytest.approx(expected)


def test_player_status_unknown_bpm() -> None:
    packet = parse_player_status(build_player_status(bpm_raw=0xFFFF))
    assert packet is not None
    assert packet.bpm is None
    assert packet.effective_bpm is None


@pytest.mark.parametrize(
    ("length", "beat_number_raw", "expected"),
    [
        (0x94, 10, None),  # shortest accepted packet has no beat number
        (0xA3, 10, None),  # one byte too short for the beat number
        (0xD0, 10, 10),  # older players
        (0xD4, 10, 10),  # NXS generation
        (0x200, 10, 10),  # newest generation
        (0xD4, 0xFFFFFFFF, None),  # unknown
    ],
)
def test_player_status_lengths_and_beat_number(
    length: int, beat_number_raw: int, expected: int | None
) -> None:
    packet = parse_player_status(
        build_player_status(length=length, beat_number_raw=beat_number_raw)
    )
    assert packet is not None
    assert packet.packet_length == length
    assert packet.beat_number == expected


@pytest.mark.parametrize(
    "data",
    [
        build_player_status(length=0x93),
        build_player_status(device_number=0),
        build_keep_alive(),
    ],
    ids=["too-short", "device-zero", "wrong-type"],
)
def test_player_status_rejects(data: bytes) -> None:
    assert parse_player_status(data) is None


# --- mixer status -------------------------------------------------------------


def test_mixer_status() -> None:
    assert parse_mixer_status(build_mixer_status(device_number=33)) == MixerStatus(33)


@pytest.mark.parametrize(
    "data",
    [build_mixer_status(length=0x21), build_mixer_status(device_number=0), build_player_status()],
    ids=["too-short", "device-zero", "wrong-type"],
)
def test_mixer_status_rejects(data: bytes) -> None:
    assert parse_mixer_status(data) is None


# --- dispatch -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("port", "data", "expected_type"),
    [
        (KEEP_ALIVE_PORT, build_keep_alive(), KeepAlive),
        (STATUS_PORT, build_player_status(), PlayerStatus),
        (STATUS_PORT, build_mixer_status(), MixerStatus),
    ],
)
def test_parse_packet_dispatch(port: int, data: bytes, expected_type: type) -> None:
    assert isinstance(parse_packet(port, data), expected_type)


@pytest.mark.parametrize(
    ("port", "data"),
    [
        (STATUS_PORT, build_keep_alive()),
        (KEEP_ALIVE_PORT, build_player_status()),
        (50001, build_player_status()),
        (STATUS_PORT, b"Qspt1WmJOL"),
        (STATUS_PORT, b""),
        (STATUS_PORT, b"XXXXXXXXXX" + build_player_status()[10:]),
        (STATUS_PORT, build_player_status() + bytes(2048)),
    ],
    ids=[
        "ka-on-status-port",
        "status-on-ka-port",
        "beat-port",
        "magic-only",
        "empty",
        "bad-magic",
        "oversized",
    ],
)
def test_parse_packet_ignores(port: int, data: bytes) -> None:
    assert parse_packet(port, data) is None


def test_parse_packet_never_raises_on_random_input() -> None:
    rng = random.Random(20261204)  # noqa: S311 - not used for security
    templates = [build_keep_alive(), build_player_status(), build_mixer_status()]
    for _ in range(3000):
        template = bytearray(rng.choice(templates))
        for _ in range(rng.randint(1, 20)):
            template[rng.randrange(10, len(template))] = rng.randrange(256)
        cut = rng.randint(0, len(template))
        data = bytes(template[:cut])
        for port in (KEEP_ALIVE_PORT, STATUS_PORT):
            parse_packet(port, data)
