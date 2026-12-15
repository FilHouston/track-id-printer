# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the web interface foundation: first run, login, sessions, CSRF, headers, binding."""

# ruff: noqa: S106

from __future__ import annotations

from pathlib import Path

import pytest

from setup_ui_helpers import PASSWORD, make_env, make_logged_in
from track_id_printer.__main__ import main
from track_id_printer.settings import LoadStatus, verify_password
from track_id_printer.setup_ui import (
    SESSION_TIMEOUT_S,
    BindError,
    FakeHooks,
    check_bind_host,
    create_app,
)
from track_id_printer.setup_ui.app import MAX_REQUEST_BYTES
from track_id_printer.setup_ui.security import SessionRegistry

FIRST_RUN_FORM = {
    "password": PASSWORD,
    "password_confirm": PASSWORD,
    "wifi_country": "de",
    "time_zone": "Europe/Berlin",
}


def location(response) -> str:  # type: ignore[no-untyped-def]
    return str(response.headers["Location"])


# ---------------------------------------------------------------------------
# First run
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/login", "/receipt", "/status", "/anything"])
def test_every_page_redirects_to_first_run_until_a_password_is_set(
    tmp_path: Path, path: str
) -> None:
    env = make_env(tmp_path, configured=False)
    response = env.client.get(path)
    if path == "/anything":
        assert response.status_code == 404
    else:
        assert response.status_code == 302
        assert location(response).endswith("/first-run")


def test_first_run_page_and_static_files_work_without_a_password(tmp_path: Path) -> None:
    env = make_env(tmp_path, configured=False)
    page = env.client.get("/first-run")
    assert page.status_code == 200
    assert b"Admin password" in page.data
    assert env.client.get("/static/style.css").status_code == 200
    assert env.client.get("/static/app.js").status_code == 200


def test_first_run_stores_hash_country_and_time_zone_and_logs_in(tmp_path: Path) -> None:
    env = make_env(tmp_path, configured=False)
    response = env.post("/first-run", FIRST_RUN_FORM, token_from="/first-run")
    assert response.status_code == 302
    assert location(response) == "/"
    saved = env.settings()
    assert saved.network.wifi_country == "DE"
    assert saved.system.time_zone == "Europe/Berlin"
    assert saved.system.admin_password_hash is not None
    assert PASSWORD not in saved.system.admin_password_hash
    assert verify_password(PASSWORD, saved.system.admin_password_hash)
    assert saved.network.ap_password
    assert "XXXX" not in saved.network.ap_name
    assert env.client.get("/").status_code == 200
    assert "note_activity" in env.hooks.calls
    assert "settings_changed" in env.hooks.calls


def test_first_run_page_is_closed_once_a_password_exists(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    assert location(env.client.get("/first-run")).endswith("/")
    other = make_env(tmp_path / "other").client
    assert other.get("/first-run", follow_redirects=True).request.path == "/login"


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"password": "short", "password_confirm": "short"}, "password"),
        ({"password_confirm": "something else entirely"}, "password_confirm"),
        ({"wifi_country": "Germany"}, "wifi_country"),
        ({"wifi_country": ""}, "wifi_country"),
        ({"time_zone": "Mars/Olympus"}, "time_zone"),
    ],
)
def test_first_run_shows_field_errors_and_saves_nothing(
    tmp_path: Path, changes: dict[str, str], field: str
) -> None:
    env = make_env(tmp_path, configured=False)
    response = env.post("/first-run", {**FIRST_RUN_FORM, **changes}, token_from="/first-run")
    assert response.status_code == 422
    html = response.get_data(as_text=True)
    assert f'id="{field}-error"' in html
    assert env.store.load().status is LoadStatus.DEFAULTS_NO_FILE
    assert 'type="password"' in html
    assert PASSWORD not in html


def test_first_run_does_not_render_passwords_back(tmp_path: Path) -> None:
    env = make_env(tmp_path, configured=False)
    response = env.post(
        "/first-run", {**FIRST_RUN_FORM, "wifi_country": "xx1"}, token_from="/first-run"
    )
    assert PASSWORD not in response.get_data(as_text=True)


