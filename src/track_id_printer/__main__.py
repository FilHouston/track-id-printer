# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Command line entry point.

The device service is not implemented yet; see docs/roadmap.md.
"""

from __future__ import annotations

import argparse

from track_id_printer import __version__


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser for the command line interface."""
    parser = argparse.ArgumentParser(
        prog="track-id-printer",
        description="Print the currently playing track from a Pro DJ Link network.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line interface and return the process exit code."""
    build_parser().parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
