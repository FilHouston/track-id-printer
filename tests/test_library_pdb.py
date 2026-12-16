# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for parsing rekordbox export databases."""

from __future__ import annotations

import contextlib
import random
import struct
import time
import tracemalloc

import pytest

from pdb_builder import (
    PAGE_SIZE,
    TABLE_ARTISTS,
    TABLE_TRACKS,
    BuiltExport,
    Encoding,
    SynthAlbum,
    SynthArtist,
    SynthNamed,
    SynthTrack,
    build_export,
    encode_string,
)
from track_id_printer.library import pdb
from track_id_printer.library.pdb import MAX_STRING_BYTES, PdbFormatError, TrackInfo, parse_export

_DIRECTORY_START = 28
_ENTRY = 16


def _library(count: int = 100) -> BuiltExport:
    """Return a database with several pages per table and more than 16 rows per page."""
    tracks = [
        SynthTrack(
            track_id=1000 + n,
            title=f"Track {n}",
            artist_id=1 + n % 7,
            album_id=1 + n % 5,
            bpm_x100=12000 + n,
            duration_s=300 + n,
        )
        for n in range(count)
    ]
    artists = [SynthArtist(artist_id=n, name=f"Artist {n}" * 6) for n in range(1, 8)]
    artists += [SynthArtist(artist_id=n, name=f"Filler {n}") for n in range(100, 500)]
    albums = [SynthAlbum(album_id=n, name=f"Album {n}" * 8) for n in range(1, 6)]
    return build_export(tracks, artists, albums)


def _patch(built: BuiltExport, fmt: str, offset: int, *values: int) -> bytes:
    data = bytearray(built.data)
    struct.pack_into(fmt, data, offset, *values)
    return bytes(data)


def _set_directory_last(data: bytes, table_index: int, value: int) -> bytes:
    patched = bytearray(data)
    struct.pack_into("<I", patched, _DIRECTORY_START + table_index * _ENTRY + 12, value)
    return bytes(patched)


# --- round trip ------------------------------------------------------------------


def test_single_track_fields() -> None:
    built = build_export(
        [SynthTrack(42, "Night Drive", artist_id=3, album_id=9, bpm_x100=13250, duration_s=401)],
        [SynthArtist(3, "Nova")],
        [SynthAlbum(9, "Late Hours")],
    )
    database = parse_export(built.data)
    assert database.track(42) == TrackInfo(
        rekordbox_id=42,
        title="Night Drive",
        artist="Nova",
        album="Late Hours",
        bpm=132.5,
        duration_s=401,
    )
    assert len(database) == 1


def test_unknown_id_is_none() -> None:
    assert parse_export(_library().data).track(1) is None


def test_several_pages_per_table() -> None:
    built = _library()
    assert len(built.table_pages[TABLE_TRACKS]) > 1
    assert len(built.table_pages[TABLE_ARTISTS]) > 1
    # More than 16 rows per page means several row groups are in use.
    assert 100 / len(built.table_pages[TABLE_TRACKS]) > 16


def test_all_tracks_round_trip() -> None:
    database = parse_export(_library().data)
    assert len(database) == 100
    for n in range(100):
        info = database.track(1000 + n)
        assert info == TrackInfo(
            rekordbox_id=1000 + n,
            title=f"Track {n}",
            artist=f"Artist {1 + n % 7}" * 6,
            album=f"Album {1 + n % 5}" * 8,
            bpm=(12000 + n) / 100,
            duration_s=300 + n,
        )


def test_page_per_row() -> None:
    tracks = [SynthTrack(n, f"T{n}") for n in range(1, 6)]
    built = build_export(tracks, rows_per_page=1)
    assert len(built.table_pages[TABLE_TRACKS]) == 5
    assert sorted(parse_export(built.data).tracks) == [1, 2, 3, 4, 5]


def test_deleted_rows_are_skipped() -> None:
    tracks = [SynthTrack(n, f"T{n}", deleted=n % 3 == 0) for n in range(1, 50)]
    database = parse_export(build_export(tracks).data)
    assert sorted(database.tracks) == [n for n in range(1, 50) if n % 3]


