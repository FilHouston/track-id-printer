#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Write the firewall rules and the sysctl file of the image from the Python source.

The content comes from ``track_id_printer.network.firewall`` and is written
unchanged, so the image never carries a hand-copied duplicate. The image build
runs this script and installs the two files:

- ``firewall.nft``                    -> ``/etc/track-id-printer/firewall.nft``
- ``90-track-id-printer.conf``        -> ``/etc/sysctl.d/90-track-id-printer.conf``

Usage: ``image/scripts/generate-firewall.py <output-directory>``
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

REPOSITORY_ROOT: Final = Path(__file__).resolve().parents[2]
NFT_FILE_NAME: Final = "firewall.nft"
SYSCTL_FILE_NAME: Final = "90-track-id-printer.conf"


def generate(output_dir: Path) -> tuple[Path, Path]:
    """Write both files into ``output_dir`` (created if needed) and return their paths."""
    try:
        from track_id_printer.network import firewall
    except ImportError:
        # Run from a checkout without an installed package.
        sys.path.insert(0, str(REPOSITORY_ROOT / "src"))
        from track_id_printer.network import firewall

    output_dir.mkdir(parents=True, exist_ok=True)
    nft_path = output_dir / NFT_FILE_NAME
    sysctl_path = output_dir / SYSCTL_FILE_NAME
    nft_path.write_text(firewall.nftables_ruleset(), encoding="utf-8")
    sysctl_path.write_text(firewall.sysctl_conf(), encoding="utf-8")
    return nft_path, sysctl_path


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("output_dir", type=Path, help="directory for the generated files")
    args = parser.parse_args(argv)
    for path in generate(args.output_dir):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
