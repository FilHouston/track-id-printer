# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the receipt renderer. Structural checks only: FreeType output differs per machine."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from track_id_printer.network.credentials import credentials_receipt_lines
from track_id_printer.ticket import (
    PAPER_58MM_DOTS,
    PAPER_80MM_DOTS,
    LogoMode,
    QrMode,
    QrSize,
    ReceiptContent,
    ReceiptLayout,
    ReceiptTrack,
    TrackField,
    TracklistEntry,
    build_qr_url,
    fill_text_placeholders,
    prepare_logo,
    render_receipt,
    render_text_receipt,
    render_tracklist,
)
from track_id_printer.ticket.layout import load_font, wrap_text

NOW = datetime(2026, 12, 4, 23, 5, 9)
TRACK = ReceiptTrack(title="Strobe", artist="Example Artist", is_master=True)
OTHER = ReceiptTrack(title="Second Track", artist="Another Artist")
LONG_TITLE = "An Extremely Long Track Title That Keeps Going " * 6


def content(*tracks: ReceiptTrack, event: str = "") -> ReceiptContent:
    return ReceiptContent(tracks=tracks, printed_at=NOW, event_name=event)


def height(layout: ReceiptLayout, receipt: ReceiptContent) -> int:
    return render_receipt(receipt, layout).height


def dark_pixels(image: Image.Image) -> int:
    return sum(1 for value in image.convert("L").tobytes() if value == 0)


def make_gradient_logo(mode: str = "RGB") -> Image.Image:
    logo = Image.new("RGB", (200, 100), "white")
    draw = ImageDraw.Draw(logo)
    for x in range(200):
        shade = round(x * 255 / 199)
        draw.line((x, 0, x, 99), fill=(shade, shade, shade))
    return logo.convert(mode)


def test_default_layout_is_one_bit_and_as_wide_as_the_paper() -> None:
    image = render_receipt(content(TRACK), ReceiptLayout())
    assert image.mode == "1"
    assert image.width == PAPER_58MM_DOTS
    assert dark_pixels(image) > 0
    assert image.getpixel((0, 0)) == 255


@pytest.mark.parametrize("width", [PAPER_58MM_DOTS, PAPER_80MM_DOTS])
def test_width_matches_paper(width: int) -> None:
    image = render_receipt(content(TRACK, OTHER), ReceiptLayout(paper_width_dots=width))
    assert image.mode == "1"
    assert image.width == width


@pytest.mark.parametrize(
    "kwargs",
    [
        {"paper_width_dots": 100},
        {"paper_width_dots": 0},
        {"logo_width_percent": 0},
        {"logo_width_percent": 101},
        {"logo_threshold": 256},
        {"title_size": 2},
        {"margin": -1},
        {"margin": 400},
    ],
)
def test_invalid_layout_is_rejected(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"must|too large"):
        ReceiptLayout(**kwargs)


def test_height_grows_with_more_tracks() -> None:
    layout = ReceiptLayout()
    one = height(layout, content(TRACK))
    two = height(layout, content(TRACK, OTHER))
    three = height(layout, content(TRACK, OTHER, OTHER))
    assert one < two < three


def test_height_grows_with_header_lines() -> None:
    receipt = content(TRACK)
    plain = height(ReceiptLayout(), receipt)
    one_line = height(ReceiptLayout(header_text="Hello"), receipt)
    two_lines = height(ReceiptLayout(header_text="Hello\nWorld"), receipt)
    assert plain < one_line < two_lines


def test_footer_adds_height() -> None:
    receipt = content(TRACK)
    assert height(ReceiptLayout(footer_text="Thanks"), receipt) > height(ReceiptLayout(), receipt)


def test_long_title_wraps_and_is_limited_to_three_lines() -> None:
    layout = ReceiptLayout()
    short = height(layout, content(ReceiptTrack(title="Short", artist="A")))
    medium = height(layout, content(ReceiptTrack(title="Wrap me please " * 4, artist="A")))
    huge = height(layout, content(ReceiptTrack(title=LONG_TITLE, artist="A")))
    huger = height(layout, content(ReceiptTrack(title=LONG_TITLE * 3, artist="A")))
    assert short < medium
    assert medium <= huge
    assert huge == huger


def test_wrap_text_measures_pixels_and_truncates_with_ellipsis() -> None:
    font = load_font(28, bold=True)
    width = PAPER_58MM_DOTS - 24
    lines = wrap_text(LONG_TITLE, font, width, max_lines=3)
    assert len(lines) == 3
    assert lines[-1].endswith("…")
    assert all(font.getlength(line) <= width for line in lines)
    assert len(wrap_text(LONG_TITLE, font, width)) > 3


