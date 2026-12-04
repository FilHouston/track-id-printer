# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only access to rekordbox USB/SD exports.

Fetches export.pdb from a player over NFS (read-only) and resolves a rekordbox
track ID to title and artist. Never writes to players or media.
"""