def test_second_first_run_post_cannot_replace_the_password(tmp_path: Path) -> None:
    env = make_env(tmp_path, configured=False)
    token = env.token("/first-run")
    other = env.app.test_client()
    other_token = page_token_of(other, "/first-run")
    assert (
        env.client.post("/first-run", data={**FIRST_RUN_FORM, "csrf_token": token}).status_code
        == 302
    )
    attacker = {
        **FIRST_RUN_FORM,
        "password": "attacker password",
        "password_confirm": "attacker password",
    }
    response = other.post("/first-run", data={**attacker, "csrf_token": other_token})
    assert response.status_code == 302
    assert verify_password(PASSWORD, env.settings().system.admin_password_hash)


def page_token_of(client, path: str) -> str:  # type: ignore[no-untyped-def]
    from setup_ui_helpers import page_token

    return page_token(client.get(path))


def test_unusable_settings_file_is_not_a_reason_to_offer_first_run(tmp_path: Path) -> None:
    env = make_env(tmp_path, configured=False)
    env.path.write_text("{ not json", encoding="utf-8")
    for path in ("/", "/first-run", "/login"):
        response = env.client.get(path)
        assert response.status_code == 503
        assert b"cannot be read" in response.data


# ---------------------------------------------------------------------------
# Login, logout, sessions
# ---------------------------------------------------------------------------