def test_wrap_text_breaks_words_wider_than_a_line() -> None:
    font = load_font(28)
    lines = wrap_text("W" * 80, font, 200)
    assert len(lines) > 1
    assert all(font.getlength(line) <= 200 for line in lines)


def test_wrap_text_keeps_paragraphs() -> None:
    font = load_font(18)
    assert wrap_text("one\n\ntwo", font, 300) == ["one", "", "two"]


def test_master_mark_only_with_more_than_one_track() -> None:
    layout = ReceiptLayout()
    plain = replace(TRACK, is_master=False)
    assert height(layout, content(TRACK)) == height(layout, content(plain))
    assert height(layout, content(TRACK, OTHER)) > height(layout, content(plain, OTHER))
    off = replace(layout, master_mark=False)
    assert height(off, content(TRACK, OTHER)) == height(off, content(plain, OTHER))


def test_optional_fields_are_shown_only_when_selected_and_known() -> None:
    full = replace(
        TRACK, album="Album", label="Label", genre="Techno", bpm=128.0, key="8A", year=2020
    )
    none_selected = ReceiptLayout()
    all_selected = ReceiptLayout(fields=frozenset(TrackField))
    assert height(none_selected, content(full)) == height(none_selected, content(TRACK))
    assert height(all_selected, content(TRACK)) == height(none_selected, content(TRACK))
    assert height(all_selected, content(full)) > height(none_selected, content(full))
    only_bpm = ReceiptLayout(fields=frozenset({TrackField.BPM}))
    assert height(only_bpm, content(full)) < height(all_selected, content(full))


def test_qr_code_changes_height() -> None:
    receipt = content(TRACK)
    off = height(ReceiptLayout(), receipt)
    fixed = ReceiptLayout(qr_mode=QrMode.FIXED, qr_url="https://example.org/x", qr_show_url=False)
    with_qr = height(fixed, receipt)
    with_url = height(replace(fixed, qr_show_url=True), receipt)
    assert off < with_qr < with_url


@pytest.mark.parametrize("length", [3000, 10000])
def test_qr_code_that_does_not_fit_is_omitted(length: int) -> None:
    receipt = content(TRACK)
    base = height(ReceiptLayout(), receipt)
    huge = ReceiptLayout(
        qr_mode=QrMode.FIXED, qr_url="https://example.org/" + "x" * length, qr_show_url=False
    )
    image = render_receipt(receipt, huge)
    assert image.width == PAPER_58MM_DOTS
    assert image.height == base


def test_long_qr_code_on_narrow_paper_is_omitted_not_clipped() -> None:
    receipt = content(TRACK)
    narrow = ReceiptLayout(paper_width_dots=128)
    base = height(narrow, receipt)
    layout = replace(
        narrow, qr_mode=QrMode.FIXED, qr_url="https://example.org/" + "z" * 400, qr_show_url=False
    )
    image = render_receipt(receipt, layout)
    assert image.width == 128
    assert image.height == base


def test_qr_code_never_exceeds_inner_width() -> None:
    url = "https://example.org/" + "y" * 200
    for size in QrSize:
        layout = ReceiptLayout(qr_mode=QrMode.FIXED, qr_url=url, qr_size=size, qr_show_url=False)
        image = render_receipt(content(TRACK), layout)
        assert image.width == PAPER_58MM_DOTS
        assert image.height > height(ReceiptLayout(), content(TRACK))


def test_qr_size_changes_height() -> None:
    base = ReceiptLayout(qr_mode=QrMode.FIXED, qr_url="https://example.org", qr_show_url=False)
    sizes = [height(replace(base, qr_size=size), content(TRACK)) for size in QrSize]
    assert sizes == sorted(sizes)
    assert sizes[0] < sizes[-1]


def test_qr_modes_without_target_print_nothing() -> None:
    receipt = content(TRACK)
    base = height(ReceiptLayout(), receipt)
    assert height(ReceiptLayout(qr_mode=QrMode.FIXED, qr_url=""), receipt) == base
    assert height(ReceiptLayout(qr_mode=QrMode.OFF, qr_url="https://example.org"), receipt) == base
    template = ReceiptLayout(qr_mode=QrMode.TEMPLATE, qr_url="https://example.org/?q={title}")
    assert height(template, content()) == height(ReceiptLayout(), content())


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("https://x.example/s?q={artist}", "https://x.example/s?q=AC%2FDC%20%26%20Friends"),
        (
            "https://x.example/{artist}/{title}",
            "https://x.example/AC%2FDC%20%26%20Friends/Hell%27s%20Bells",
        ),
        ("https://x.example/?a={album}&l={label}", "https://x.example/?a=Back%20in%20Black&l="),
        ("https://x.example/{unknown}/{genre}", "https://x.example/{unknown}/{genre}"),
        ("https://x.example/{title.__class__}", "https://x.example/{title.__class__}"),
    ],
)
def test_qr_template_url_encodes_values(template: str, expected: str) -> None:
    track = ReceiptTrack(
        title="Hell's Bells", artist="AC/DC & Friends", album="Back in Black", genre="Rock"
    )
    layout = ReceiptLayout(qr_mode=QrMode.TEMPLATE, qr_url=template)
    assert build_qr_url(layout, (track,)) == expected


