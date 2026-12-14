# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Render a receipt as a 1-bit raster image of the printer width (ADR 0012)."""

from __future__ import annotations

import enum
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from importlib import resources
from io import BytesIO
from typing import Final
from urllib.parse import quote

import segno
from PIL import Image, ImageDraw, ImageFont, ImageOps

PAPER_58MM_DOTS: Final = 384
"""Printable width of 58 mm paper in dots."""

PAPER_80MM_DOTS: Final = 576
"""Printable width of 80 mm paper in dots."""

_MIN_PAPER_DOTS: Final = 64
_MIN_FONT_SIZE: Final = 6
_FONT_PACKAGE: Final = "track_id_printer.ticket"
_FONT_DIR: Final = "fonts"
_FONT_REGULAR: Final = "IBMPlexSans-Regular.ttf"
_FONT_BOLD: Final = "IBMPlexSans-Bold.ttf"
_ELLIPSIS: Final = "…"
_TITLE_MAX_LINES: Final = 3
_FIELD_MAX_LINES: Final = 2
_URL_MAX_LINES: Final = 4
MIN_TRACKLIST_LENGTH: Final = 3
"""Shortest tracklist that can be configured."""
MAX_TRACKLIST_LENGTH: Final = 20
"""Longest tracklist that can be configured."""
_LINE_SPACING: Final = 2
_QR_QUIET_MODULES: Final = 2
_QR_MIN_MODULE_DOTS: Final = 2
"""Smaller modules (0.125 mm per dot) are not reliably scannable on thermal paper."""
_QR_WIDTH_FRACTION: Final = {"small": 0.4, "medium": 0.6, "large": 0.8}
_BLACK: Final = 0
_WHITE: Final = 255
_THRESHOLD_BLACK_BELOW: Final = 128

_TEXT_PLACEHOLDER: Final = re.compile(r"\{(date|time|event)\}")
_URL_PLACEHOLDER: Final = re.compile(r"\{(artist|title|album|label)\}")
_CONTROL_CHARS: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class TrackField(enum.Enum):
    """Optional track fields that can be printed below title and artist."""

    ALBUM = "album"
    LABEL = "label"
    GENRE = "genre"
    BPM = "bpm"
    KEY = "key"
    YEAR = "year"


LABEL_LANGUAGES: Final = ("en", "de")
"""Languages of the fixed labels on the receipt."""


@dataclass(frozen=True, slots=True)
class _Labels:
    """The fixed texts of one language."""

    master: str
    tracklist: str
    fields: Mapping[TrackField, str]


_LABELS: Final = {
    "en": _Labels(
        master="MASTER",
        tracklist="TRACKLIST",
        fields={
            TrackField.ALBUM: "Album",
            TrackField.LABEL: "Label",
            TrackField.GENRE: "Genre",
            TrackField.BPM: "BPM",
            TrackField.KEY: "Key",
            TrackField.YEAR: "Year",
        },
    ),
    "de": _Labels(
        master="MASTER",
        tracklist="TRACKLISTE",
        fields={
            TrackField.ALBUM: "Album",
            TrackField.LABEL: "Label",
            TrackField.GENRE: "Genre",
            TrackField.BPM: "BPM",
            TrackField.KEY: "Tonart",
            TrackField.YEAR: "Jahr",
        },
    ),
}


class LogoMode(enum.Enum):
    """How a logo is converted to black and white."""

    THRESHOLD = "threshold"
    DITHER = "dither"
    """Floyd-Steinberg dithering."""


class QrMode(enum.Enum):
    """Where the QR code points to."""

    OFF = "off"
    FIXED = "fixed"
    TEMPLATE = "template"


class QrSize(enum.Enum):
    """Width of the QR code relative to the printable width."""

    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"


@dataclass(frozen=True, slots=True)
class ReceiptTrack:
    """A track as printed on the receipt; empty strings and None mean "unknown"."""

    title: str
    artist: str
    album: str = ""
    label: str = ""
    genre: str = ""
    bpm: float | None = None
    key: str = ""
    year: int | None = None
    is_master: bool = False


