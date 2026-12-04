# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Passive Pro DJ Link participant.

Receives keep-alive, status and mixer packets and turns them into immutable
player state snapshots. It never sends beats, never claims tempo master or
sync, and only ever uses a device number above the player range.
See docs/architecture.md, section "Invariants".
"""
