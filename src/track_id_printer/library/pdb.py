# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Resolve rekordbox track IDs from an ``export.pdb`` database.

The parser is a pure function over the bytes of the file. It indexes the track
table and resolves artist, album, label, genre and key through their tables
(linked by IDs in the track row); the year is a field of the track row. Only
what a :class:`TrackInfo` needs is kept. The file is already in memory, so the
additional tables cost no further reads.

The file comes from removable media and is therefore untrusted. Only a file
that is not a database at all raises :class:`PdbFormatError`. Anything wrong
inside a table (broken page chains, row offsets or strings that leave their
page, truncated pages) is skipped. Every loop is bounded by the size of the
input and no read goes beyond the page it belongs to.

File layout (all integers little-endian):

* The file consists of pages of a fixed size. The first page holds the file
  header and a directory with one entry per table.
* Each table is a chain of pages linked by a "next page" field.
* A data page has a heap of rows at its start and a row index at its end. The
  index is stored backwards in groups of 16 rows; a presence bit per row tells
  whether the row is live or deleted.
* Strings use the "DeviceSQL" encoding: short ASCII, long ASCII or long
  UTF-16LE.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

PAGE_SIZE_MIN: Final = 512
PAGE_SIZE_MAX: Final = 65536

TABLE_TRACKS: Final = 0
TABLE_GENRES: Final = 1
TABLE_ARTISTS: Final = 2
TABLE_ALBUMS: Final = 3
TABLE_LABELS: Final = 4
TABLE_KEYS: Final = 5

# File header and table directory.
_HEADER_PAGE_SIZE: Final = 4
_HEADER_TABLE_COUNT: Final = 8
_DIRECTORY_START: Final = 28
_DIRECTORY_ENTRY_SIZE: Final = 16

# Page header and row index.
_PAGE_TYPE: Final = 8
_PAGE_NEXT: Final = 12
_PAGE_ROW_COUNTS: Final = 24
_PAGE_FLAGS: Final = 27
_PAGE_HEAP_START: Final = 0x28
_FLAG_NOT_DATA_PAGE: Final = 0x40
_ROW_OFFSETS_MASK: Final = 0x1FFF
_GROUP_ROWS: Final = 16
_GROUP_SIZE: Final = 0x24
_GROUP_PRESENCE: Final = 4
_GROUP_FIRST_OFFSET: Final = 6

# Track row.
_TRACK_KEY_ID: Final = 32
_TRACK_LABEL_ID: Final = 40
_TRACK_BPM: Final = 56
_TRACK_GENRE_ID: Final = 60
_TRACK_ALBUM_ID: Final = 64
_TRACK_ARTIST_ID: Final = 68
_TRACK_ID: Final = 72
_TRACK_YEAR: Final = 80
_TRACK_DURATION: Final = 84
_TRACK_STRING_OFFSETS: Final = 94
_TRACK_TITLE_INDEX: Final = 17

# Artist and album rows.
_FAR_FLAG: Final = 0x04
_ARTIST_SUBTYPE: Final = 0x60
_ARTIST_ID: Final = 4
_ARTIST_NAME_NEAR: Final = 9
_ARTIST_NAME_FAR: Final = 0x0A
_ALBUM_SUBTYPE: Final = 0x80
_ALBUM_ID: Final = 12
_ALBUM_NAME_NEAR: Final = 21
_ALBUM_NAME_FAR: Final = 0x16

# Genre, label and key rows: an ID, (for keys a second ID,) then the name string.
_GENRE_ID: Final = 0
_GENRE_NAME: Final = 4
_LABEL_ID: Final = 0
_LABEL_NAME: Final = 4
_KEY_ID: Final = 0
_KEY_NAME: Final = 8

# Strings.
_STRING_LONG_ASCII: Final = 0x40
_STRING_LONG_UTF16: Final = 0x90
_STRING_LONG_HEADER: Final = 4

# Resource limits against crafted files (rows may share one long string).
MAX_STRING_BYTES: Final = 1024
"""Bytes decoded per string; longer strings are truncated."""
MAX_ROWS_PER_TABLE: Final = 200_000
"""Live rows visited per table."""
MAX_TRACKS: Final = 200_000
"""Tracks kept in the index."""

_UNKNOWN_ID: Final = 0
"""ID of a track without artist, album, label, genre or key."""


class PdbFormatError(ValueError):
    """The data is not a usable ``export.pdb`` database."""