@dataclass(frozen=True, slots=True)
class ReceiptContent:
    """What is printed: the tracks and the time of the print."""

    tracks: tuple[ReceiptTrack, ...]
    printed_at: datetime
    event_name: str = ""


@dataclass(frozen=True, slots=True)
class TracklistEntry:
    """A played track as printed on the tracklist receipt."""

    played_at: datetime
    """Wall-clock time the track was first played."""
    title: str
    artist: str = ""


@dataclass(frozen=True, slots=True)
class ReceiptLayout:
    """Appearance of the receipt, mirroring docs/settings.md."""

    paper_width_dots: int = PAPER_58MM_DOTS
    logo: Image.Image | None = None
    """An already loaded logo in any mode; it is converted to 1 bit when rendering."""
    logo_mode: LogoMode = LogoMode.THRESHOLD
    logo_threshold: int = 128
    logo_width_percent: int = 60
    logo_invert: bool = False
    header_text: str = ""
    """Multi-line text; placeholders `{date}`, `{time}`, `{event}`."""
    footer_text: str = ""
    fields: frozenset[TrackField] = field(default_factory=frozenset)
    master_mark: bool = True
    date_format: str = "%Y-%m-%d"
    """`strftime` format of the `{date}` placeholder and the date line."""
    clock_24h: bool = True
    qr_mode: QrMode = QrMode.OFF
    qr_url: str = ""
    """Fixed URL, or URL template with `{artist}`, `{title}`, `{album}`, `{label}`."""
    qr_size: QrSize = QrSize.MEDIUM
    qr_show_url: bool = True
    title_size: int = 28
    artist_size: int = 22
    text_size: int = 18
    margin: int = 12
    font_data: bytes | None = None
    """Content of an uploaded TTF or OTF font used for all text; ``None`` is the bundled font."""
    language: str = "en"
    """Language of the fixed labels (``en`` or ``de``)."""

    def __post_init__(self) -> None:
        """Reject values that cannot produce a sensible receipt."""
        if self.paper_width_dots < _MIN_PAPER_DOTS or self.paper_width_dots % 8:
            raise ValueError("paper width must be a multiple of 8 dots and at least 64")
        if not 1 <= self.logo_width_percent <= 100:
            raise ValueError("logo width must be 1 to 100 percent")
        if not 0 <= self.logo_threshold <= 255:
            raise ValueError("logo threshold must be 0 to 255")
        if min(self.title_size, self.artist_size, self.text_size) < _MIN_FONT_SIZE:
            raise ValueError(f"font sizes must be at least {_MIN_FONT_SIZE}")
        if self.margin < 0 or 2 * self.margin >= self.paper_width_dots // 2:
            raise ValueError("margin too large for the paper width")
        if self.language not in _LABELS:
            raise ValueError(f"language must be one of {', '.join(LABEL_LANGUAGES)}")


def fill_text_placeholders(template: str, values: Mapping[str, str]) -> str:
    """Replace `{date}`, `{time}` and `{event}`; anything else stays literal."""
    return _TEXT_PLACEHOLDER.sub(lambda m: values[m.group(1)], template)


def build_qr_url(layout: ReceiptLayout, tracks: tuple[ReceiptTrack, ...]) -> str | None:
    """Return the QR target for the receipt, or None when there is no QR code."""
    if layout.qr_mode is QrMode.OFF or not layout.qr_url:
        return None
    if layout.qr_mode is QrMode.FIXED:
        return layout.qr_url
    if not tracks:
        return None
    first = tracks[0]
    values = {
        "artist": first.artist,
        "title": first.title,
        "album": first.album,
        "label": first.label,
    }
    return _URL_PLACEHOLDER.sub(lambda m: quote(values[m.group(1)], safe=""), layout.qr_url)


