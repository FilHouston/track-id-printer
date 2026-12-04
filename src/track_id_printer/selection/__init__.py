# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Decide which track(s) count as "currently playing".

Pure functions over deck snapshots (ADR 0013): decks that are playing, audible
(on air if a link-capable mixer is present) and mid-track, tempo master first,
with a fallback to the playing master. Returns nothing when title and artist
are unknown, so the device never prints a wrong or empty track.
"""