def test_deleted_names_are_not_resolved() -> None:
    built = build_export(
        [SynthTrack(1, "T", artist_id=1, album_id=1)],
        [SynthArtist(1, "Gone", deleted=True)],
        [SynthAlbum(1, "Gone too", deleted=True)],
    )
    info = parse_export(built.data).track(1)
    assert info is not None
    assert (info.artist, info.album) == (None, None)


@pytest.mark.parametrize("encoding", ["short", "ascii", "utf16"])
def test_string_encodings(encoding: Encoding) -> None:
    built = build_export(
        [SynthTrack(1, "Title", artist_id=1, album_id=1, title_encoding=encoding)],
        [SynthArtist(1, "Artist", encoding=encoding)],
        [SynthAlbum(1, "Album", encoding=encoding)],
    )
    info = parse_export(built.data).track(1)
    assert info is not None
    assert (info.title, info.artist, info.album) == ("Title", "Artist", "Album")


def test_utf16_non_ascii_title() -> None:
    title = "Überflug \u2013 テスト"
    info = parse_export(build_export([SynthTrack(1, title, title_encoding="utf16")]).data).track(1)
    assert info is not None
    assert info.title == title


def test_long_ascii_title_beyond_short_limit() -> None:
    title = "x" * 500
    info = parse_export(build_export([SynthTrack(1, title, title_encoding="ascii")]).data).track(1)
    assert info is not None
    assert info.title == title


def test_empty_title() -> None:
    info = parse_export(build_export([SynthTrack(1, "")]).data).track(1)
    assert info is not None
    assert info.title == ""


def test_far_variants() -> None:
    built = build_export(
        [SynthTrack(1, "T", artist_id=1, album_id=1)],
        [SynthArtist(1, "Far Artist", far=True)],
        [SynthAlbum(1, "Far Album", far=True)],
    )
    info = parse_export(built.data).track(1)
    assert info is not None
    assert (info.artist, info.album) == ("Far Artist", "Far Album")


@pytest.mark.parametrize(
    ("artist_id", "album_id"),
    [(0, 0), (99, 99)],
    ids=["unknown ids", "dangling references"],
)
def test_missing_artist_and_album(artist_id: int, album_id: int) -> None:
    built = build_export(
        [SynthTrack(1, "T", artist_id=artist_id, album_id=album_id)],
        [SynthArtist(1, "Other")],
        [SynthAlbum(1, "Other")],
    )
    info = parse_export(built.data).track(1)
    assert info is not None
    assert (info.artist, info.album) == (None, None)


def test_label_genre_key_and_year() -> None:
    built = build_export(
        [SynthTrack(1, "T", label_id=7, genre_id=3, key_id=11, year=2021)],
        genres=[SynthNamed(3, "Techno")],
        labels=[SynthNamed(7, "Example Records")],
        keys=[SynthNamed(11, "8A")],
    )
    info = parse_export(built.data).track(1)
    assert info is not None
    assert (info.label, info.genre, info.key, info.year) == (
        "Example Records",
        "Techno",
        "8A",
        2021,
    )


@pytest.mark.parametrize("encoding", ["ascii", "utf16"])
def test_label_genre_key_string_encodings(encoding: Encoding) -> None:
    built = build_export(
        [SynthTrack(1, "T", label_id=1, genre_id=1, key_id=1)],
        genres=[SynthNamed(1, "Genre", encoding)],
        labels=[SynthNamed(1, "Label", encoding)],
        keys=[SynthNamed(1, "Key", encoding)],
    )
    info = parse_export(built.data).track(1)
    assert info is not None
    assert (info.label, info.genre, info.key) == ("Label", "Genre", "Key")


def test_label_genre_key_year_default_to_none() -> None:
    info = parse_export(build_export([SynthTrack(1, "T")]).data).track(1)
    assert info is not None
    assert (info.label, info.genre, info.key, info.year) == (None, None, None, None)


def test_label_genre_key_dangling_or_deleted_are_none() -> None:
    built = build_export(
        [SynthTrack(1, "T", label_id=1, genre_id=2, key_id=3)],
        genres=[SynthNamed(2, "Gone", deleted=True)],
        labels=[SynthNamed(9, "Other")],
        keys=[SynthNamed(3, "Gone", deleted=True)],
    )
    info = parse_export(built.data).track(1)
    assert info is not None
    assert (info.label, info.genre, info.key) == (None, None, None)


