# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Export and import of all settings as one JSON document.

An export contains every setting except passwords and secrets (admin password
hash, access point password, Wi-Fi passwords). Logo and fonts can be embedded
as Base64. An import is validated completely before anything is written, and
:func:`commit_import` writes the settings last, so a failed import never
replaces a working configuration.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
from typing import Any, Final

from PIL import Image, ImageFont, UnidentifiedImageError

from track_id_printer.settings.migrations import MigrationError, migrate_document
from track_id_printer.settings.schema import (
    FONT_SUFFIXES,
    LOGO_IMAGE_FORMATS,
    LOGO_SUFFIXES,
    SCHEMA_VERSION,
    Settings,
    SettingsIssue,
    SettingsValidationError,
    asset_name_problem,
    decode_settings,
    ensure_valid,
    settings_to_dict,
)
from track_id_printer.settings.storage import SettingsStore

EXPORT_FORMAT: Final = "track-id-printer-settings"
MAX_LOGO_BYTES: Final = 1024 * 1024
MAX_FONT_BYTES: Final = 2 * 1024 * 1024
MAX_ASSETS_BYTES: Final = 6 * 1024 * 1024
MAX_IMPORT_BYTES: Final = 12 * 1024 * 1024
"""Base64 inflates the assets by a third; this leaves room for the settings."""
MAX_LOGO_PIXELS: Final = 4_000_000


class TransferError(ValueError):
    """An import document is unusable as a whole (not one of the field-level issues)."""


