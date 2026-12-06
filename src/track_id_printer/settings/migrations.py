# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Migration of older settings documents to the current schema version.

A document is ``{"schema_version": N, "settings": {...}}``. Version 0 is the
pre-release format: no envelope and no version key, one flat layout instead of
profiles, and Wi-Fi networks as ``{"ssid", "psk"}`` in list order. Version 1
knew only the serial printer; version 2 adds the printer transport with
Bluetooth as the default. Every step turns version N into N + 1; add a function
and a table entry when the schema changes and bump ``SCHEMA_VERSION``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from track_id_printer.settings.schema import SCHEMA_VERSION

Document = dict[str, Any]

_ENVELOPE_KEYS: Final = ("format", "assets")


class MigrationError(ValueError):
    """A document cannot be brought to the current version."""


def _v0_to_v1(doc: Document) -> Document:
    """Wrap the flat v0 body in an envelope and map it onto profiles and networks."""
    body = {k: v for k, v in doc.items() if k not in (*_ENVELOPE_KEYS, "schema_version")}
    profile: dict[str, Any] = {}
    for old, new in (
        ("logo", "logo_file"),
        ("header", "header_text"),
        ("footer", "footer_text"),
    ):
        if old in body:
            profile[new] = body[old]
    if body.get("qr_url"):
        profile.update(qr_mode="fixed", qr_url=body["qr_url"])
    settings: dict[str, Any] = {}
    if profile:
        settings["receipt"] = {"profiles": [profile]}
    if "cooldown" in body:
        settings["behaviour"] = {"cooldown_s": body["cooldown"]}
    wifi = body.get("wifi")
    if wifi is not None:
        # The first entry had the highest priority in v0.
        settings["network"] = {
            "wifi": [
                {"ssid": net["ssid"], "password": net.get("psk", ""), "priority": len(wifi) - i}
                for i, net in enumerate(wifi)
            ]
        }
    migrated: Document = {k: doc[k] for k in _ENVELOPE_KEYS if k in doc}
    migrated.update(schema_version=1, settings=settings)
    return migrated


def _v1_to_v2(doc: Document) -> Document:
    """Keep the serial printer of a v1 document; only new settings default to Bluetooth.

    Software that wrote version 1 printed over the serial port, and a device
    updated by bundle keeps the image it was flashed with, so it must go on
    printing the way it did.
    """
    settings = doc.get("settings", {})
    if not isinstance(settings, dict):
        raise TypeError("settings must be an object")
    printer = settings.get("printer", {})
    if not isinstance(printer, dict):
        raise TypeError("settings.printer must be an object")
    migrated: Document = dict(doc)
    migrated.update(
        schema_version=2,
        settings={**settings, "printer": {"transport": "serial", **printer}},
    )
    return migrated


_STEPS: Final[dict[int, Callable[[Document], Document]]] = {0: _v0_to_v1, 1: _v1_to_v2}


def migrate_document(doc: object) -> Document:
    """Return the document at :data:`SCHEMA_VERSION`; raises :class:`MigrationError`."""
    if not isinstance(doc, dict):
        raise MigrationError("settings document must be a JSON object")
    version = doc.get("schema_version", 0)
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise MigrationError(f"invalid schema_version {version!r}")
    if version > SCHEMA_VERSION:
        raise MigrationError(
            f"settings were written by newer software (schema version {version}, "
            f"this software understands up to {SCHEMA_VERSION})"
        )
    current: Document = doc
    while version < SCHEMA_VERSION:
        try:
            current = _STEPS[version](current)
        except (KeyError, TypeError, AttributeError, ValueError) as error:
            raise MigrationError(
                f"cannot migrate settings from schema version {version}: {error!r}"
            ) from error
        version += 1
    return current