def prepare_logo(
    image: Image.Image,
    *,
    width: int,
    mode: LogoMode = LogoMode.THRESHOLD,
    threshold: int = 128,
    invert: bool = False,
) -> Image.Image:
    """Scale a logo to `width` dots and convert it to a 1-bit image."""
    rgba = image.convert("RGBA")
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    grey = Image.alpha_composite(background, rgba).convert("L")
    height = max(1, round(grey.height * width / grey.width))
    grey = grey.resize((width, height), Image.Resampling.LANCZOS)
    if invert:
        grey = ImageOps.invert(grey)
    if mode is LogoMode.DITHER:
        return grey.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    return grey.point(lambda value: _WHITE if value >= threshold else _BLACK).convert(
        "1", dither=Image.Dither.NONE
    )


@lru_cache(maxsize=2)
def _font_bytes(name: str) -> bytes:
    """Read a bundled font file."""
    return (resources.files(_FONT_PACKAGE) / _FONT_DIR / name).read_bytes()


def load_font(
    size: int, *, bold: bool = False, data: bytes | None = None
) -> ImageFont.FreeTypeFont:
    """Load the bundled font, or the font file content in ``data`` (used for regular and bold).

    A new object per call, FreeType objects are not shared.
    """
    if data is None:
        data = _font_bytes(_FONT_BOLD if bold else _FONT_REGULAR)
    return ImageFont.truetype(BytesIO(data), size)


def _clean(text: str) -> str:
    """Replace control characters, which have no glyph, by spaces."""
    return _CONTROL_CHARS.sub(" ", text)


