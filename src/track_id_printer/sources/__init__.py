# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Now-playing data sources.

A source combines a transport (for example Pro DJ Link status packets) with a
metadata lookup (for example export.pdb) and yields deck states with resolved
track metadata. Keeping this boundary explicit allows a second data path later.
"""
