# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build synthetic rekordbox ``export.pdb`` databases for tests.

The layout follows the publicly documented field offsets. All data is invented;
every byte that is not set explicitly is zero. Rows are only filled as far as
the parser reads them.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

PAGE_SIZE = 4096
TABLE_TRACKS = 0
TABLE_GENRES = 1
TABLE_ARTISTS = 2
TABLE_ALBUMS = 3
TABLE_LABELS = 4
TABLE_KEYS = 5

HEAP_START = 0x28
GROUP_SIZE = 0x24
GROUP_ROWS = 16
TRACK_STRINGS_OFFSET = 94
TRACK_STRING_COUNT = 21
TRACK_TITLE_INDEX = 17
TRACK_FIXED_SIZE = 136

Encoding = Literal["short", "ascii", "utf16"]


@dataclass(frozen=True)
class SynthTrack:
    """A track row to write."""

    track_id: int
    title: str
    artist_id: int = 0
    album_id: int = 0
    bpm_x100: int = 0
    duration_s: int = 0
    label_id: int = 0
    genre_id: int = 0
    key_id: int = 0
    year: int = 0
    title_encoding: Encoding = "short"
    deleted: bool = False


@dataclass(frozen=True)
class SynthArtist:
    """An artist row to write; ``far`` selects the variant with a 16-bit name offset."""

    artist_id: int
    name: str
    far: bool = False
    encoding: Encoding = "short"
    deleted: bool = False


@dataclass(frozen=True)
class SynthAlbum:
    """An album row to write; ``far`` selects the variant with a 16-bit name offset."""

    album_id: int
    name: str
    artist_id: int = 0
    far: bool = False
    encoding: Encoding = "short"
    deleted: bool = False


@dataclass(frozen=True)
class SynthNamed:
    """A genre, label or key row to write (all three are an ID and a name)."""

    row_id: int
    name: str
    encoding: Encoding = "short"
    deleted: bool = False


@dataclass(frozen=True)
class BuiltExport:
    """A built database and where its pages are."""

    data: bytes
    page_size: int
    table_pages: dict[int, list[int]] = field(default_factory=dict)
    """Data pages per table type in chain order (without the trailing empty page)."""

    def page_offset(self, table_type: int, index: int = 0) -> int:
        """Return the file offset of the ``index``-th data page of a table."""
        return self.table_pages[table_type][index] * self.page_size


def encode_string(text: str, encoding: Encoding = "short") -> bytes:
    """Encode a string in the three on-disk forms."""
    if encoding == "short":
        raw = text.encode("ascii")
        if len(raw) > 126:
            raise ValueError("short strings hold at most 126 bytes")
        return bytes([((len(raw) + 1) << 1) | 1]) + raw
    if encoding == "ascii":
        raw = text.encode("ascii")
        return struct.pack("<BHB", 0x40, len(raw) + 4, 0) + raw
    raw = text.encode("utf-16-le")
    return struct.pack("<BHB", 0x90, len(raw) + 4, 0) + raw


def _track_row(track: SynthTrack) -> bytes:
    row = bytearray(TRACK_FIXED_SIZE)
    struct.pack_into("<H", row, 0, 0x24)
    struct.pack_into("<I", row, 32, track.key_id)
    struct.pack_into("<I", row, 40, track.label_id)
    struct.pack_into("<I", row, 56, track.bpm_x100)
    struct.pack_into("<I", row, 60, track.genre_id)
    struct.pack_into("<I", row, 64, track.album_id)
    struct.pack_into("<I", row, 68, track.artist_id)
    struct.pack_into("<I", row, 72, track.track_id)
    struct.pack_into("<H", row, 80, track.year)
    struct.pack_into("<H", row, 84, track.duration_s)
    empty = encode_string("")
    title = encode_string(track.title, track.title_encoding)
    # One shared empty string for all other fields, then the title.
    for index in range(TRACK_STRING_COUNT):
        offset = TRACK_FIXED_SIZE
        if index == TRACK_TITLE_INDEX:
            offset += len(empty)
        struct.pack_into("<H", row, TRACK_STRINGS_OFFSET + 2 * index, offset)
    return bytes(row) + empty + title


def _artist_row(artist: SynthArtist) -> bytes:
    name = encode_string(artist.name, artist.encoding)
    if artist.far:
        row = bytearray(0x0C)
        struct.pack_into("<H", row, 0, 0x64)
        struct.pack_into("<H", row, 0x0A, len(row))
    else:
        row = bytearray(0x0A)
        struct.pack_into("<H", row, 0, 0x60)
        row[9] = len(row)
    struct.pack_into("<I", row, 4, artist.artist_id)
    return bytes(row) + name


def _album_row(album: SynthAlbum) -> bytes:
    name = encode_string(album.name, album.encoding)
    if album.far:
        row = bytearray(0x18)
        struct.pack_into("<H", row, 0, 0x84)
        struct.pack_into("<H", row, 0x16, len(row))
    else:
        row = bytearray(0x16)
        struct.pack_into("<H", row, 0, 0x80)
        row[21] = len(row)
    struct.pack_into("<I", row, 8, album.artist_id)
    struct.pack_into("<I", row, 12, album.album_id)
    return bytes(row) + name