@dataclass(frozen=True, slots=True)
class ExportResult:
    """The export document and what could not be embedded."""

    document: dict[str, Any]
    warnings: tuple[str, ...] = ()

    def to_json(self) -> str:
        """Serialise the document."""
        return json.dumps(self.document, indent=2, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class ImportResult:
    """Validated settings and assets, ready for :func:`commit_import`."""

    settings: Settings
    assets: Mapping[str, bytes]
    warnings: tuple[str, ...] = ()


def referenced_assets(settings: Settings) -> tuple[str, ...]:
    """File names of logos and fonts that the profiles refer to, without duplicates."""
    names: dict[str, None] = {}
    for profile in settings.receipt.profiles:
        for name in (profile.logo_file, profile.font_file):
            if name is not None:
                names[name] = None
    return tuple(names)


def _size_limit(name: str) -> int:
    return MAX_FONT_BYTES if name.lower().endswith(FONT_SUFFIXES) else MAX_LOGO_BYTES


def export_settings(
    settings: Settings, *, assets_dir: Path | None = None, include_assets: bool = False
) -> ExportResult:
    """Build the export document; assets that are missing or too large are skipped."""
    document: dict[str, Any] = {
        "format": EXPORT_FORMAT,
        "schema_version": SCHEMA_VERSION,
        "settings": settings_to_dict(settings, include_secrets=False),
    }
    warnings: list[str] = []
    if include_assets and assets_dir is not None:
        assets: dict[str, str] = {}
        total = 0
        for name in referenced_assets(settings):
            try:
                data = (assets_dir / name).read_bytes()
            except OSError as error:
                warnings.append(f"asset {name} not embedded: {error.strerror or error}")
                continue
            if len(data) > _size_limit(name) or total + len(data) > MAX_ASSETS_BYTES:
                warnings.append(f"asset {name} not embedded: too large")
                continue
            total += len(data)
            assets[name] = base64.b64encode(data).decode("ascii")
        document["assets"] = assets
    return ExportResult(document, tuple(warnings))


def _check_asset(name: str, data: bytes) -> str | None:
    """Return why embedded asset data is unusable, or ``None``."""
    suffixes = LOGO_SUFFIXES + FONT_SUFFIXES
    problem = asset_name_problem(name, suffixes)
    if problem:
        return problem
    if len(data) > _size_limit(name):
        return f"is larger than {_size_limit(name)} bytes"
    try:
        if name.lower().endswith(FONT_SUFFIXES):
            ImageFont.truetype(BytesIO(data), 12)
        else:
            with Image.open(BytesIO(data), formats=LOGO_IMAGE_FORMATS) as image:
                if image.width * image.height > MAX_LOGO_PIXELS:
                    return f"has more than {MAX_LOGO_PIXELS} pixels"
                image.verify()
    except (OSError, UnidentifiedImageError, ValueError, SyntaxError) as error:
        return f"is not a usable file: {error}"
    return None


def _decode_assets(raw: object, issues: list[SettingsIssue]) -> dict[str, bytes]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        issues.append(SettingsIssue("assets", "must be an object of file name to Base64 data"))
        return {}
    assets: dict[str, bytes] = {}
    total = 0
    for name, encoded in raw.items():
        path = f"assets[{name!r}]"
        try:
            if not isinstance(encoded, str):
                raise TypeError("must be a Base64 string")
            data = base64.b64decode(encoded, validate=True)
        except (TypeError, ValueError, binascii.Error):
            issues.append(SettingsIssue(path, "must be valid Base64"))
            continue
        total += len(data)
        problem = _check_asset(str(name), data)
        if problem is None and total > MAX_ASSETS_BYTES:
            problem = f"exceeds the total limit of {MAX_ASSETS_BYTES} bytes"
        if problem:
            issues.append(SettingsIssue(path, problem))
        else:
            assets[str(name)] = data
    return assets


def _keep_secrets(imported: Settings, current: Settings) -> Settings:
    """Carry passwords over from the running configuration; exports do not contain them."""
    known = {net.ssid: net.password for net in current.network.wifi}
    wifi = tuple(replace(net, password=known.get(net.ssid, "")) for net in imported.network.wifi)
    network = replace(imported.network, wifi=wifi, ap_password=current.network.ap_password)
    system = replace(imported.system, admin_password_hash=current.system.admin_password_hash)
    return replace(imported, network=network, system=system)


def import_settings(
    document: object, current: Settings, *, assets_dir: Path | None = None
) -> ImportResult:
    """Validate an export document completely and merge in the current passwords.

    Raises :class:`SettingsValidationError` (all field problems) or
    :class:`TransferError`. Nothing is written; see :func:`commit_import`.
    """
    if not isinstance(document, dict) or document.get("format") != EXPORT_FORMAT:
        raise TransferError(f"not a settings export (format must be {EXPORT_FORMAT!r})")
    if "schema_version" not in document:
        raise TransferError("schema_version is missing")
    try:
        migrated = migrate_document(document)
    except MigrationError as error:
        raise TransferError(str(error)) from error
    issues: list[SettingsIssue] = []
    assets = _decode_assets(migrated.get("assets"), issues)
    try:
        imported, warnings = decode_settings(migrated.get("settings"), ignore_secrets=True)
    except SettingsValidationError as error:
        raise SettingsValidationError([*error.issues, *issues]) from error
    if issues:
        raise SettingsValidationError(issues)
    merged = _keep_secrets(imported, current)
    ensure_valid(merged)
    notes = list(warnings)
    wanted = set(referenced_assets(merged))
    for name in sorted(set(assets) - wanted):
        notes.append(f"embedded asset {name} is not used by any profile and was skipped")
    assets = {name: data for name, data in assets.items() if name in wanted}
    for name in sorted(wanted - set(assets)):
        if assets_dir is None or not (assets_dir / name).is_file():
            notes.append(f"asset {name} is referenced but not available; upload it again")
    unlocked = sorted(
        net.ssid
        for net in merged.network.wifi
        if not net.password and net.ssid not in {n.ssid for n in current.network.wifi}
    )
    notes.extend(f"Wi-Fi password for {ssid!r} must be entered again" for ssid in unlocked)
    return ImportResult(merged, assets, tuple(notes))


def import_json(
    raw: str | bytes, current: Settings, *, assets_dir: Path | None = None
) -> ImportResult:
    """Parse and validate an uploaded export file."""
    if len(raw) > MAX_IMPORT_BYTES:
        raise TransferError(f"file is larger than {MAX_IMPORT_BYTES} bytes")
    try:
        document = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise TransferError(f"not valid JSON: {error}") from error
    return import_settings(document, current, assets_dir=assets_dir)


def commit_import(result: ImportResult, store: SettingsStore) -> None:
    """Write assets, then the settings; a failure before the last step keeps the old settings."""
    if result.assets:
        store.write_assets(result.assets)
    store.save(result.settings)