def test_label_genre_key_across_several_pages() -> None:
    labels = [SynthNamed(n, f"Label {n}") for n in range(1, 400)]
    built = build_export(
        [SynthTrack(1, "T", label_id=399, genre_id=2, key_id=1)],
        genres=[SynthNamed(2, "House")],
        labels=labels,
        keys=[SynthNamed(1, "1A")],
        rows_per_page=50,
    )
    info = parse_export(built.data).track(1)
    assert info is not None
    assert (info.label, info.genre, info.key) == ("Label 399", "House", "1A")


@pytest.mark.parametrize(("bpm_x100", "expected"), [(0, None), (12800, 128.0), (17435, 174.35)])
def test_bpm(bpm_x100: int, expected: float | None) -> None:
    info = parse_export(build_export([SynthTrack(1, "T", bpm_x100=bpm_x100)]).data).track(1)
    assert info is not None
    assert info.bpm == expected


def test_empty_database() -> None:
    assert len(parse_export(build_export().data)) == 0


def test_other_page_size() -> None:
    built = build_export([SynthTrack(n, f"T{n}") for n in range(60)], page_size=1024)
    assert len(built.table_pages[TABLE_TRACKS]) > 1
    assert len(parse_export(built.data)) == 60


def test_page_with_other_type_is_skipped() -> None:
    built = _library()
    page = built.page_offset(TABLE_TRACKS, 1)
    before = parse_export(built.data)
    after = parse_export(_patch(built, "<I", page + 8, 7))
    assert 0 < len(after) < len(before)
    assert set(after.tracks) < set(before.tracks)


def test_non_data_page_is_skipped() -> None:
    built = _library()
    page = built.page_offset(TABLE_TRACKS, 1)
    before = parse_export(built.data)
    data = bytearray(built.data)
    data[page + 27] |= 0x40
    after = parse_export(bytes(data))
    assert 0 < len(after) < len(before)


def test_walk_stops_at_last_page() -> None:
    # The last page points to an empty page that is not part of the table.
    built = _library()
    data = _patch(built, "<I", built.page_offset(TABLE_TRACKS, -1) + 12, 0)
    assert len(parse_export(data)) == 100


# --- not a database ----------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [b"", b"\0" * 8, b"\0" * 27, b"\x01" + b"\0" * 100, b"\xff" * 5000],
    ids=["empty", "short", "too short for header", "bad magic", "garbage"],
)
def test_not_a_database(data: bytes) -> None:
    with pytest.raises(PdbFormatError):
        parse_export(data)


@pytest.mark.parametrize("page_size", [0, 3, 256, 3000, 1 << 20, 0xFFFFFFFF])
def test_implausible_page_size(page_size: int) -> None:
    with pytest.raises(PdbFormatError):
        parse_export(_patch(_library(), "<I", 4, page_size))


@pytest.mark.parametrize("page_size", [512, 1024, 2048, 8192])
def test_wrong_but_plausible_page_size_does_not_raise(page_size: int) -> None:
    database = parse_export(_patch(_library(), "<I", 4, page_size))
    assert len(database) <= 100


@pytest.mark.parametrize("count", [255, 1000, 0xFFFFFFFF])
def test_table_count_beyond_first_page(count: int) -> None:
    with pytest.raises(PdbFormatError):
        parse_export(_patch(_library(), "<I", 8, count))


def test_directory_cut_off() -> None:
    with pytest.raises(PdbFormatError):
        parse_export(_library().data[: _DIRECTORY_START + _ENTRY])


# --- damage inside tables --------------------------------------------------------------


def test_cycle_in_page_chain_terminates() -> None:
    built = _library()
    first = built.table_pages[TABLE_TRACKS][0]
    # "last page" never matches, and the final page links back to the first.
    data = _set_directory_last(
        _patch(built, "<I", built.page_offset(TABLE_TRACKS, -1) + 12, first), 0, 0xFFFFFF
    )
    assert len(parse_export(data)) == 100