class _OutOfBoundsError(Exception):
    """Internal: a read would leave the page; the row is skipped."""


@dataclass(frozen=True, slots=True)
class TrackInfo:
    """Metadata of one track, as needed for the receipt."""

    rekordbox_id: int
    title: str
    artist: str | None
    album: str | None
    bpm: float | None
    duration_s: int
    label: str | None = None
    genre: str | None = None
    key: str | None = None
    year: int | None = None


@dataclass(frozen=True, slots=True)
class ExportDatabase:
    """Index of the tracks of one export, keyed by rekordbox ID."""

    tracks: dict[int, TrackInfo]

    def track(self, rekordbox_id: int) -> TrackInfo | None:
        """Return the track with this rekordbox ID, or ``None`` if unknown."""
        return self.tracks.get(rekordbox_id)

    def __len__(self) -> int:
        """Return the number of tracks."""
        return len(self.tracks)


@dataclass(frozen=True, slots=True)
class _RawTrack:
    """A track row before artist and album IDs are resolved."""

    title: str
    artist_id: int
    album_id: int
    bpm: float | None
    duration_s: int
    label_id: int
    genre_id: int
    key_id: int
    year: int | None


@dataclass(frozen=True, slots=True)
class _NamedLayout:
    """Field offsets of a table whose rows are an ID and one name.

    Artist and album rows have a subtype and a near or far name offset; genre,
    label and key rows (``subtype`` ``None``) have the name right after their
    fixed fields, at ``name_near``.
    """

    table_type: int
    subtype: int | None
    id_offset: int
    name_near: int
    name_far: int


_ARTISTS: Final = _NamedLayout(
    TABLE_ARTISTS, _ARTIST_SUBTYPE, _ARTIST_ID, _ARTIST_NAME_NEAR, _ARTIST_NAME_FAR
)
_ALBUMS: Final = _NamedLayout(
    TABLE_ALBUMS, _ALBUM_SUBTYPE, _ALBUM_ID, _ALBUM_NAME_NEAR, _ALBUM_NAME_FAR
)
_GENRES: Final = _NamedLayout(TABLE_GENRES, None, _GENRE_ID, _GENRE_NAME, _GENRE_NAME)
_LABELS: Final = _NamedLayout(TABLE_LABELS, None, _LABEL_ID, _LABEL_NAME, _LABEL_NAME)
_KEYS: Final = _NamedLayout(TABLE_KEYS, None, _KEY_ID, _KEY_NAME, _KEY_NAME)


def _u8(data: bytes, pos: int, end: int) -> int:
    if pos < 0 or pos + 1 > end:
        raise _OutOfBoundsError
    return data[pos]


def _u16(data: bytes, pos: int, end: int) -> int:
    if pos < 0 or pos + 2 > end:
        raise _OutOfBoundsError
    return int.from_bytes(data[pos : pos + 2], "little")


def _u32(data: bytes, pos: int, end: int) -> int:
    if pos < 0 or pos + 4 > end:
        raise _OutOfBoundsError
    return int.from_bytes(data[pos : pos + 4], "little")


def _read_string(data: bytes, pos: int, end: int) -> str:
    """Decode a DeviceSQL string at ``pos``; it must lie within ``end``."""
    first = _u8(data, pos, end)
    if first in (_STRING_LONG_ASCII, _STRING_LONG_UTF16):
        total = _u16(data, pos + 1, end)
        if total < _STRING_LONG_HEADER or pos + total > end:
            raise _OutOfBoundsError
        raw = data[
            pos + _STRING_LONG_HEADER : min(
                pos + total, pos + _STRING_LONG_HEADER + MAX_STRING_BYTES
            )
        ]
        encoding = "ascii" if first == _STRING_LONG_ASCII else "utf-16-le"
    else:
        length = (first >> 1) - 1
        if length < 0 or pos + 1 + length > end:
            raise _OutOfBoundsError
        raw = data[pos + 1 : pos + 1 + min(length, MAX_STRING_BYTES)]
        encoding = "ascii"
    if encoding == "utf-16-le":
        raw = raw[: len(raw) & ~1]
    return raw.decode(encoding, errors="replace")


