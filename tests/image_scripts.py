# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Load the scripts under ``image/`` as modules (their file names are not importable)."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
IMAGE_DIR = REPOSITORY_ROOT / "image"


def load_script(path: Path, module_name: str) -> ModuleType:
    """Import the Python file ``path`` under ``module_name``."""
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered first: dataclasses look their module up in sys.modules.
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def vendored_copies() -> dict[str, str]:
    """Return target path -> source path of every module the image build copies verbatim."""
    script = (IMAGE_DIR / "scripts" / "assemble-rootfs.sh").read_text(encoding="utf-8")
    pattern = r'install -D -m 644 "\$\{repo_root\}/(\S+)" \\\n\s+"\$\{out\}/(\S+)"'
    return {target: source for source, target in re.findall(pattern, script)}