def test_anonymous_requests_go_to_the_login_page(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    for path in ("/", "/receipt", "/status"):
        response = env.client.get(path)
        assert response.status_code == 302
        assert location(response).endswith("/login")
    assert env.client.get("/login").status_code == 200


def test_login_with_the_right_password_opens_the_pages(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    response = env.login()
    assert response.status_code == 302
    assert location(response) == "/"
    page = env.client.get("/")
    assert page.status_code == 200
    assert b"Log out" in page.data
    assert b"1.2.3" in page.data


def test_login_with_a_wrong_password_is_refused(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    response = env.login("not the password")
    assert response.status_code == 401
    assert b"Wrong password." in response.data
    assert location(env.client.get("/")).endswith("/login")


def test_logout_ends_the_session(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    response = env.post("/logout", token_from="/")
    assert response.status_code == 302
    assert location(env.client.get("/")).endswith("/login")


def test_session_expires_after_30_minutes_without_a_request(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.clock.advance(SESSION_TIMEOUT_S - 1)
    assert env.client.get("/").status_code == 200
    env.clock.advance(SESSION_TIMEOUT_S + 1)
    response = env.client.get("/")
    assert response.status_code == 302
    assert location(response).endswith("/login")
    assert b"session expired" in env.client.get("/login").data


def test_requests_keep_the_session_alive(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    for _ in range(4):
        env.clock.advance(SESSION_TIMEOUT_S - 60)
        assert env.client.get("/receipt").status_code == 200


def test_sessions_do_not_survive_a_restart(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    restarted = create_app(env.store, assets_dir=env.store.assets_dir, hooks=FakeHooks())
    client = restarted.test_client()
    client.set_cookie("tip_session", env.client.get_cookie("tip_session").value)  # type: ignore[union-attr]
    assert location(client.get("/")).endswith("/login")


def test_session_cookie_is_http_only_and_same_site_strict(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    response = env.login()
    cookies = response.headers.getlist("Set-Cookie")
    assert cookies
    cookie = next(c for c in cookies if c.startswith("tip_session="))
    assert "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie


# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("token", [None, "", "wrong"])
def test_post_without_a_valid_token_is_rejected(tmp_path: Path, token: str | None) -> None:
    env = make_env(tmp_path)
    env.client.get("/login")
    data = {"password": PASSWORD}
    if token is not None:
        data["csrf_token"] = token
    response = env.client.post("/login", data=data)
    assert response.status_code == 403
    assert "note_activity" not in env.hooks.calls
    assert location(env.client.get("/")).endswith("/login")


def test_post_without_any_session_is_rejected(tmp_path: Path) -> None:
    env = make_env(tmp_path, configured=False)
    response = env.client.post("/first-run", data=FIRST_RUN_FORM)
    assert response.status_code == 403
    assert env.store.load().status is LoadStatus.DEFAULTS_NO_FILE


def test_token_of_another_session_is_rejected(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    other = make_env(tmp_path / "other")
    foreign = other.token("/login")
    env.client.get("/login")
    response = env.client.post("/login", data={"password": PASSWORD, "csrf_token": foreign})
    assert response.status_code == 403


def test_logged_in_post_without_token_is_rejected(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    assert env.client.post("/logout").status_code == 403
    assert env.client.get("/").status_code == 200


def test_login_starts_a_session_with_a_fresh_token(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    before = env.token("/login")
    env.login()
    assert env.token("/") != before


def test_every_post_notes_activity(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.login()
    assert env.hooks.calls.count("note_activity") == 1
    env.login("wrong password")
    assert env.hooks.calls.count("note_activity") == 2


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------


def test_five_failed_logins_lock_the_client_for_a_minute(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    for _ in range(4):
        assert env.login("wrong password").status_code == 401
    assert env.login("wrong password").status_code == 429
    locked = env.login()
    assert locked.status_code == 429
    assert locked.headers["Retry-After"] == "60"
    assert b"Try again in" in locked.data
    env.clock.advance(30)
    assert env.login().status_code == 429
    env.clock.advance(31)
    assert env.login().status_code == 302


def test_a_success_resets_the_failure_count(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    for _ in range(4):
        env.login("wrong password")
    assert env.login().status_code == 302
    env.post("/logout", token_from="/")
    for _ in range(4):
        assert env.login("wrong password").status_code == 401


def test_the_lock_is_per_client_address(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    for _ in range(5):
        env.login("wrong password")
    other = env.app.test_client()
    token = page_token_of(other, "/login")
    response = other.post(
        "/login",
        data={"password": PASSWORD, "csrf_token": token},
        environ_overrides={"REMOTE_ADDR": "192.0.2.7"},
    )
    assert response.status_code == 302


# ---------------------------------------------------------------------------
# Headers, limits
# ---------------------------------------------------------------------------


def test_security_headers_are_set_on_pages_and_errors(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    for path in ("/login", "/static/style.css", "/missing", "/"):
        headers = env.client.get(path).headers
        assert "default-src 'self'" in headers["Content-Security-Policy"]
        assert headers["X-Frame-Options"] == "DENY"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["X-Content-Type-Options"] == "nosniff"
    assert env.client.get("/login").headers["Cache-Control"] == "no-store"


def test_request_size_is_limited(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    assert env.app.config["MAX_CONTENT_LENGTH"] == MAX_REQUEST_BYTES
    env.client.get("/login")
    response = env.client.post(
        "/login",
        data=b"password=" + b"x" * (MAX_REQUEST_BYTES + 1),
        content_type="application/x-www-form-urlencoded",
    )
    assert response.status_code == 413


# ---------------------------------------------------------------------------
# Binding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "169.254.10.20", "track-id-printer.local", ""])  # noqa: S104
def test_unsafe_bind_addresses_are_refused(host: str) -> None:
    with pytest.raises(BindError):
        check_bind_host(host)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "172.16.4.1", "10.42.0.1"])
def test_interface_addresses_are_accepted(host: str) -> None:
    check_bind_host(host)


def test_forcing_allows_the_wildcard() -> None:
    check_bind_host("0.0.0.0", force=True)  # noqa: S104


def test_the_app_refuses_to_be_created_for_0_0_0_0(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    with pytest.raises(BindError):
        create_app(env.store, assets_dir=env.store.assets_dir, hooks=FakeHooks(), host="0.0.0.0")  # noqa: S104
    forced = create_app(
        env.store,
        assets_dir=env.store.assets_dir,
        hooks=FakeHooks(),
        host="0.0.0.0",  # noqa: S104
        force_all_interfaces=True,
    )
    assert forced.config["SETUP_UI_HOST"] == "0.0.0.0"  # noqa: S104


def test_web_command_refuses_the_wildcard_address(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["web", "--settings", str(tmp_path / "s.json"), "--host", "0.0.0.0"])  # noqa: S104
    assert code == 2
    assert "refusing to listen" in capsys.readouterr().err


def test_first_run_offers_the_time_zones_as_a_select(tmp_path: Path) -> None:
    # A datalist does not open on many phones; a select does.
    env = make_env(tmp_path, configured=False)
    html = env.client.get("/first-run").get_data(as_text=True)
    assert '<select id="time_zone" name="time_zone" required' in html
    assert '<option value="UTC" selected>UTC</option>' in html  # the current setting
    assert '<option value="Europe/Berlin">Europe/Berlin</option>' in html
    assert "<datalist" not in html


def test_first_run_falls_back_to_a_text_field_without_time_zones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("track_id_printer.setup_ui.views_auth.time_zone_names", lambda: ())
    env = make_env(tmp_path, configured=False)
    html = env.client.get("/first-run").get_data(as_text=True)
    assert '<input id="time_zone" name="time_zone"' in html
    assert "<select" not in html


def test_first_run_shows_and_logs_why_saving_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Before the first save nobody can log in, so the reason must be on the page.
    env = make_env(tmp_path, configured=False)

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError(30, "Read-only file system", "/data/settings/settings.json")

    monkeypatch.setattr(env.store, "save", fail)
    response = env.post("/first-run", FIRST_RUN_FORM, token_from="/first-run")
    assert response.status_code == 500
    html = response.get_data(as_text=True)
    assert "The settings could not be saved: [Errno 30] Read-only file system" in html
    assert "first-time setup could not be saved" in caplog.text


# ---------------------------------------------------------------------------
# Global login limit and server-side sessions
# ---------------------------------------------------------------------------


def _login_from(env, address: str, password: str = "wrong password"):  # type: ignore[no-untyped-def]  # noqa: S107
    token = env.token("/login")
    return env.client.post(
        "/login",
        data={"password": password, "csrf_token": token},
        environ_overrides={"REMOTE_ADDR": address},
    )


def test_failures_from_many_addresses_lock_every_login(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    for number in range(14):
        assert _login_from(env, f"10.0.0.{number + 1}").status_code == 401
    assert _login_from(env, "10.0.0.15").status_code == 429  # the 15th starts the lock
    # A fresh address is locked, too, and the right password does not help.
    response = _login_from(env, "10.0.9.9", PASSWORD)
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "30"
    env.clock.advance(31)
    assert _login_from(env, "10.0.9.9", PASSWORD).status_code == 302


def test_the_global_lock_grows_with_repeated_attacks(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    waits = []
    for round_ in range(3):
        for number in range(15):
            _login_from(env, f"10.{round_}.0.{number + 1}")
        response = _login_from(env, "10.9.9.9")
        waits.append(int(response.headers["Retry-After"]))
        env.clock.advance(waits[-1] + 1)
    assert waits == [30, 60, 120]


def test_the_global_lock_is_forgotten_after_a_quiet_hour(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    for number in range(15):
        _login_from(env, f"10.0.0.{number + 1}")
    env.clock.advance(31 + 3600)
    for number in range(15):
        _login_from(env, f"10.1.0.{number + 1}")
    assert _login_from(env, "10.9.9.9").headers["Retry-After"] == "30"


def test_logout_revokes_a_copied_session_cookie(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    stolen = env.app.test_client()
    cookie = env.client.get_cookie("tip_session")
    assert cookie is not None
    stolen.set_cookie("tip_session", cookie.value, domain="localhost")
    assert stolen.get("/").status_code == 200
    env.post("/logout", token_from="/")
    assert stolen.get("/").status_code == 302


def test_a_session_unknown_to_the_server_is_not_accepted(tmp_path: Path) -> None:
    env = make_logged_in(tmp_path)
    env.app.extensions["setup_ui"].sessions.revoke_all()
    assert env.client.get("/").status_code == 302


def test_session_registry_is_bounded() -> None:
    registry = SessionRegistry(limit=3)
    ids = [registry.create() for _ in range(5)]
    assert [registry.is_valid(i) for i in ids] == [False, False, True, True, True]
    registry.revoke(ids[2])
    assert not registry.is_valid(ids[2])
    assert not registry.is_valid(None)
    registry.revoke_all()
    assert not registry.is_valid(ids[4])