def _named_row(item: SynthNamed, name_offset: int) -> bytes:
    """Genre and label rows: ID, name. Key rows: ID, second ID, name."""
    row = bytearray(name_offset)
    struct.pack_into("<I", row, 0, item.row_id)
    if name_offset > 4:
        struct.pack_into("<I", row, 4, item.row_id)
    return bytes(row) + encode_string(item.name, item.encoding)


def _build_page(
    *,
    page_size: int,
    index: int,
    table_type: int,
    next_page: int,
    rows: Sequence[tuple[bytes, bool]],
) -> bytes:
    """Return one data page; each row is ``(bytes, deleted)``."""
    page = bytearray(page_size)
    struct.pack_into("<III", page, 4, index, table_type, next_page)
    heap = bytearray()
    offsets: list[int] = []
    for row, _ in rows:
        offsets.append(len(heap))
        heap += row + b"\0" * (-len(row) % 4)
    groups = -(-len(rows) // GROUP_ROWS)
    if HEAP_START + len(heap) + groups * GROUP_SIZE > page_size:
        raise ValueError("rows do not fit in one page")
    page[HEAP_START : HEAP_START + len(heap)] = heap
    live = sum(1 for _, deleted in rows if not deleted)
    page[24:27] = (len(rows) | (live << 13)).to_bytes(3, "little")
    page[27] = 0x24
    for group in range(groups):
        base = page_size - group * GROUP_SIZE
        presence = 0
        for j, (_, deleted) in enumerate(rows[group * GROUP_ROWS : (group + 1) * GROUP_ROWS]):
            struct.pack_into("<H", page, base - 6 - 2 * j, offsets[group * GROUP_ROWS + j])
            if not deleted:
                presence |= 1 << j
        struct.pack_into("<H", page, base - 4, presence)
    return bytes(page)


def _split_pages(
    rows: Sequence[tuple[bytes, bool]], page_size: int, rows_per_page: int | None
) -> list[list[tuple[bytes, bool]]]:
    """Distribute rows over pages; a page is full when the next row no longer fits."""
    pages: list[list[tuple[bytes, bool]]] = []
    current: list[tuple[bytes, bool]] = []
    heap = 0
    for row in rows:
        size = len(row[0]) + (-len(row[0]) % 4)
        groups = -(-(len(current) + 1) // GROUP_ROWS)
        full = rows_per_page is not None and len(current) >= rows_per_page
        if current and (full or HEAP_START + heap + size + groups * GROUP_SIZE > page_size):
            pages.append(current)
            current, heap = [], 0
        current.append(row)
        heap += size
    if current or not pages:
        pages.append(current)
    return pages


def build_export(
    tracks: Sequence[SynthTrack] = (),
    artists: Sequence[SynthArtist] = (),
    albums: Sequence[SynthAlbum] = (),
    *,
    genres: Sequence[SynthNamed] = (),
    labels: Sequence[SynthNamed] = (),
    keys: Sequence[SynthNamed] = (),
    page_size: int = PAGE_SIZE,
    rows_per_page: int | None = None,
    sequence: int = 1,
) -> BuiltExport:
    """Write a database with tracks, artists, albums, genres, labels and keys.

    Each table gets as many pages as its rows need (or ``rows_per_page`` rows
    per page at most), chained like in a real file, plus one empty page that the
    last data page points to.
    """
    tables: list[tuple[int, list[tuple[bytes, bool]]]] = [
        (TABLE_TRACKS, [(_track_row(t), t.deleted) for t in tracks]),
        (TABLE_GENRES, [(_named_row(g, 4), g.deleted) for g in genres]),
        (TABLE_ARTISTS, [(_artist_row(a), a.deleted) for a in artists]),
        (TABLE_ALBUMS, [(_album_row(a), a.deleted) for a in albums]),
        (TABLE_LABELS, [(_named_row(x, 4), x.deleted) for x in labels]),
        (TABLE_KEYS, [(_named_row(k, 8), k.deleted) for k in keys]),
    ]
    pages: list[bytes] = [b""]  # placeholder for the header page
    directory = bytearray()
    table_pages: dict[int, list[int]] = {}
    for table_type, rows in tables:
        split = _split_pages(rows, page_size, rows_per_page)
        first = len(pages)
        numbers = list(range(first, first + len(split)))
        empty_candidate = first + len(split)
        for position, chunk in enumerate(split):
            next_page = numbers[position + 1] if position + 1 < len(split) else empty_candidate
            pages.append(
                _build_page(
                    page_size=page_size,
                    index=numbers[position],
                    table_type=table_type,
                    next_page=next_page,
                    rows=chunk,
                )
            )
        pages.append(
            _build_page(
                page_size=page_size,
                index=empty_candidate,
                table_type=table_type,
                next_page=empty_candidate + 1,
                rows=[],
            )
        )
        table_pages[table_type] = numbers
        directory += struct.pack("<IIII", table_type, empty_candidate, first, numbers[-1])
    header = bytearray(page_size)
    struct.pack_into("<IIIIIII", header, 0, 0, page_size, len(tables), len(pages), 0, sequence, 0)
    header[28 : 28 + len(directory)] = directory
    pages[0] = bytes(header)
    return BuiltExport(b"".join(pages), page_size, table_pages)