def test_page_linking_to_itself_terminates() -> None:
    built = _library()
    first = built.table_pages[TABLE_TRACKS][0]
    data = _set_directory_last(
        _patch(built, "<I", built.page_offset(TABLE_TRACKS) + 12, first), 0, 0
    )
    assert 0 < len(parse_export(data)) < 100


@pytest.mark.parametrize("target", [0xFFFFFFFF, 10_000, 0x7FFFFFFF])
def test_next_page_outside_file(target: int) -> None:
    built = _library()
    data = _set_directory_last(
        _patch(built, "<I", built.page_offset(TABLE_TRACKS, -1) + 12, target), 0, 0xFFFFFF
    )
    assert len(parse_export(data)) == 100


def test_first_page_outside_file() -> None:
    data = bytearray(_library().data)
    struct.pack_into("<I", data, _DIRECTORY_START + 8, 0xFFFFFFFF)
    assert len(parse_export(bytes(data))) == 0


@pytest.mark.parametrize("offset", [0xFFFF, 0x0FFF, 0x1000, 0xF000])
def test_row_offset_outside_page(offset: int) -> None:
    built = _library()
    page = built.page_offset(TABLE_TRACKS, 1)
    # Offset of row 0 of the first group.
    data = _patch(built, "<H", page + PAGE_SIZE - 6, offset)
    after = parse_export(data)
    assert len(after) == 99


def test_row_offsets_all_garbage() -> None:
    built = _library()
    page = built.page_offset(TABLE_TRACKS, 0)
    data = bytearray(built.data)
    for pos in range(page + PAGE_SIZE - 0x24 * 2, page + PAGE_SIZE, 2):
        struct.pack_into("<H", data, pos, 0xFFFF)
    assert len(parse_export(bytes(data))) < 100


def test_row_count_larger_than_page() -> None:
    built = _library()
    page = built.page_offset(TABLE_TRACKS, 0)
    data = bytearray(built.data)
    data[page + 24 : page + 27] = (0x1FFF | (0x7FF << 13)).to_bytes(3, "little")
    assert len(parse_export(bytes(data))) <= 100


@pytest.mark.parametrize("length", [0xFFFF, 0x2000, 3, 0])
def test_long_string_length_exceeds_page(length: int) -> None:
    built = build_export(
        [SynthTrack(1, "Broken", title_encoding="ascii"), SynthTrack(2, "Fine")],
    )
    position = built.data.find(encode_string("Broken", "ascii"))
    assert position > 0
    data = _patch(built, "<H", position + 1, length)
    assert sorted(parse_export(data).tracks) == [2]


def test_short_string_exceeding_page() -> None:
    # Three rows fill a 512-byte page; the last title then cannot be 126 bytes long.
    tracks = [SynthTrack(1, "Fine"), SynthTrack(2, "Fine too"), SynthTrack(3, "Broken")]
    built = build_export(tracks, page_size=512)
    assert len(built.table_pages[TABLE_TRACKS]) == 1
    position = built.data.find(encode_string("Broken"))
    data = _patch(built, "<B", position, 0xFE)
    assert sorted(parse_export(data).tracks) == [1, 2]


def test_string_at_end_of_page_cannot_cross_into_next_page() -> None:
    built = build_export([SynthTrack(1, "T")])
    page = built.page_offset(TABLE_TRACKS)
    data = bytearray(built.data)
    # Point the title of row 0 to the last byte of the page.
    struct.pack_into("<H", data, page + 0x28 + 94 + 2 * 17, PAGE_SIZE - 0x28 - 1)
    data[page + PAGE_SIZE - 1] = 0xFD
    assert len(parse_export(bytes(data))) == 0


def test_undecodable_text_is_replaced() -> None:
    built = build_export([SynthTrack(1, "ABC")])
    position = built.data.find(encode_string("ABC"))
    data = bytearray(built.data)
    data[position + 2] = 0xFF
    info = parse_export(bytes(data)).track(1)
    assert info is not None
    assert info.title == "A�C"


@pytest.mark.parametrize("cut", [0.1, 0.3, 0.5, 0.75, 0.99])
def test_truncated_file(cut: float) -> None:
    data = _library().data
    try:
        database = parse_export(data[: int(len(data) * cut)])
    except PdbFormatError:
        return
    assert len(database) <= 100


