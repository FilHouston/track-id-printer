# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pro DJ Link participant with a virtual device number.

Receives keep-alive, status and mixer packets and turns them into immutable
player state snapshots (``listener``, ``packets``, ``state``), and announces
the device with a virtual device number from 7 to 15 so that the players send
it their status (``announcer``). It never sends beats or status, never claims
tempo master or sync, and never uses a number from the player range.
See docs/architecture.md, section "Invariants".
"""
