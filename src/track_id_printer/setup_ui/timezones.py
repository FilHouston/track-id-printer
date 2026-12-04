# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Names of the IANA time zones for the suggestions of the time zone input."""

from __future__ import annotations

from functools import cache
from zoneinfo import available_timezones


@cache
def time_zone_names() -> tuple[str, ...]:
    """Sorted zone names known to this system (empty if there is no time zone database)."""
    return tuple(sorted(available_timezones() | {"UTC"}))