def test_qr_template_uses_first_track_and_fixed_url_is_unchanged() -> None:
    layout = ReceiptLayout(qr_mode=QrMode.TEMPLATE, qr_url="https://x.example/?q={title}")
    assert build_qr_url(layout, (TRACK, OTHER)) == "https://x.example/?q=Strobe"
    fixed = ReceiptLayout(qr_mode=QrMode.FIXED, qr_url="https://x.example/{title}")
    assert build_qr_url(fixed, (TRACK,)) == "https://x.example/{title}"


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("{event} on {date} at {time}", "Night on 2026-12-04 at 23:05"),
        ("{unknown} {0} {}", "{unknown} {0} {}"),
        ("{event.__class__} {date!r} {date:>20}", "{event.__class__} {date!r} {date:>20}"),
        ("{{date}}", "{2026-12-04}"),
        ("no placeholders", "no placeholders"),
    ],
)
def test_text_placeholders_are_substituted_safely(template: str, expected: str) -> None:
    values = {"date": "2026-12-04", "time": "23:05", "event": "Night"}
    assert fill_text_placeholders(template, values) == expected


def test_placeholders_in_header_are_expanded_when_rendering() -> None:
    receipt = content(TRACK, event="E " * 80)
    unknown = height(ReceiptLayout(header_text="{unknown}"), receipt)
    expanded = height(ReceiptLayout(header_text="{event}"), receipt)
    assert expanded > unknown


def test_date_and_clock_formats_do_not_crash() -> None:
    receipt = content(TRACK)
    base = ReceiptLayout(header_text="{date} {time}")
    for layout in (
        replace(base, clock_24h=False, date_format="%d.%m.%Y"),
        replace(base, date_format="%Q %"),
        replace(base, date_format=""),
    ):
        assert render_receipt(receipt, layout).mode == "1"


@pytest.mark.parametrize("logo_mode", list(LogoMode))
@pytest.mark.parametrize("invert", [False, True])
@pytest.mark.parametrize("source_mode", ["RGB", "L", "RGBA", "P", "1"])
def test_prepare_logo_returns_one_bit_of_requested_width(
    logo_mode: LogoMode, invert: bool, source_mode: str
) -> None:
    result = prepare_logo(make_gradient_logo(source_mode), width=120, mode=logo_mode, invert=invert)
    assert result.mode == "1"
    assert result.width == 120
    assert result.height == 60


def test_logo_threshold_and_invert_move_black_and_white() -> None:
    logo = make_gradient_logo()
    normal = prepare_logo(logo, width=100, threshold=128)
    inverted = prepare_logo(logo, width=100, threshold=128, invert=True)
    low = prepare_logo(logo, width=100, threshold=30)
    assert normal.getpixel((5, 5)) == 0
    assert normal.getpixel((95, 5)) == 255
    assert inverted.getpixel((5, 5)) == 255
    assert inverted.getpixel((95, 5)) == 0
    assert dark_pixels(low) < dark_pixels(normal)


def test_dither_produces_mixed_pixels_where_threshold_does_not() -> None:
    grey = Image.new("L", (64, 64), 168)
    dithered = prepare_logo(grey, width=64, mode=LogoMode.DITHER)
    thresholded = prepare_logo(grey, width=64, mode=LogoMode.THRESHOLD)
    assert 0 < dark_pixels(dithered) < 64 * 64
    assert dark_pixels(thresholded) == 0


def test_transparent_logo_background_is_white() -> None:
    logo = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
    assert dark_pixels(prepare_logo(logo, width=50)) == 0


@pytest.mark.parametrize("percent", [10, 60, 100])
def test_logo_in_receipt_keeps_paper_width_and_adds_height(percent: int) -> None:
    receipt = content(TRACK)
    layout = ReceiptLayout(logo=make_gradient_logo(), logo_width_percent=percent)
    image = render_receipt(receipt, layout)
    assert image.mode == "1"
    assert image.width == PAPER_58MM_DOTS
    assert image.height > height(ReceiptLayout(), receipt)


