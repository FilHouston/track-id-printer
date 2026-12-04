# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run the whole pipeline on a normal computer.

A scenario (TOML) describes players, media and a timeline; the simulator
replays it without network, DJ equipment or Raspberry Pi and writes the
receipts as PNG files. See ``examples/scenarios/``.

Public API: :func:`load_scenario` and :class:`Simulator`.
"""

from track_id_printer.simulation.scenario import (
    Scenario,
    ScenarioError,
    load_scenario,
    parse_scenario,
)
from track_id_printer.simulation.simulator import (
    MemoryFetcher,
    PressRecord,
    SimulationResult,
    Simulator,
    TracklistRecord,
    format_press_line,
    format_tracklist_line,
)

__all__ = [
    "MemoryFetcher",
    "PressRecord",
    "Scenario",
    "ScenarioError",
    "SimulationResult",
    "Simulator",
    "TracklistRecord",
    "format_press_line",
    "format_tracklist_line",
    "load_scenario",
    "parse_scenario",
]
