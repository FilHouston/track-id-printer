# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the captive portal redirect of the web interface."""

from __future__ import annotations

from pathlib import Path

import pytest
from flask import Flask
from werkzeug.test import TestResponse

from setup_ui_helpers import Env, make_env
from track_id_printer.setup_ui import FakeHooks, create_app

PORTAL_HOST = "10.42.0.1"


def location(response: TestResponse) -> str:
    return str(response.headers["Location"])


def portal_app(env: Env) -> Flask:
    return create_app(
        env.store, assets_dir=env.store.assets_dir, hooks=FakeHooks(version="1"), host=PORTAL_HOST
    )


@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.parametrize(
    "path",
    [
        "/generate_204",
        "/gen_204",
        "/hotspot-detect.html",
        "/library/test/success.html",
        "/ncsi.txt",
        "/connecttest.txt",
        "/canonical.html",
        "/success.txt",
    ],
)
def test_probe_paths_redirect_to_the_interface(tmp_path: Path, path: str, configured: bool) -> None:
    env = make_env(tmp_path, configured=configured)
    response = portal_app(env).test_client().get(path, headers={"Host": PORTAL_HOST})
    assert response.status_code == 302
    assert location(response) == f"http://{PORTAL_HOST}/"
    assert response.headers["Content-Security-Policy"]


@pytest.mark.parametrize("host", ["connectivitycheck.gstatic.com", "captive.apple.com:80"])
def test_foreign_host_redirects_without_login(tmp_path: Path, host: str) -> None:
    client = portal_app(make_env(tmp_path)).test_client()
    for path in ("/", "/login", "/some/page"):
        response = client.get(path, headers={"Host": host})
        assert response.status_code == 302
        assert location(response) == f"http://{PORTAL_HOST}/"
    assert client.post("/login", headers={"Host": host}).status_code == 302


@pytest.mark.parametrize("host", [PORTAL_HOST, f"{PORTAL_HOST}:80", "printer.local", "localhost"])
def test_own_host_is_served_normally(tmp_path: Path, host: str) -> None:
    client = portal_app(make_env(tmp_path)).test_client()
    assert client.get("/login", headers={"Host": host}).status_code == 200
    assert client.get("/nope", headers={"Host": host}).status_code == 404
    # Not signed in: the usual login redirect, not the portal redirect.
    assert location(client.get("/", headers={"Host": host})).endswith("/login")


def test_first_run_is_unchanged_for_own_host(tmp_path: Path) -> None:
    client = portal_app(make_env(tmp_path, configured=False)).test_client()
    response = client.get("/", headers={"Host": PORTAL_HOST})
    assert response.status_code == 302
    assert location(response).endswith("/first-run")