def test_truncation_at_every_page_boundary_and_inside() -> None:
    built = _library()
    for end in range(0, len(built.data), PAGE_SIZE // 2):
        try:
            parse_export(built.data[:end])
        except PdbFormatError:
            continue


def test_truncated_page_keeps_earlier_pages() -> None:
    built = _library()
    end = built.page_offset(TABLE_TRACKS, 1) + 100
    database = parse_export(built.data[:end])
    assert 0 < len(database) < 100


def test_random_byte_corruption_never_raises_other_errors() -> None:
    rng = random.Random(20261204)  # noqa: S311
    built = _library(40)
    clean = built.data
    for _ in range(400):
        data = bytearray(clean)
        for _ in range(rng.randint(1, 40)):
            data[rng.randrange(len(data))] = rng.randrange(256)
        with contextlib.suppress(PdbFormatError):
            parse_export(bytes(data))


def test_random_corruption_of_structure_bytes() -> None:
    # Bytes in page headers and row indexes matter more than the heap.
    rng = random.Random(7)  # noqa: S311
    built = _library(40)
    clean = built.data
    page_count = len(clean) // PAGE_SIZE
    for _ in range(600):
        data = bytearray(clean)
        for _ in range(rng.randint(1, 12)):
            page = rng.randrange(page_count) * PAGE_SIZE
            region = rng.choice(["header", "index", "directory"])
            if region == "header":
                pos = page + rng.randrange(0x28)
            elif region == "index":
                pos = page + PAGE_SIZE - rng.randrange(1, 0x24 * 3)
            else:
                pos = rng.randrange(28, 28 + 4 * _ENTRY)
            data[pos] = rng.randrange(256)
        with contextlib.suppress(PdbFormatError):
            parse_export(bytes(data))


def test_random_garbage_with_valid_header() -> None:
    rng = random.Random(99)  # noqa: S311
    header = _library(3).data[:PAGE_SIZE]
    for _ in range(50):
        body = bytes(rng.randrange(256) for _ in range(PAGE_SIZE * 4))
        with contextlib.suppress(PdbFormatError):
            parse_export(header + body)


# --- resource limits -------------------------------------------------------------


def _amplification_file(page_size: int, groups: int) -> bytes:
    """Return a file whose track page lists many rows that all share one long title."""
    built = build_export([SynthTrack(1, "x" * 8000, title_encoding="ascii")], page_size=page_size)
    data = bytearray(built.data)
    page = built.page_offset(TABLE_TRACKS)
    end = page + page_size
    rows = groups * 16
    data[page + 24 : page + 27] = rows.to_bytes(3, "little")
    for group in range(groups):
        base = end - group * 0x24
        struct.pack_into("<H", data, base - 4, 0xFFFF)
        for j in range(16):
            struct.pack_into("<H", data, base - 6 - 2 * j, 0)
    return bytes(data)


def test_shared_long_string_is_truncated_and_fast() -> None:
    data = _amplification_file(65536, 500)
    start = time.monotonic()
    tracemalloc.start()
    try:
        database = parse_export(data)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert time.monotonic() - start < 5
    assert peak < 8 * 1024 * 1024
    track = database.track(1)
    assert track is not None
    assert track.title == "x" * MAX_STRING_BYTES


def test_page_with_more_rows_than_fit_is_skipped() -> None:
    # 8191 rows need far more index space than a 4 KiB page has.
    built = build_export([SynthTrack(1, "A")])
    data = bytearray(built.data)
    page = built.page_offset(TABLE_TRACKS)
    data[page + 24 : page + 27] = 0x1FFF.to_bytes(3, "little")
    assert len(parse_export(bytes(data))) == 0


def test_track_count_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdb, "MAX_TRACKS", 10)
    assert len(parse_export(_library(100).data)) == 10


def test_rows_per_table_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdb, "MAX_ROWS_PER_TABLE", 25)
    assert len(parse_export(_library(100).data)) == 25


def test_long_utf16_string_is_truncated() -> None:
    built = build_export([SynthTrack(1, "ä" * 1500, title_encoding="utf16")])
    track = parse_export(built.data).track(1)
    assert track is not None
    assert track.title == "ä" * (MAX_STRING_BYTES // 2)