def _table_directory(data: bytes, page_size: int) -> dict[int, tuple[int, int]]:
    """Return ``{table type: (first page, last page)}``; the first entry per type wins."""
    if len(data) < _HEADER_TABLE_COUNT + 4:
        raise PdbFormatError("file is truncated inside the header")
    count = int.from_bytes(data[_HEADER_TABLE_COUNT : _HEADER_TABLE_COUNT + 4], "little")
    if count > (page_size - _DIRECTORY_START) // _DIRECTORY_ENTRY_SIZE:
        raise PdbFormatError("table directory does not fit in the first page")
    if len(data) < _DIRECTORY_START + count * _DIRECTORY_ENTRY_SIZE:
        raise PdbFormatError("file is truncated inside the table directory")
    tables: dict[int, tuple[int, int]] = {}
    for index in range(count):
        pos = _DIRECTORY_START + index * _DIRECTORY_ENTRY_SIZE
        table_type = int.from_bytes(data[pos : pos + 4], "little")
        first = int.from_bytes(data[pos + 8 : pos + 12], "little")
        last = int.from_bytes(data[pos + 12 : pos + 16], "little")
        tables.setdefault(table_type, (first, last))
    return tables


def _walk_rows(
    data: bytes, page_size: int, table_type: int, table: tuple[int, int]
) -> Iterator[tuple[int, int]]:
    """Yield ``(row start, row limit)`` of the live rows of one table.

    Follows the page chain from the first page until the last page has been
    processed. A page that was seen before or lies outside the (possibly
    truncated) file ends the walk; pages of another type and non-data pages are
    skipped.
    """
    first, last = table
    page_count = len(data) // page_size
    yielded = 0
    seen: set[int] = set()
    page = first
    while page < page_count and page not in seen:
        seen.add(page)
        start = page * page_size
        page_type = int.from_bytes(data[start + _PAGE_TYPE : start + _PAGE_TYPE + 4], "little")
        if page_type == table_type:
            for row in _page_rows(data, start, start + page_size):
                if yielded >= MAX_ROWS_PER_TABLE:
                    return
                yielded += 1
                yield row
        if page == last:
            break
        page = int.from_bytes(data[start + _PAGE_NEXT : start + _PAGE_NEXT + 4], "little")


