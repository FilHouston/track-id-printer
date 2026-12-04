# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Now-playing data sources.

A source combines a transport (for example Pro DJ Link status packets) with a
metadata lookup (for example export.pdb) and yields deck states with resolved
track metadata. Keeping this boundary explicit allows a second data path later.

Public API: :class:`TrackSource` and :func:`to_selection_inputs` are all that
selection, layout and printing need; :class:`ProDjLinkPdbSource` is the
implementation for Pro DJ Link and ``export.pdb``.
"""

from track_id_printer.sources.base import (
    EnrichedDeck,
    SourceSnapshot,
    TrackSource,
    to_selection_inputs,
)
from track_id_printer.sources.prodj_pdb import (
    ExportPdbFetcher,
    MetadataFetcher,
    ProDjLinkPdbSource,
)

__all__ = [
    "EnrichedDeck",
    "ExportPdbFetcher",
    "MetadataFetcher",
    "ProDjLinkPdbSource",
    "SourceSnapshot",
    "TrackSource",
    "to_selection_inputs",
]
