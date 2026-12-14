# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the captive portal redirect of the web interface."""

from __future__ import annotations

from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from setup_ui_helpers import PASSWORD, Env, make_env, page_token
from track_id_printer.setup_ui import FakeHooks, create_app
from track_id_printer.setup_ui.app import MAX_RELEASED_CLIENTS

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


SUCCESS_PAGE = "<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>"
SUCCESS_ANSWERS = {
    "/generate_204": (204, ""),
    "/gen_204": (204, ""),
    "/hotspot-detect.html": (200, SUCCESS_PAGE),
    "/library/test/success.html": (200, SUCCESS_PAGE),
    "/ncsi.txt": (200, "Microsoft NCSI"),
    "/connecttest.txt": (200, "Microsoft Connect Test"),
    "/canonical.html": (
        200,
        '<meta http-equiv="refresh" content="0;url=https://support.mozilla.org/kb/captive-portal"/>',
    ),
    "/success.txt": (200, "success\n"),
}


def get(client: FlaskClient, path: str, address: str, host: str = PORTAL_HOST) -> TestResponse:
    return client.get(path, headers={"Host": host}, environ_base={"REMOTE_ADDR": address})


def login(client: FlaskClient, address: str) -> TestResponse:
    token = page_token(get(client, "/login", address))
    return client.post(
        "/login",
        data={"csrf_token": token, "password": PASSWORD},
        headers={"Host": PORTAL_HOST},
        environ_base={"REMOTE_ADDR": address},
    )


@pytest.mark.parametrize("path", sorted(SUCCESS_ANSWERS))
def test_logged_in_client_gets_the_internet_ok_answer(tmp_path: Path, path: str) -> None:
    client = portal_app(make_env(tmp_path)).test_client()
    assert get(client, path, "10.42.0.20").status_code == 302
    assert login(client, "10.42.0.20").status_code == 302
    status, body = SUCCESS_ANSWERS[path]
    after = get(client, path, "10.42.0.20")
    assert after.status_code == status
    assert after.get_data(as_text=True) == body
    assert get(client, path, "10.42.0.21").status_code == 302


def test_release_survives_logout_and_foreign_hosts_still_redirect(tmp_path: Path) -> None:
    client = portal_app(make_env(tmp_path)).test_client()
    login(client, "10.42.0.20")
    token = page_token(get(client, "/", "10.42.0.20"))
    client.post(
        "/logout",
        data={"csrf_token": token},
        headers={"Host": PORTAL_HOST},
        environ_base={"REMOTE_ADDR": "10.42.0.20"},
    )
    assert get(client, "/generate_204", "10.42.0.20", "x.example").status_code == 204
    page = get(client, "/some/page", "10.42.0.20", "x.example")
    assert page.status_code == 302
    assert location(page) == f"http://{PORTAL_HOST}/"


def test_first_run_releases_the_client(tmp_path: Path) -> None:
    client = portal_app(make_env(tmp_path, configured=False)).test_client()
    token = page_token(get(client, "/first-run", "10.42.0.30"))
    response = client.post(
        "/first-run",
        data={
            "csrf_token": token,
            "password": PASSWORD,
            "password_confirm": PASSWORD,
            "wifi_country": "DE",
            "time_zone": "Europe/Berlin",
        },
        headers={"Host": PORTAL_HOST},
        environ_base={"REMOTE_ADDR": "10.42.0.30"},
    )
    assert response.status_code == 302
    assert get(client, "/generate_204", "10.42.0.30").status_code == 204


def test_hint_only_on_the_access_point_network(tmp_path: Path) -> None:
    client = portal_app(make_env(tmp_path / "a")).test_client()
    login(client, "10.42.0.20")
    page = get(client, "/", "10.42.0.20")
    assert "close the sign-in window and open http://10.42.0.1" in page.get_data(as_text=True)
    other = portal_app(make_env(tmp_path / "b")).test_client()
    login(other, "192.168.1.20")
    page = get(other, "/", "192.168.1.20")
    assert "sign-in window" not in page.get_data(as_text=True)


def test_released_clients_are_bounded(tmp_path: Path) -> None:
    shared = portal_app(make_env(tmp_path)).extensions["setup_ui"]
    for number in range(MAX_RELEASED_CLIENTS + 44):
        shared.release_client(f"10.42.{number // 250}.{number % 250}")
    assert len(shared.released) == MAX_RELEASED_CLIENTS
    assert not shared.is_released("10.42.0.0")
    assert shared.is_released("10.42.1.43")
