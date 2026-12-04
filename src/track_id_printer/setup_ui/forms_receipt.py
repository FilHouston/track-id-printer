# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Forms of the receipt designer: one profile's settings and the profile list.

Like :mod:`track_id_printer.setup_ui.forms`, parsing only checks what the
schema cannot see; all limits come from :func:`validate_settings`. Profile
list actions raise :class:`ProfileError` with a message for the user.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Final, TypeVar

from track_id_printer.settings import (
    ReceiptProfile,
    Settings,
    validate_settings,
)
from track_id_printer.settings.schema import MAX_PROFILES
from track_id_printer.setup_ui.forms import FormResult, _judge, _Reader
from track_id_printer.ticket import LogoMode, QrMode, QrSize, TrackField

MAX_NAME_LENGTH: Final = 40
_LONG_TEXT_FIELDS: Final = ("header_text", "footer_text", "qr_url", "date_format")
_MAX_LONG_TEXT: Final = 600
_NAME_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")

TEXT_FIELDS: Final = (
    "logo_threshold",
    "logo_width_percent",
    "header_text",
    "footer_text",
    "event_name",
    "font",
    "title_size",
    "artist_size",
    "text_size",
    "date_format",
    "language",
    "qr_url",
)
CHECKBOXES: Final = ("logo_invert", "master_mark", "clock_24h", "qr_show_url")
CHOICES: Final = ("logo_mode", "qr_mode", "qr_size")
FIELD_CHECKBOXES: Final = tuple(f"field_{which.value}" for which in TrackField)
PROFILE_FIELDS: Final = (*TEXT_FIELDS, *CHECKBOXES, *CHOICES, *FIELD_CHECKBOXES)

_E = TypeVar("_E", bound=enum.Enum)


class ProfileError(ValueError):
    """A profile list action cannot be done; the message is shown to the user."""


def profile_values(profile: ReceiptProfile) -> dict[str, str]:
    """Form values for one profile."""
    values = {
        "logo_mode": profile.logo_mode.value,
        "logo_threshold": str(profile.logo_threshold),
        "logo_width_percent": str(profile.logo_width_percent),
        "logo_invert": "on" if profile.logo_invert else "",
        "header_text": profile.header_text,
        "footer_text": profile.footer_text,
        "event_name": profile.event_name,
        "master_mark": "on" if profile.master_mark else "",
        "font": profile.font,
        "title_size": str(profile.title_size),
        "artist_size": str(profile.artist_size),
        "text_size": str(profile.text_size),
        "date_format": profile.date_format,
        "clock_24h": "on" if profile.clock_24h else "",
        "language": profile.language,
        "qr_mode": profile.qr_mode.value,
        "qr_url": profile.qr_url,
        "qr_size": profile.qr_size.value,
        "qr_show_url": "on" if profile.qr_show_url else "",
    }
    for which in TrackField:
        values[f"field_{which.value}"] = "on" if which in profile.track_fields else ""
    return values


def find_profile(settings: Settings, name: str) -> int:
    """Return the index of the profile, or raise :class:`KeyError`."""
    for index, profile in enumerate(settings.receipt.profiles):
        if profile.name == name:
            return index
    raise KeyError(name)


def _choice(reader: _Reader, name: str, kind: type[_E], fallback: _E) -> _E:
    try:
        return kind(reader.text(name))
    except ValueError:
        options = ", ".join(str(item.value) for item in kind)
        reader.add_error(name, f"must be one of {options}")
        return fallback


def _multiline(reader: _Reader, name: str) -> str:
    """Read a text area value with LF line breaks and no surrounding blank space."""
    return reader.data.get(name, "").replace("\r\n", "\n").replace("\r", "\n").strip()


def apply_profile(current: Settings, name: str, data: Mapping[str, str]) -> FormResult:
    """Read the designer form into the profile called ``name``; raises :class:`KeyError` if unknown.

    Files are not part of this form; the logo and font of the profile stay as they are.
    """
    index = find_profile(current, name)
    old = current.receipt.profiles[index]
    reader = _Reader(data, (*CHECKBOXES, *FIELD_CHECKBOXES))
    for key in _LONG_TEXT_FIELDS:
        reader.values[key] = data.get(key, "")[:_MAX_LONG_TEXT]
    fields = frozenset(which for which in TrackField if reader.flag(f"field_{which.value}"))
    profile = replace(
        old,
        logo_mode=_choice(reader, "logo_mode", LogoMode, old.logo_mode),
        logo_threshold=reader.integer("logo_threshold", old.logo_threshold),
        logo_width_percent=reader.integer("logo_width_percent", old.logo_width_percent),
        logo_invert=reader.flag("logo_invert"),
        header_text=_multiline(reader, "header_text"),
        footer_text=_multiline(reader, "footer_text"),
        event_name=reader.text("event_name"),
        track_fields=fields,
        master_mark=reader.flag("master_mark"),
        font=reader.text("font"),
        title_size=reader.integer("title_size", old.title_size),
        artist_size=reader.integer("artist_size", old.artist_size),
        text_size=reader.integer("text_size", old.text_size),
        date_format=data.get("date_format", ""),
        clock_24h=reader.flag("clock_24h"),
        language=reader.text("language"),
        qr_mode=_choice(reader, "qr_mode", QrMode, old.qr_mode),
        qr_url=reader.text("qr_url"),
        qr_size=_choice(reader, "qr_size", QrSize, old.qr_size),
        qr_show_url=reader.flag("qr_show_url"),
    )
    profiles = (*current.receipt.profiles[:index], profile, *current.receipt.profiles[index + 1 :])
    candidate = replace(current, receipt=replace(current.receipt, profiles=profiles))
    prefix = f"receipt.profiles[{index}]."
    rename = {f"{prefix}{key}": key for key in (*TEXT_FIELDS, *CHOICES)}
    return _judge(reader, candidate, PROFILE_FIELDS, rename=rename)


