# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The image and the update code agree on the Python environment (ADR 0015)."""

from __future__ import annotations

from image_scripts import IMAGE_DIR
from track_id_printer.update.apply import VENV_ARGS


def test_update_creates_the_environment_with_system_site_packages() -> None:
    assert "--system-site-packages" in VENV_ARGS


def test_first_release_is_built_the_same_way() -> None:
    script = (IMAGE_DIR / "scripts" / "add-data-partition.sh").read_text(encoding="utf-8")
    assert "-m venv --system-site-packages" in script
    assert "--ignore-installed" in script


def test_image_installs_the_gpio_packages() -> None:
    packages = (IMAGE_DIR / "pi-gen" / "stage-tip" / "00-packages" / "00-packages").read_text(
        encoding="utf-8"
    )
    names = {line.strip() for line in packages.splitlines() if not line.startswith("#")}
    assert {"python3-gpiozero", "python3-lgpio"} <= names
