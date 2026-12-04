# SPDX-FileCopyrightText: 2026 FilHouston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Decide which track(s) count as "currently playing".

Pure functions over deck snapshots: the playing decks that are on air if a
link-capable mixer provides on-air state, otherwise all playing decks, tempo
master first. Returns nothing when the data is incomplete, so the device never
prints a wrong track.
"""