# ---------------------------------------------------------------------------
# Profile list
# ---------------------------------------------------------------------------


def _checked_name(settings: Settings, raw: str, *, ignore: str | None = None) -> str:
    """Return the cleaned profile name or raise :class:`ProfileError`."""
    name = raw.strip()
    if not name:
        raise ProfileError("Enter a name for the profile.")
    if len(name) > MAX_NAME_LENGTH or _NAME_CONTROL.search(name):
        raise ProfileError(
            f"A profile name has 1 to {MAX_NAME_LENGTH} characters, no control ones."
        )
    taken = {p.name.casefold() for p in settings.receipt.profiles if p.name != ignore}
    if name.casefold() in taken:
        raise ProfileError(f"There is already a profile called {name!r}.")
    return name


def _check_room(settings: Settings) -> None:
    if len(settings.receipt.profiles) >= MAX_PROFILES:
        raise ProfileError(f"There can be at most {MAX_PROFILES} profiles. Delete one first.")


def _with_profiles(
    settings: Settings, profiles: tuple[ReceiptProfile, ...], **changes: str
) -> Settings:
    receipt = replace(settings.receipt, profiles=profiles, **changes)
    result = replace(settings, receipt=receipt)
    issues = validate_settings(result)
    if issues:
        raise ProfileError(str(issues[0]))
    return result


def replace_profile(settings: Settings, name: str, **changes: object) -> Settings:
    """Return settings in which the named profile has the given fields changed."""
    index = find_profile(settings, name)
    profiles = list(settings.receipt.profiles)
    profiles[index] = replace(profiles[index], **changes)  # type: ignore[arg-type]
    return _with_profiles(settings, tuple(profiles))


def create_profile(settings: Settings, raw_name: str) -> tuple[Settings, str]:
    """Add a profile with default layout; returns the settings and the new name."""
    _check_room(settings)
    name = _checked_name(settings, raw_name)
    profiles = (*settings.receipt.profiles, ReceiptProfile(name=name))
    return _with_profiles(settings, profiles), name


def duplicate_profile(settings: Settings, source: str, raw_name: str) -> tuple[Settings, str]:
    """Copy a profile; an empty name becomes ``<source> copy`` (numbered if taken)."""
    _check_room(settings)
    original = settings.receipt.profiles[find_profile(settings, source)]
    if raw_name.strip():
        name = _checked_name(settings, raw_name)
    else:
        name = _free_copy_name(settings, original.name)
    profiles = (*settings.receipt.profiles, replace(original, name=name))
    return _with_profiles(settings, profiles), name


def _free_copy_name(settings: Settings, source: str) -> str:
    taken = {p.name.casefold() for p in settings.receipt.profiles}
    number = 1
    while True:
        suffix = " copy" if number == 1 else f" copy {number}"
        name = f"{source[: MAX_NAME_LENGTH - len(suffix)].rstrip()}{suffix}"
        if name.casefold() not in taken:
            return name
        number += 1


def rename_profile(settings: Settings, source: str, raw_name: str) -> tuple[Settings, str]:
    """Rename a profile; the active profile stays active under its new name."""
    index = find_profile(settings, source)
    name = _checked_name(settings, raw_name, ignore=source)
    profiles = list(settings.receipt.profiles)
    profiles[index] = replace(profiles[index], name=name)
    active = name if settings.receipt.active_profile == source else settings.receipt.active_profile
    return _with_profiles(settings, tuple(profiles), active_profile=active), name


def delete_profile(settings: Settings, source: str) -> Settings:
    """Delete a profile that is not the active one."""
    index = find_profile(settings, source)
    if source == settings.receipt.active_profile:
        raise ProfileError("The active profile cannot be deleted. Activate another one first.")
    profiles = settings.receipt.profiles
    return _with_profiles(settings, (*profiles[:index], *profiles[index + 1 :]))


def activate_profile(settings: Settings, source: str) -> Settings:
    """Make a profile the one that is printed."""
    find_profile(settings, source)
    return _with_profiles(settings, settings.receipt.profiles, active_profile=source)


__all__ = [
    "CHECKBOXES",
    "CHOICES",
    "FIELD_CHECKBOXES",
    "MAX_NAME_LENGTH",
    "PROFILE_FIELDS",
    "TEXT_FIELDS",
    "ProfileError",
    "activate_profile",
    "apply_profile",
    "create_profile",
    "delete_profile",
    "duplicate_profile",
    "find_profile",
    "profile_values",
    "rename_profile",
    "replace_profile",
]
