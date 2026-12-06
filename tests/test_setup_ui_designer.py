# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the receipt designer: profiles, uploads, live preview and test print."""

# ruff: noqa: S106

from __future__ import annotations

from dataclasses import replace
from importlib import resources
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from setup_ui_helpers import Env, configured_settings, make_env, make_logged_in
from track_id_printer.settings import ReceiptProfile, ReceiptSettings, TracklistSettings
from track_id_printer.settings.schema import MAX_PROFILES
from track_id_printer.setup_ui import HookError
from track_id_printer.ticket import QrMode, TrackField

FONT_NAMES = ("IBMPlexSans-Regular.ttf", "IBMPlexSans-Bold.ttf")


def html_of(response) -> str:  # type: ignore[no-untyped-def]
    return str(response.get_data(as_text=True))


def image_bytes(fmt: str, size: tuple[int, int] = (40, 20)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, (30, 30, 30)).save(buffer, format=fmt)
    return buffer.getvalue()


def font_bytes(name: str = FONT_NAMES[0]) -> bytes:
    return (resources.files("track_id_printer.ticket") / "fonts" / name).read_bytes()


def assets(env: Env) -> list[str]:
    directory = env.store.assets_dir
    return sorted(p.name for p in directory.iterdir()) if directory.exists() else []