def _break_word(word: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    """Split a word that is wider than a line into pieces that fit."""
    pieces: list[str] = []
    current = ""
    for char in word:
        if current and font.getlength(current + char) > max_width:
            pieces.append(current)
            current = char
        else:
            current += char
    if current:
        pieces.append(current)
    return pieces


def _wrap_paragraph(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    """Greedy word wrap by measured pixel width."""
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}" if current else word
        if font.getlength(candidate) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
            current = ""
        if font.getlength(word) <= max_width:
            current = word
        else:
            *full, current = _break_word(word, font, max_width)
            lines.extend(full)
    if current:
        lines.append(current)
    return lines


def _ellipsize(line: str, font: ImageFont.FreeTypeFont, max_width: int) -> str:
    """Shorten a line so that it ends with an ellipsis and still fits."""
    line = line.rstrip()
    while line and font.getlength(line + _ELLIPSIS) > max_width:
        line = line[:-1].rstrip()
    return line + _ELLIPSIS


def wrap_text(
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    max_lines: int | None = None,
) -> list[str]:
    """Wrap text to `max_width` pixels; the last line gets an ellipsis if text is cut."""
    lines: list[str] = []
    for paragraph in _clean(text).split("\n"):
        wrapped = _wrap_paragraph(paragraph, font, max_width)
        lines.extend(wrapped if wrapped else [""])
    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _ellipsize(lines[-1], font, max_width)
    return lines


class _Canvas:
    """Collects horizontal strips and stacks them into one image."""

    def __init__(self, width: int, margin: int) -> None:
        self.width = width
        self.margin = margin
        self.inner = width - 2 * margin
        self._strips: list[Image.Image] = []

    def gap(self, height: int) -> None:
        """Add blank space."""
        if height > 0:
            self._strips.append(Image.new("L", (self.width, height), _WHITE))

    def text(
        self,
        lines: list[str],
        font: ImageFont.FreeTypeFont,
        *,
        center: bool = False,
    ) -> None:
        """Add text lines in black."""
        ascent, descent = font.getmetrics()
        line_height = ascent + descent + _LINE_SPACING
        strip = Image.new("L", (self.width, line_height * len(lines)), _WHITE)
        draw = ImageDraw.Draw(strip)
        for index, line in enumerate(lines):
            x = self.margin
            if center:
                x += round((self.inner - font.getlength(line)) / 2)
            draw.text((x, index * line_height), line, font=font, fill=_BLACK)
        self._strips.append(strip)

    def tag(self, label: str, font: ImageFont.FreeTypeFont) -> None:
        """Add a small inverted label (white text on black)."""
        ascent, descent = font.getmetrics()
        pad = 3
        box_width = round(font.getlength(label)) + 2 * pad
        strip = Image.new("L", (self.width, ascent + descent + 2 * pad), _WHITE)
        draw = ImageDraw.Draw(strip)
        draw.rectangle(
            (self.margin, 0, min(self.margin + box_width, self.width - 1), strip.height - 1),
            fill=_BLACK,
        )
        draw.text((self.margin + pad, pad), label, font=font, fill=_WHITE)
        self._strips.append(strip)

    def image(self, picture: Image.Image) -> None:
        """Add a picture centred horizontally; it is clipped to the paper width."""
        strip = Image.new("L", (self.width, picture.height), _WHITE)
        strip.paste(picture.convert("L"), (round((self.width - picture.width) / 2), 0))
        self._strips.append(strip)

    def build(self) -> Image.Image:
        """Stack all strips and convert to 1 bit without dithering."""
        total = sum(strip.height for strip in self._strips)
        result = Image.new("L", (self.width, max(total, 1)), _WHITE)
        y = 0
        for strip in self._strips:
            result.paste(strip, (0, y))
            y += strip.height
        return result.point(lambda v: _WHITE if v >= _THRESHOLD_BLACK_BELOW else _BLACK).convert(
            "1", dither=Image.Dither.NONE
        )


def _render_qr(url: str, target_width: int, max_width: int) -> Image.Image | None:
    """Draw a QR code with whole-dot modules, aiming at ``target_width``.

    Uses error correction M, or L if that is needed to fit. Returns ``None`` if
    the data does not fit into a QR code or the code cannot be printed with
    modules of at least :data:`_QR_MIN_MODULE_DOTS` within ``max_width``; a
    code that would be clipped or too fine to scan is never printed.
    """
    for error in ("m", "l"):
        try:
            code = segno.make_qr(url, error=error, boost_error=False)
        except segno.DataOverflowError:
            continue
        rows = [list(row) for row in code.matrix]
        modules = len(rows) + 2 * _QR_QUIET_MODULES
        if modules * _QR_MIN_MODULE_DOTS <= max_width:
            break
    else:
        return None
    scale = max(_QR_MIN_MODULE_DOTS, target_width // modules)
    image = Image.new("L", (modules * scale, modules * scale), _WHITE)
    draw = ImageDraw.Draw(image)
    for y, row in enumerate(rows):
        for x, dark in enumerate(row):
            if dark:
                left = (x + _QR_QUIET_MODULES) * scale
                top = (y + _QR_QUIET_MODULES) * scale
                draw.rectangle((left, top, left + scale - 1, top + scale - 1), fill=_BLACK)
    return image


def _format_field(track: ReceiptTrack, which: TrackField, labels: _Labels) -> str | None:
    """Return "Label: value" for an optional field, or None if the value is unknown."""
    values = {
        TrackField.ALBUM: track.album,
        TrackField.LABEL: track.label,
        TrackField.GENRE: track.genre,
        TrackField.BPM: "" if track.bpm is None else f"{track.bpm:.1f}",
        TrackField.KEY: track.key,
        TrackField.YEAR: "" if track.year is None else str(track.year),
    }
    value = values[which]
    name = labels.fields[which]
    return f"{name}: {value}" if value.strip() else None


def _time_text(printed_at: datetime, *, clock_24h: bool) -> str:
    """Format the time of day."""
    return printed_at.strftime("%H:%M" if clock_24h else "%I:%M %p")


def render_receipt(content: ReceiptContent, layout: ReceiptLayout) -> Image.Image:
    """Render a receipt as a 1-bit image exactly as wide as the paper."""
    canvas = _Canvas(layout.paper_width_dots, layout.margin)
    inner = canvas.inner
    labels = _LABELS[layout.language]
    data = layout.font_data
    title_font = load_font(layout.title_size, bold=True, data=data)
    artist_font = load_font(layout.artist_size, data=data)
    text_font = load_font(layout.text_size, data=data)
    tag_font = load_font(max(_MIN_FONT_SIZE, layout.text_size - 4), bold=True, data=data)
    gap = max(4, layout.text_size // 2)

    date_text = content.printed_at.strftime(layout.date_format)
    time_text = _time_text(content.printed_at, clock_24h=layout.clock_24h)
    values = {"date": date_text, "time": time_text, "event": content.event_name}

    canvas.gap(layout.margin)

    if layout.logo is not None:
        width = max(1, layout.paper_width_dots * layout.logo_width_percent // 100)
        canvas.image(
            prepare_logo(
                layout.logo,
                width=width,
                mode=layout.logo_mode,
                threshold=layout.logo_threshold,
                invert=layout.logo_invert,
            )
        )
        canvas.gap(gap)

    if layout.header_text.strip():
        header = fill_text_placeholders(layout.header_text, values)
        canvas.text(wrap_text(header, text_font, inner), text_font, center=True)
        canvas.gap(gap)

    show_master = layout.master_mark and len(content.tracks) > 1
    for track in content.tracks:
        canvas.text(wrap_text(track.title, title_font, inner, _TITLE_MAX_LINES), title_font)
        canvas.text(wrap_text(track.artist, artist_font, inner, _TITLE_MAX_LINES), artist_font)
        for which in TrackField:
            if which not in layout.fields:
                continue
            line = _format_field(track, which, labels)
            if line is not None:
                canvas.text(wrap_text(line, text_font, inner, _FIELD_MAX_LINES), text_font)
        if show_master and track.is_master:
            canvas.gap(2)
            canvas.tag(labels.master, tag_font)
        canvas.gap(gap * 2)

    canvas.text([f"{date_text} {time_text}"], text_font, center=True)
    canvas.gap(gap)

    url = build_qr_url(layout, content.tracks)
    if url is not None:
        target = round(inner * _QR_WIDTH_FRACTION[layout.qr_size.value])
        qr = _render_qr(url, target, inner)
        if qr is not None:
            canvas.image(qr)
        if layout.qr_show_url:
            canvas.text(wrap_text(url, text_font, inner, _URL_MAX_LINES), text_font, center=True)
        if qr is not None or layout.qr_show_url:
            canvas.gap(gap)

    if layout.footer_text.strip():
        footer = fill_text_placeholders(layout.footer_text, values)
        canvas.text(wrap_text(footer, text_font, inner), text_font, center=True)

    canvas.gap(layout.margin)
    return canvas.build()


def render_tracklist(
    entries: Sequence[TracklistEntry],
    layout: ReceiptLayout,
    length: int,
    *,
    printed_at: datetime | None = None,
    event_name: str = "",
) -> Image.Image:
    """Render the tracklist receipt as a 1-bit image exactly as wide as the paper.

    ``entries`` are ordered newest first; at most ``length`` of them are
    printed, numbered from 1 (the newest). ``printed_at`` feeds the date and
    time placeholders of the header and footer and defaults to the time of the
    newest entry. At least one entry is required; whether to print an empty
    history at all is the caller's decision.
    """
    if not entries:
        raise ValueError("a tracklist needs at least one entry")
    if not MIN_TRACKLIST_LENGTH <= length <= MAX_TRACKLIST_LENGTH:
        raise ValueError(
            f"tracklist length must be {MIN_TRACKLIST_LENGTH} to {MAX_TRACKLIST_LENGTH}"
        )
    shown = entries[:length]
    stamp = printed_at if printed_at is not None else shown[0].played_at
    canvas = _Canvas(layout.paper_width_dots, layout.margin)
    inner = canvas.inner
    labels = _LABELS[layout.language]
    data = layout.font_data
    title_font = load_font(layout.artist_size, bold=True, data=data)
    heading_font = load_font(layout.title_size, bold=True, data=data)
    text_font = load_font(layout.text_size, data=data)
    gap = max(4, layout.text_size // 2)

    date_text = stamp.strftime(layout.date_format)
    time_text = _time_text(stamp, clock_24h=layout.clock_24h)
    values = {"date": date_text, "time": time_text, "event": event_name}

    canvas.gap(layout.margin)
    if layout.logo is not None:
        width = max(1, layout.paper_width_dots * layout.logo_width_percent // 100)
        canvas.image(
            prepare_logo(
                layout.logo,
                width=width,
                mode=layout.logo_mode,
                threshold=layout.logo_threshold,
                invert=layout.logo_invert,
            )
        )
        canvas.gap(gap)

    canvas.text([labels.tracklist], heading_font, center=True)
    if layout.header_text.strip():
        header = fill_text_placeholders(layout.header_text, values)
        canvas.text(wrap_text(header, text_font, inner), text_font, center=True)
    canvas.gap(gap * 2)

    for number, entry in enumerate(shown, start=1):
        when = _time_text(entry.played_at, clock_24h=layout.clock_24h)
        canvas.text([f"{number}. {when}"], text_font)
        canvas.text(wrap_text(entry.title, title_font, inner, _FIELD_MAX_LINES), title_font)
        if entry.artist.strip():
            canvas.text(wrap_text(entry.artist, text_font, inner, _FIELD_MAX_LINES), text_font)
        canvas.gap(gap)

    canvas.text([f"{date_text} {time_text}"], text_font, center=True)
    if layout.footer_text.strip():
        canvas.gap(gap)
        footer = fill_text_placeholders(layout.footer_text, values)
        canvas.text(wrap_text(footer, text_font, inner), text_font, center=True)

    canvas.gap(layout.margin)
    return canvas.build()


def render_text_receipt(
    lines: Sequence[str],
    layout: ReceiptLayout,
    *,
    qr_data: str | None = None,
    qr_caption: str = "",
) -> Image.Image:
    """Render a plain text receipt, for example the access point credentials.

    Blank lines separate blocks. The first block is the heading (centred, large).
    In every other block the first line is a label in the normal text size and
    the remaining lines are values in bold; long values such as passwords are
    broken at the paper width instead of being cut off. No logo, header or
    footer is added. ``qr_data``, if given, is printed as a large QR code at the
    end with ``qr_caption`` above it; data that does not fit is left out.
    """
    blocks: list[list[str]] = [[]]
    for line in lines:
        if line.strip():
            blocks[-1].append(line)
        elif blocks[-1]:
            blocks.append([])
    blocks = [block for block in blocks if block]
    if not blocks:
        raise ValueError("a text receipt needs at least one line")
    canvas = _Canvas(layout.paper_width_dots, layout.margin)
    heading_font = load_font(layout.title_size, bold=True, data=layout.font_data)
    value_font = load_font(layout.artist_size, bold=True, data=layout.font_data)
    label_font = load_font(layout.text_size, data=layout.font_data)
    gap = max(4, layout.text_size // 2)
    canvas.gap(layout.margin)
    heading, *rest = blocks
    for line in heading:
        canvas.text(wrap_text(line, heading_font, canvas.inner), heading_font, center=True)
    for block in rest:
        canvas.gap(gap * 2)
        canvas.text(wrap_text(block[0], label_font, canvas.inner), label_font)
        for value in block[1:]:
            canvas.text(wrap_text(value, value_font, canvas.inner), value_font)
    if qr_data is not None:
        target = round(canvas.inner * _QR_WIDTH_FRACTION["large"])
        qr = _render_qr(qr_data, target, canvas.inner)
        if qr is not None:
            canvas.gap(gap * 2)
            if qr_caption:
                canvas.text(
                    wrap_text(qr_caption, label_font, canvas.inner), label_font, center=True
                )
            canvas.image(qr)
    canvas.gap(layout.margin)
    return canvas.build()
