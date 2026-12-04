# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Helpers for forms: field-level errors and the mapping from settings paths to fields."""

from __future__ import annotations

Errors = dict[str, list[str]]
"""Problems per form field name."""


def field_name(path: str) -> str:
    """Return the form field that a settings path (``group.name``) belongs to."""
    group, _, rest = path.partition(".")
    return f"tracklist_{rest}" if group == "tracklist" else rest