def upload(env: Env, path: str, field: str, content: bytes, name: str, profile: str = "Default"):  # type: ignore[no-untyped-def]
    token = env.token("/receipt")
    return env.client.post(
        path,
        data={"csrf_token": token, "profile": profile, field: (BytesIO(content), name)},
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def post_receipt(env: Env, path: str, data: dict[str, str], **kwargs: object):  # type: ignore[no-untyped-def]
    return env.post(path, data, token_from="/receipt", **kwargs)


def profile_form(**changes: str) -> dict[str, str]:
    """A complete, valid designer form for the default profile."""
    form = {
        "profile": "Default",
        "logo_mode": "threshold",
        "logo_threshold": "128",
        "logo_width_percent": "60",
        "header_text": "",
        "footer_text": "",
        "event_name": "",
        "field_album": "on",
        "master_mark": "on",
        "font": "default",
        "title_size": "28",
        "artist_size": "22",
        "text_size": "18",
        "date_format": "%Y-%m-%d",
        "clock_24h": "on",
        "language": "en",
        "qr_mode": "off",
        "qr_url": "",
        "qr_size": "medium",
        "qr_show_url": "on",
    }
    form.update(changes)
    return form


def profiles_of(env: Env) -> dict[str, ReceiptProfile]:
    return {p.name: p for p in env.settings().receipt.profiles}


# ---------------------------------------------------------------------------
# Access and security
# ---------------------------------------------------------------------------

POSTS = (
    "/receipt",
    "/receipt/profiles/new",
    "/receipt/profiles/rename",
    "/receipt/profiles/duplicate",
    "/receipt/profiles/delete",
    "/receipt/profiles/activate",
    "/receipt/logo",
    "/receipt/logo/remove",
    "/receipt/font",
    "/receipt/font/remove",
    "/receipt/test-print",
    "/receipt/preview.png",
)


@pytest.mark.parametrize(
    "path", ["/receipt", "/receipt/preview.png", "/receipt/preview.png?kind=tracklist"]
)
def test_designer_get_routes_need_a_login(tmp_path: Path, path: str) -> None:
    env = make_env(tmp_path)
    response = env.client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


@pytest.mark.parametrize("path", POSTS)
def test_designer_posts_need_a_login(tmp_path: Path, path: str) -> None:
    env = make_env(tmp_path)
    response = env.post(path, {"profile": "Default", "new_name": "x"})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert env.hooks.calls == ["note_activity"]
    assert assets(env) == []


@pytest.mark.parametrize("path", POSTS)
def test_designer_posts_need_a_csrf_token(tmp_path: Path, path: str) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    assert env.client.post(path, data={"profile": "Default", "new_name": "x"}).status_code == 403
    wrong = env.client.post(path, data={"csrf_token": "nope", "profile": "Default"})
    assert wrong.status_code == 403
    assert env.settings() == before
    assert "test_print" not in env.hooks.calls


def test_designer_page_renders_without_inline_code_or_external_resources(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    html = html_of(env.client.get("/receipt"))
    assert "<style" not in html
    assert " style=" not in html
    assert "https://" not in html
    assert " onclick=" not in html
    scripts = [line for line in html.splitlines() if "<script" in line]
    assert all('src="/static/app.js"' in line for line in scripts)
    assert "Preview" in html
    assert "SVG is not supported" in html
    assert "{date}, {time}, {event}" in html
    assert "{artist}, {title}, {album} and {label}" in html


def test_unknown_profile_is_not_found(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    assert env.client.get("/receipt?profile=Nope").status_code == 404
    assert env.client.get("/receipt/preview.png?profile=Nope").status_code == 404
    assert post_receipt(env, "/receipt", profile_form(profile="Nope")).status_code == 404
    assert post_receipt(env, "/receipt/profiles/delete", {"profile": "Nope"}).status_code == 404


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------


def test_create_profile_and_show_it(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = post_receipt(env, "/receipt/profiles/new", {"new_name": "  Night  "})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/receipt?profile=Night")
    assert set(profiles_of(env)) == {"Default", "Night"}
    assert profiles_of(env)["Night"] == ReceiptProfile(name="Night")
    assert env.hooks.calls.count("settings_changed") == 1
    page = html_of(env.client.get("/receipt?profile=Night"))
    assert 'Profile "Night"' in page


@pytest.mark.parametrize("name", ["", "   ", "Default", "default", "x" * 41, "bad\x07name"])
def test_create_profile_rejects_bad_names(tmp_path: Path, name: str) -> None:
    env = make_logged_in(tmp_path)
    response = post_receipt(env, "/receipt/profiles/new", {"new_name": name}, follow_redirects=True)
    assert response.status_code == 200
    assert 'class="notice error"' in html_of(response)
    assert list(profiles_of(env)) == ["Default"]


def test_profile_limit(tmp_path: Path) -> None:
    profiles = tuple(ReceiptProfile(name=f"P{n}") for n in range(MAX_PROFILES))
    settings = replace(
        configured_settings(), receipt=ReceiptSettings(profiles=profiles, active_profile="P0")
    )
    env = make_logged_in(tmp_path, settings)
    page = html_of(env.client.get("/receipt"))
    assert "the most there can be" in page
    for path, data in (
        ("/receipt/profiles/new", {"new_name": "Extra"}),
        ("/receipt/profiles/duplicate", {"profile": "P0"}),
    ):
        response = post_receipt(env, path, data, follow_redirects=True)
        assert "at most 20 profiles" in html_of(response)
    assert len(profiles_of(env)) == MAX_PROFILES


def test_rename_keeps_the_active_profile_active(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = post_receipt(
        env, "/receipt/profiles/rename", {"profile": "Default", "new_name": "Main"}
    )
    assert response.headers["Location"].endswith("/receipt?profile=Main")
    settings = env.settings()
    assert [p.name for p in settings.receipt.profiles] == ["Main"]
    assert settings.receipt.active_profile == "Main"


def test_rename_to_an_existing_name_fails(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    post_receipt(env, "/receipt/profiles/new", {"new_name": "Night"})
    response = post_receipt(
        env,
        "/receipt/profiles/rename",
        {"profile": "Night", "new_name": "default"},
        follow_redirects=True,
    )
    assert "already a profile" in html_of(response)
    assert set(profiles_of(env)) == {"Default", "Night"}


def test_duplicate_copies_the_layout(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    post_receipt(env, "/receipt", profile_form(header_text="Hello {event}", title_size="30"))
    post_receipt(env, "/receipt/profiles/duplicate", {"profile": "Default", "new_name": "Second"})
    copy = profiles_of(env)["Second"]
    assert copy == replace(profiles_of(env)["Default"], name="Second")
    assert copy.header_text == "Hello {event}"
    # Without a name the copy gets a free one.
    post_receipt(env, "/receipt/profiles/duplicate", {"profile": "Default"})
    post_receipt(env, "/receipt/profiles/duplicate", {"profile": "Default"})
    assert {"Default copy", "Default copy 2"} <= set(profiles_of(env))
    assert env.settings().receipt.active_profile == "Default"


def test_activate_and_delete(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    post_receipt(env, "/receipt/profiles/new", {"new_name": "Night"})
    # The active profile cannot be deleted.
    refused = post_receipt(
        env, "/receipt/profiles/delete", {"profile": "Default"}, follow_redirects=True
    )
    assert "cannot be deleted" in html_of(refused)
    assert "Default" in profiles_of(env)
    post_receipt(env, "/receipt/profiles/activate", {"profile": "Night"})
    assert env.settings().receipt.active_profile == "Night"
    post_receipt(env, "/receipt/profiles/delete", {"profile": "Default"})
    assert list(profiles_of(env)) == ["Night"]
    only = post_receipt(
        env, "/receipt/profiles/delete", {"profile": "Night"}, follow_redirects=True
    )
    assert "cannot be deleted" in html_of(only)
    assert list(profiles_of(env)) == ["Night"]


def test_delete_removes_unused_assets_but_keeps_shared_ones(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    upload(env, "/receipt/logo", "logo", image_bytes("PNG"), "a.png")
    post_receipt(env, "/receipt/profiles/duplicate", {"profile": "Default", "new_name": "Copy"})
    post_receipt(env, "/receipt/profiles/activate", {"profile": "Copy"})
    shared = profiles_of(env)["Default"].logo_file
    assert shared is not None
    post_receipt(env, "/receipt/profiles/delete", {"profile": "Default"})
    assert assets(env) == [shared]
    # Own logo for the remaining profile, the shared file is no longer used.
    upload(env, "/receipt/logo", "logo", image_bytes("JPEG"), "b.jpg", profile="Copy")
    assert assets(env) == [profiles_of(env)["Copy"].logo_file]


# ---------------------------------------------------------------------------
# Saving the layout
# ---------------------------------------------------------------------------


def test_save_layout_stores_every_field(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    form = profile_form(
        logo_mode="dither",
        logo_threshold="90",
        logo_width_percent="40",
        logo_invert="on",
        header_text="Welcome\r\n{event} on {date}",
        footer_text="Bye {time}",
        event_name="Example Night",
        field_bpm="on",
        field_year="on",
        title_size="30",
        artist_size="20",
        text_size="16",
        date_format="%d.%m.%Y",
        language="de",
        qr_mode="template",
        qr_url="http://example.invalid/?q={artist}+{title}",
        qr_size="large",
    )
    del form["clock_24h"], form["master_mark"], form["qr_show_url"], form["field_album"]
    response = post_receipt(env, "/receipt", form)
    assert response.status_code == 302
    profile = profiles_of(env)["Default"]
    assert profile.logo_mode.value == "dither"
    assert (profile.logo_threshold, profile.logo_width_percent, profile.logo_invert) == (
        90,
        40,
        True,
    )
    assert profile.header_text == "Welcome\n{event} on {date}"
    assert profile.footer_text == "Bye {time}"
    assert profile.event_name == "Example Night"
    assert profile.track_fields == frozenset({TrackField.BPM, TrackField.YEAR})
    assert (profile.title_size, profile.artist_size, profile.text_size) == (30, 20, 16)
    assert profile.date_format == "%d.%m.%Y"
    assert (profile.clock_24h, profile.master_mark, profile.qr_show_url) == (False, False, False)
    assert profile.language == "de"
    assert profile.qr_mode is QrMode.TEMPLATE
    assert profile.qr_url == "http://example.invalid/?q={artist}+{title}"
    assert profile.qr_size.value == "large"
    page = html_of(env.client.get("/receipt"))
    assert "Welcome\n{event} on {date}" in page
    assert env.hooks.calls.count("settings_changed") == 1


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"logo_threshold": "300"}, "logo_threshold"),
        ({"logo_width_percent": "0"}, "logo_width_percent"),
        ({"title_size": "5"}, "title_size"),
        ({"text_size": "abc"}, "text_size"),
        ({"font": "comic"}, "font"),
        ({"language": "fr"}, "language"),
        ({"logo_mode": "blur"}, "logo_mode"),
        ({"qr_mode": "fixed", "qr_url": "ftp://example.invalid"}, "qr_url"),
        ({"qr_mode": "template", "qr_url": "http://example.invalid/{nope}"}, "qr_url"),
        ({"date_format": ""}, "date_format"),
        ({"header_text": "x\n" * 12}, "header_text"),
        ({"event_name": "x" * 101}, "event_name"),
    ],
)
def test_invalid_layout_is_not_saved_and_shows_the_field(
    tmp_path: Path, changes: dict[str, str], field: str
) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    response = post_receipt(env, "/receipt", profile_form(**changes))
    assert response.status_code == 422
    page = html_of(response)
    assert "Nothing was saved" in page
    assert f'id="{field}-error"' in page
    assert env.settings() == before
    assert "settings_changed" not in env.hooks.calls


def test_failed_save_keeps_what_was_typed(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = post_receipt(env, "/receipt", profile_form(header_text="Keep me", title_size="1000"))
    page = html_of(response)
    assert "Keep me" in page
    assert 'value="1000"' in page


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("fmt", "suffix"), [("PNG", ".png"), ("JPEG", ".jpg")])
def test_logo_upload_stores_a_unique_name_from_the_content(
    tmp_path: Path, fmt: str, suffix: str
) -> None:
    env = make_logged_in(tmp_path)
    # The client name is ignored, whatever it claims.
    response = upload(env, "/receipt/logo", "logo", image_bytes(fmt), "photo.exe")
    assert "Logo uploaded." in html_of(response)
    name = profiles_of(env)["Default"].logo_file
    assert name is not None
    assert name.startswith("logo-")
    assert name.endswith(suffix)
    assert assets(env) == [name]
    assert (env.store.assets_dir / name).read_bytes() == image_bytes(fmt)
    assert env.hooks.calls.count("settings_changed") == 1


def test_new_logo_replaces_the_old_file(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    upload(env, "/receipt/logo", "logo", image_bytes("PNG"), "a.png")
    first = profiles_of(env)["Default"].logo_file
    upload(env, "/receipt/logo", "logo", image_bytes("JPEG"), "b.jpg")
    second = profiles_of(env)["Default"].logo_file
    assert second is not None
    assert first != second
    assert assets(env) == [second]


def test_logo_remove_deletes_the_file(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    upload(env, "/receipt/logo", "logo", image_bytes("PNG"), "a.png")
    assert len(assets(env)) == 1
    post_receipt(env, "/receipt/logo/remove", {"profile": "Default"})
    assert profiles_of(env)["Default"].logo_file is None
    assert assets(env) == []


def test_unreferenced_leftovers_are_cleaned_up_but_foreign_files_are_not(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    directory = env.store.assets_dir
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "old-logo.png").write_bytes(b"x")
    (directory / "notes.txt").write_text("keep")
    upload(env, "/receipt/logo", "logo", image_bytes("PNG"), "a.png")
    names = assets(env)
    assert "old-logo.png" not in names
    assert "notes.txt" in names


@pytest.mark.parametrize(
    ("content", "name", "message"),
    [
        (b"", "empty.png", "Choose a file"),
        (b"not an image at all", "fake.png", "not a usable PNG or JPEG"),
        (image_bytes("PNG")[:60], "cut.png", "not a usable PNG or JPEG"),
        (image_bytes("GIF"), "anim.png", "not a usable PNG or JPEG"),
        (image_bytes("BMP"), "bitmap.jpg", "not a usable PNG or JPEG"),
        (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"></svg>',
            "l.svg",
            "SVG logos are not supported",
        ),
        (b"\x00" * (1024 * 1024 + 1), "big.png", "larger than"),
        (image_bytes("PNG", (2001, 2001)), "huge.png", "more than 4 million pixels"),
    ],
)
def test_bad_logo_uploads_are_rejected_without_side_effects(
    tmp_path: Path, content: bytes, name: str, message: str
) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    response = upload(env, "/receipt/logo", "logo", content, name)
    assert message in html_of(response)
    assert env.settings() == before
    assert assets(env) == []
    assert "settings_changed" not in env.hooks.calls


def test_logo_upload_without_a_file_field(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = post_receipt(env, "/receipt/logo", {"profile": "Default"}, follow_redirects=True)
    assert "Choose a file" in html_of(response)
    assert assets(env) == []


@pytest.mark.parametrize(
    "name",
    [
        "../../etc/passwd",
        "..\\..\\evil.png",
        "/abs/path.png",
        "a/b/c.png",
        "ünï.png",
        ".hidden",
        "x" * 300 + ".png",
    ],
)
def test_client_file_names_never_reach_the_file_system(tmp_path: Path, name: str) -> None:
    env = make_logged_in(tmp_path)
    upload(env, "/receipt/logo", "logo", image_bytes("PNG"), name)
    stored = profiles_of(env)["Default"].logo_file
    assert stored is not None
    assert stored.startswith("logo-")
    assert assets(env) == [stored]
    outside = sorted(p.name for p in tmp_path.iterdir())
    assert outside == ["assets", "settings.json"]


def test_font_upload_ttf_and_removal(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = upload(env, "/receipt/font", "font", font_bytes(), "My Font.TTF")
    assert "Font uploaded." in html_of(response)
    name = profiles_of(env)["Default"].font_file
    assert name is not None
    assert name.startswith("font-")
    assert name.endswith(".ttf")
    assert assets(env) == [name]
    post_receipt(env, "/receipt/font/remove", {"profile": "Default"})
    assert profiles_of(env)["Default"].font_file is None
    assert assets(env) == []


def test_font_changes_the_preview(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    plain = env.client.get("/receipt/preview.png").data
    upload(env, "/receipt/font", "font", font_bytes(), "f.ttf")
    custom = env.client.get("/receipt/preview.png").data
    assert plain != custom


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "Choose a file"),
        (b"plain text", "not a TrueType"),
        (b"\x00\x01\x00\x00" + b"\x00" * 40, "cannot be loaded"),
        (b"OTTO" + b"\x00" * 40, "cannot be loaded"),
        (b"ttcf" + b"\x00" * 40, "not a TrueType"),
        (font_bytes()[:200], "cannot be loaded"),
        (font_bytes() + b"\x00" * (2 * 1024 * 1024), "larger than"),
    ],
)
def test_bad_font_uploads_are_rejected_without_side_effects(
    tmp_path: Path, content: bytes, message: str
) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    response = upload(env, "/receipt/font", "font", content, "f.ttf")
    assert message in html_of(response)
    assert env.settings() == before
    assert assets(env) == []


def test_png_renamed_to_ttf_is_not_a_font(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = upload(env, "/receipt/font", "font", image_bytes("PNG"), "f.ttf")
    assert "not a TrueType" in html_of(response)
    assert assets(env) == []


def test_total_asset_size_is_limited(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    names = [f"P{n}" for n in range(8)]
    for name in names:
        post_receipt(env, "/receipt/profiles/new", {"new_name": name})
    big_logo = BytesIO()
    Image.effect_noise((1000, 1000), 100).save(big_logo, format="PNG")
    assert 800_000 < len(big_logo.getvalue()) < 1024 * 1024
    refused = ""
    for name in names:
        response = upload(env, "/receipt/logo", "logo", big_logo.getvalue(), "n.png", profile=name)
        text = html_of(response)
        if "together may use 6 MiB" in text:
            refused = name
            break
    assert refused
    assert profiles_of(env)[refused].logo_file is None
    assert sum(p.stat().st_size for p in env.store.assets_dir.iterdir()) <= 6 * 1024 * 1024


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


def png_of(response) -> Image.Image:  # type: ignore[no-untyped-def]
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    image = Image.open(BytesIO(response.data))
    image.load()
    return image


def test_preview_is_a_png_of_the_paper_width_and_not_cached(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.client.get("/receipt/preview.png")
    image = png_of(response)
    assert image.size[0] == 384
    assert image.mode == "1"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_preview_follows_the_paper_width_of_the_printer(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    form = {
        "transport": "bluetooth",
        "bluetooth_channel": "1",
        "paper_width_mm": "80",
        "serial_speed_baud": "9600",
        "feed_lines": "4",
    }
    assert env.post("/printer", form, token_from="/printer").status_code == 302
    assert png_of(env.client.get("/receipt/preview.png")).size[0] == 576


def test_preview_shows_sample_content_with_the_master_mark(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    with_mark = png_of(post_receipt(env, "/receipt/preview.png", profile_form()))
    form = profile_form()
    del form["master_mark"]  # an unchecked box is not sent
    without = png_of(post_receipt(env, "/receipt/preview.png", form))
    assert with_mark.height > without.height


def test_preview_of_a_draft_changes_without_saving(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    before = env.settings()
    saved = png_of(env.client.get("/receipt/preview.png"))
    draft = png_of(
        post_receipt(
            env,
            "/receipt/preview.png",
            profile_form(header_text="A header line\nand another", event_name="Example Night"),
        )
    )
    assert draft.size[0] == saved.size[0]
    assert draft.height > saved.height
    bigger = png_of(post_receipt(env, "/receipt/preview.png", profile_form(title_size="40")))
    assert bigger.height > saved.height
    with_qr = png_of(
        post_receipt(
            env,
            "/receipt/preview.png",
            profile_form(qr_mode="template", qr_url="http://example.invalid/?q={artist}"),
        )
    )
    assert with_qr.height > saved.height
    # Nothing was written and the saved profile is unchanged.
    assert env.settings() == before
    assert "settings_changed" not in env.hooks.calls


def test_preview_of_an_invalid_draft_explains_the_problem(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = post_receipt(env, "/receipt/preview.png", profile_form(title_size="1"))
    assert response.status_code == 422
    assert response.mimetype == "text/plain"
    assert "title_size" in response.get_data(as_text=True)


def test_preview_uses_the_named_saved_profile(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    post_receipt(env, "/receipt/profiles/new", {"new_name": "Big"})
    post_receipt(env, "/receipt", profile_form(profile="Big", title_size="48"))
    default = png_of(env.client.get("/receipt/preview.png?profile=Default"))
    big = png_of(env.client.get("/receipt/preview.png?profile=Big"))
    assert big.height > default.height


def test_preview_shows_the_uploaded_logo(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    plain = png_of(env.client.get("/receipt/preview.png"))
    upload(env, "/receipt/logo", "logo", image_bytes("PNG", (200, 100)), "a.png")
    with_logo = png_of(env.client.get("/receipt/preview.png"))
    assert with_logo.height > plain.height
    # The conversion settings of a draft apply to the logo.
    inverted = png_of(post_receipt(env, "/receipt/preview.png", profile_form(logo_invert="on")))
    assert inverted.tobytes() != with_logo.tobytes()


def test_tracklist_preview_only_when_the_feature_is_on(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    assert env.client.get("/receipt/preview.png?kind=tracklist").status_code == 404
    assert "preview-tracklist" not in html_of(env.client.get("/receipt"))
    settings = replace(configured_settings(), tracklist=TracklistSettings(enabled=True, length=5))
    other = make_logged_in(tmp_path / "second", settings)
    image = png_of(other.client.get("/receipt/preview.png?kind=tracklist"))
    assert image.size[0] == 384
    assert "preview-tracklist" in html_of(other.client.get("/receipt"))
    longer = replace(settings, tracklist=TracklistSettings(enabled=True, length=12))
    third = make_logged_in(tmp_path / "third", longer)
    assert png_of(third.client.get("/receipt/preview.png?kind=tracklist")).height > image.height


def test_preview_rejects_an_unknown_kind(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    assert env.client.get("/receipt/preview.png?kind=other").status_code == 404


def test_page_points_the_preview_at_the_profile(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    post_receipt(env, "/receipt/profiles/new", {"new_name": "My Night"})
    page = html_of(env.client.get("/receipt?profile=My+Night"))
    assert "/receipt/preview.png?profile=My+Night" in page
    assert "data-preview-form" in page


# ---------------------------------------------------------------------------
# Test print
# ---------------------------------------------------------------------------


def test_test_print_calls_the_hook(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = post_receipt(
        env, "/receipt/test-print", {"profile": "Default"}, follow_redirects=True
    )
    assert env.hooks.calls.count("test_print") == 1
    assert "Test print started" in html_of(response)


def test_test_print_failure_is_shown(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.hooks.fail["test_print"] = HookError("printer is not connected")
    response = post_receipt(
        env, "/receipt/test-print", {"profile": "Default"}, follow_redirects=True
    )
    assert "printer is not connected" in html_of(response)
    assert "Test print started" not in html_of(response)


def test_test_print_button_says_it_prints_the_saved_active_profile(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    assert "<strong>saved</strong> active profile" in html_of(env.client.get("/receipt"))


def test_navigation_and_home_link_to_the_designer(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    home = html_of(env.client.get("/"))
    assert 'href="/receipt"' in home
    assert "live preview" in home
    page = html_of(env.client.get("/receipt"))
    assert 'href="/receipt" aria-current="page"' in page