def test_larger_logo_percentage_is_taller() -> None:
    receipt = content(TRACK)
    logo = make_gradient_logo()
    small = height(ReceiptLayout(logo=logo, logo_width_percent=20), receipt)
    large = height(ReceiptLayout(logo=logo, logo_width_percent=80), receipt)
    assert small < large


@pytest.mark.parametrize(
    "title",
    [
        "Καλημέρα κόσμε",
        "Привет, мир",
        "日本語のタイトル",
        "Emoji \U0001f600 and ​zero width",
        "Tab\tand\x00control\x07chars",
        "",
    ],
)
def test_non_latin_and_odd_titles_do_not_crash(title: str) -> None:
    track = ReceiptTrack(title=title, artist=title, album=title)
    layout = ReceiptLayout(
        fields=frozenset(TrackField),
        header_text=title,
        footer_text=title,
        qr_mode=QrMode.TEMPLATE,
        qr_url="https://x.example/?q={title}",
    )
    image = render_receipt(content(track, track, event=title), layout)
    assert image.mode == "1"
    assert image.width == PAPER_58MM_DOTS


@pytest.mark.parametrize("text", ["Привет", "Καλημέρα"])
def test_bundled_font_covers_greek_and_cyrillic(text: str) -> None:
    font = load_font(28)
    missing = bytes(font.getmask("\U0010ffff"))
    for char in text:
        assert bytes(font.getmask(char)) != missing


def test_package_data_contains_both_fonts_and_license() -> None:
    fonts = resources.files("track_id_printer.ticket") / "fonts"
    assert (fonts / "IBMPlexSans-Regular.ttf").is_file()
    assert (fonts / "IBMPlexSans-Bold.ttf").is_file()
    assert (fonts / "IBM-Plex-LICENSE.txt").is_file()


def test_example_receipt_can_be_written_and_reopened(tmp_path: Path) -> None:
    track = replace(TRACK, album="Album", bpm=128.0, key="8A", year=2020)
    layout = ReceiptLayout(
        logo=make_gradient_logo(),
        header_text="{event}\n{date}",
        footer_text="Thank you",
        fields=frozenset(TrackField),
        qr_mode=QrMode.TEMPLATE,
        qr_url="https://example.org/search?q={artist}+{title}",
    )
    image = render_receipt(content(track, OTHER, event="Test Night"), layout)
    path = tmp_path / "example.png"
    image.save(path)
    with Image.open(path) as reopened:
        assert reopened.size == image.size
        assert reopened.mode == "1"


# --- Tracklist receipt ---------------------------------------------------------------------


def tracklist_entries(count: int) -> list[TracklistEntry]:
    return [
        TracklistEntry(datetime(2026, 12, 4, 23, 59 - i), f"Track {i}", f"Artist {i}")
        for i in range(count)
    ]


@pytest.mark.parametrize("width", [PAPER_58MM_DOTS, PAPER_80MM_DOTS])
def test_tracklist_is_one_bit_and_paper_wide(width: int) -> None:
    layout = ReceiptLayout(paper_width_dots=width, header_text="{event}", footer_text="Thanks")
    image = render_tracklist(tracklist_entries(3), layout, 10, event_name="Example Night")
    assert image.mode == "1"
    assert image.width == width
    assert image.getextrema() == (0, 255)  # Something is printed and the paper is not black.


def test_tracklist_grows_with_entries() -> None:
    layout = ReceiptLayout()
    heights = [render_tracklist(tracklist_entries(n), layout, 20).height for n in (1, 3, 6)]
    assert heights == sorted(heights)
    assert len(set(heights)) == 3


def test_tracklist_is_cut_to_the_length() -> None:
    layout = ReceiptLayout()
    short = render_tracklist(tracklist_entries(3), layout, 3)
    cut = render_tracklist(tracklist_entries(8), layout, 3)
    assert cut.tobytes() == short.tobytes()


def test_tracklist_wraps_long_titles_inside_the_margins() -> None:
    layout = ReceiptLayout()
    entries = [TracklistEntry(NOW, LONG_TITLE, LONG_TITLE)]
    image = render_tracklist(entries, layout, 10)
    assert image.width == layout.paper_width_dots
    right = image.crop((image.width - layout.margin, 0, image.width, image.height))
    assert right.getextrema() == (255, 255)


def test_tracklist_header_uses_placeholders() -> None:
    plain = render_tracklist(tracklist_entries(3), ReceiptLayout(), 10)
    with_header = render_tracklist(
        tracklist_entries(3), ReceiptLayout(header_text="{event}"), 10, event_name="Example Night"
    )
    assert with_header.height > plain.height