def _page_rows(data: bytes, start: int, end: int) -> Iterator[tuple[int, int]]:
    """Yield ``(row start, row limit)`` of the live rows of one data page.

    A page whose row index would not fit into the page is skipped.
    """
    if data[start + _PAGE_FLAGS] & _FLAG_NOT_DATA_PAGE:
        return
    counts = int.from_bytes(data[start + _PAGE_ROW_COUNTS : start + _PAGE_ROW_COUNTS + 3], "little")
    offset_count = counts & _ROW_OFFSETS_MASK
    group_count = -(-offset_count // _GROUP_ROWS)
    heap = start + _PAGE_HEAP_START
    if group_count * _GROUP_SIZE > end - heap:
        return
    # Rows must not reach into the row index.
    limit = end - group_count * _GROUP_SIZE
    for group in range(group_count):
        base = end - group * _GROUP_SIZE
        presence_pos = base - _GROUP_PRESENCE
        if presence_pos < heap:
            break
        presence = int.from_bytes(data[presence_pos : presence_pos + 2], "little")
        for j in range(min(_GROUP_ROWS, offset_count - group * _GROUP_ROWS)):
            if not presence >> j & 1:
                continue
            pos = base - _GROUP_FIRST_OFFSET - 2 * j
            if pos < heap:
                break
            row = heap + int.from_bytes(data[pos : pos + 2], "little")
            if row < limit:
                yield (row, limit)


def _parse_track(data: bytes, row: int, limit: int) -> tuple[int, _RawTrack]:
    title_pos = row + _TRACK_STRING_OFFSETS + 2 * _TRACK_TITLE_INDEX
    title = _read_string(data, row + _u16(data, title_pos, limit), limit)
    bpm_raw = _u32(data, row + _TRACK_BPM, limit)
    year = _u16(data, row + _TRACK_YEAR, limit)
    raw = _RawTrack(
        title=title,
        artist_id=_u32(data, row + _TRACK_ARTIST_ID, limit),
        album_id=_u32(data, row + _TRACK_ALBUM_ID, limit),
        bpm=bpm_raw / 100 if bpm_raw else None,
        duration_s=_u16(data, row + _TRACK_DURATION, limit),
        label_id=_u32(data, row + _TRACK_LABEL_ID, limit),
        genre_id=_u32(data, row + _TRACK_GENRE_ID, limit),
        key_id=_u32(data, row + _TRACK_KEY_ID, limit),
        year=year or None,
    )
    return _u32(data, row + _TRACK_ID, limit), raw


def _parse_named(data: bytes, row: int, limit: int, layout: _NamedLayout) -> tuple[int, str]:
    """Parse a row of a named table; the tables differ only in their field offsets."""
    if layout.subtype is None:
        name_offset = layout.name_near
    else:
        subtype = _u16(data, row, limit)
        if subtype & ~_FAR_FLAG != layout.subtype:
            raise _OutOfBoundsError
        if subtype & _FAR_FLAG:
            name_offset = _u16(data, row + layout.name_far, limit)
        else:
            name_offset = _u8(data, row + layout.name_near, limit)
    row_id = _u32(data, row + layout.id_offset, limit)
    return row_id, _read_string(data, row + name_offset, limit)


def _collect_names(
    data: bytes,
    page_size: int,
    table: tuple[int, int] | None,
    layout: _NamedLayout,
    wanted: set[int],
) -> dict[int, str]:
    """Return the names of the wanted IDs from a named table."""
    names: dict[int, str] = {}
    if table is None or not wanted:
        return names
    for row, limit in _walk_rows(data, page_size, layout.table_type, table):
        try:
            row_id, name = _parse_named(data, row, limit, layout)
        except _OutOfBoundsError:
            continue
        if row_id in wanted:
            names.setdefault(row_id, name)
    return names


def parse_export(data: bytes) -> ExportDatabase:
    """Index the tracks of an ``export.pdb``.

    Raises:
        PdbFormatError: ``data`` is not a database (bad header, implausible page
            size or table directory). Damage inside the tables never raises;
            the affected pages and rows are skipped.

    """
    if len(data) < _DIRECTORY_START or data[:4] != b"\0\0\0\0":
        raise PdbFormatError("missing file header")
    page_size = int.from_bytes(data[_HEADER_PAGE_SIZE : _HEADER_PAGE_SIZE + 4], "little")
    if not PAGE_SIZE_MIN <= page_size <= PAGE_SIZE_MAX or page_size & (page_size - 1):
        raise PdbFormatError(f"implausible page size {page_size}")
    tables = _table_directory(data, page_size)

    raw_tracks: dict[int, _RawTrack] = {}
    track_table = tables.get(TABLE_TRACKS)
    if track_table is not None:
        for row, limit in _walk_rows(data, page_size, TABLE_TRACKS, track_table):
            try:
                track_id, raw = _parse_track(data, row, limit)
            except _OutOfBoundsError:
                continue
            if track_id not in raw_tracks:
                if len(raw_tracks) >= MAX_TRACKS:
                    break
                raw_tracks[track_id] = raw

    # Only names that some track refers to are kept.
    wanted_artists = {t.artist_id for t in raw_tracks.values()} - {_UNKNOWN_ID}
    wanted_albums = {t.album_id for t in raw_tracks.values()} - {_UNKNOWN_ID}
    artists = _collect_names(data, page_size, tables.get(TABLE_ARTISTS), _ARTISTS, wanted_artists)
    albums = _collect_names(data, page_size, tables.get(TABLE_ALBUMS), _ALBUMS, wanted_albums)
    wanted_labels = {t.label_id for t in raw_tracks.values()} - {_UNKNOWN_ID}
    wanted_genres = {t.genre_id for t in raw_tracks.values()} - {_UNKNOWN_ID}
    wanted_keys = {t.key_id for t in raw_tracks.values()} - {_UNKNOWN_ID}
    labels = _collect_names(data, page_size, tables.get(TABLE_LABELS), _LABELS, wanted_labels)
    genres = _collect_names(data, page_size, tables.get(TABLE_GENRES), _GENRES, wanted_genres)
    keys = _collect_names(data, page_size, tables.get(TABLE_KEYS), _KEYS, wanted_keys)
    return ExportDatabase(
        tracks={
            track_id: TrackInfo(
                rekordbox_id=track_id,
                title=raw.title,
                artist=artists.get(raw.artist_id) or None,
                album=albums.get(raw.album_id) or None,
                bpm=raw.bpm,
                duration_s=raw.duration_s,
                label=labels.get(raw.label_id) or None,
                genre=genres.get(raw.genre_id) or None,
                key=keys.get(raw.key_id) or None,
                year=raw.year,
            )
            for track_id, raw in raw_tracks.items()
        }
    )
