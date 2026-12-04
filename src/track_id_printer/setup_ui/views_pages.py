# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The pages behind the login."""

from __future__ import annotations

from flask import Blueprint, Response, render_template
from flask.typing import ResponseReturnValue

pages = Blueprint("pages", __name__)


def _page(template: str, status: int = 200, **context: object) -> Response:
    return Response(render_template(template, **context), status=status)


# ---------------------------------------------------------------------------
# Home and placeholders
# ---------------------------------------------------------------------------


@pages.get("/")
def home() -> ResponseReturnValue:
    """Overview with links to the sections."""
    return _page("home.html")


@pages.get("/receipt")
def receipt() -> ResponseReturnValue:
    """Show a placeholder until the receipt designer exists (issue #12)."""
    return _page(
        "placeholder.html",
        title="Receipt",
        text="The receipt designer with live preview is not available yet.",
    )


@pages.get("/status")
def status() -> ResponseReturnValue:
    """Show a placeholder until the status page exists (issue #14)."""
    return _page(
        "placeholder.html",
        title="Status",
        text="The status page for troubleshooting is not available yet.",
    )