def test_tracklist_needs_entries_and_a_valid_length() -> None:
    with pytest.raises(ValueError, match="at least one"):
        render_tracklist([], ReceiptLayout(), 10)
    for length in (2, 21):
        with pytest.raises(ValueError, match="length"):
            render_tracklist(tracklist_entries(3), ReceiptLayout(), length)


def test_text_receipt_has_paper_width_and_grows_with_its_content() -> None:
    layout = ReceiptLayout()
    short = render_text_receipt(["Heading"], layout)
    lines = credentials_receipt_lines("track-id-printer-AB12", "abcd-efgh-jkmn-pqrs")
    full = render_text_receipt(lines, layout)
    assert short.size[0] == full.size[0] == layout.paper_width_dots
    assert full.mode == "1"
    assert full.height > short.height
    # A password wider than the paper is wrapped instead of cut off.
    wide = render_text_receipt(["Setup", "", "Password", "x" * 80], layout)
    assert wide.height > render_text_receipt(["Setup", "", "Password", "x"], layout).height


def test_text_receipt_appends_a_qr_code_with_caption() -> None:
    layout = ReceiptLayout()
    lines = credentials_receipt_lines("track-id-printer-AB12", "abcd-efgh-jkmn-pqrs")
    plain = render_text_receipt(lines, layout)
    with_qr = render_text_receipt(
        lines, layout, qr_data="WIFI:T:WPA;S:x;P:y;;", qr_caption="Scan to join the network"
    )
    assert with_qr.size[0] == plain.size[0]
    # A large code: at least half the paper width added below the text.
    assert with_qr.height - plain.height > layout.paper_width_dots // 2
    # Data that does not fit into a QR code is left out instead of failing.
    too_long = render_text_receipt(lines, layout, qr_data="x" * 5000)
    assert too_long.height == plain.height


def test_text_receipt_needs_a_line() -> None:
    with pytest.raises(ValueError, match="at least one"):
        render_text_receipt(["", " "], ReceiptLayout())


# ---------------------------------------------------------------------------
# Uploaded font and language of the fixed labels
# ---------------------------------------------------------------------------


def _font_file(name: str) -> bytes:
    return (resources.files("track_id_printer.ticket") / "fonts" / name).read_bytes()


def test_explicit_defaults_render_like_the_default_layout() -> None:
    receipt = content(TRACK, OTHER)
    plain = render_receipt(receipt, ReceiptLayout())
    explicit = render_receipt(receipt, ReceiptLayout(font_data=None, language="en"))
    assert plain.tobytes() == explicit.tobytes()


def test_uploaded_font_replaces_the_bundled_one_for_all_text() -> None:
    receipt = content(TRACK, OTHER)
    plain = render_receipt(receipt, ReceiptLayout())
    # The regular face also stands in for bold, so titles and the tag change.
    custom = render_receipt(receipt, ReceiptLayout(font_data=_font_file("IBMPlexSans-Regular.ttf")))
    assert custom.size[0] == plain.size[0]
    assert custom.tobytes() != plain.tobytes()
    assert load_font(20, data=_font_file("IBMPlexSans-Bold.ttf")).getlength("Ag") > 0


def test_uploaded_font_is_used_by_tracklist_and_text_receipt() -> None:
    data = _font_file("IBMPlexSans-Regular.ttf")
    entries = tracklist_entries(3)
    assert (
        render_tracklist(entries, ReceiptLayout(font_data=data), 10).tobytes()
        != render_tracklist(entries, ReceiptLayout(), 10).tobytes()
    )
    assert (
        render_text_receipt(["Heading"], ReceiptLayout(font_data=data)).tobytes()
        != render_text_receipt(["Heading"], ReceiptLayout()).tobytes()
    )


def test_german_labels_change_the_receipt_and_the_tracklist() -> None:
    track = ReceiptTrack(title="Strobe", artist="Example Artist", key="8A", year=2024)
    layout = ReceiptLayout(fields=frozenset({TrackField.KEY, TrackField.YEAR}))
    english = render_receipt(content(track), layout)
    german = render_receipt(content(track), replace(layout, language="de"))
    assert english.tobytes() != german.tobytes()
    entries = tracklist_entries(3)
    assert (
        render_tracklist(entries, ReceiptLayout(), 10).tobytes()
        != render_tracklist(entries, ReceiptLayout(language="de"), 10).tobytes()
    )


def test_unknown_language_is_rejected() -> None:
    with pytest.raises(ValueError, match="language"):
        ReceiptLayout(language="fr")
