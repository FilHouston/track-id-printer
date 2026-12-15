# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The software update form: verify and apply a bundle, refuse during a set, then reboot."""

from __future__ import annotations

import io
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from werkzeug.test import TestResponse

from conftest import KeyPair
from setup_ui_helpers import Env, FakeClock, configured_settings
from track_id_printer.settings import SettingsStore
from track_id_printer.setup_ui import FakeHooks, create_app
from track_id_printer.setup_ui.app import MAX_REQUEST_BYTES
from track_id_printer.setup_ui.updates import UpdateSupport
from track_id_printer.update.apply import ApplyResult, UpdateFailed, UpdateRejected, apply_bundle
from track_id_printer.update.state import UpdatePhase, link_version, read_state
from update_builders import TARGET, FakeRunner, signed_bundle

SELF_CHECK = ("-c", "import tinypkg")


@dataclass
class Rig:
    env: Env
    root: Path
    keys: KeyPair
    reboots: list[str] = field(default_factory=list)
    applied: list[Path] = field(default_factory=list)
    dj_link_seen: bool = False
    reboot_error: OSError | None = None
    support: UpdateSupport | None = None
    form_page: str = "/system"

    def upload(
        self,
        data: bytes,
        name: str = "track-id-printer-2.0.tipbundle",
        field_name: str = "bundle_file",
    ) -> TestResponse:
        token = self.env.token(self.form_page)
        body = {"csrf_token": token, field_name: (io.BytesIO(data), name)}
        return self.env.client.post("/system/update", data=body, content_type="multipart/form-data")


def make_rig(
    tmp_path: Path,
    keys: KeyPair,
    *,
    apply: Callable[[Path, Rig], ApplyResult] | None = None,
    max_bytes: int = 32 * 1024 * 1024,
    configured: bool = True,
) -> Rig:
    store = SettingsStore(tmp_path / "settings.json", assets_dir=tmp_path / "assets")
    if configured:
        store.save(configured_settings())
    root = tmp_path / "data"
    clock = FakeClock()
    hooks = FakeHooks(version="1.0")
    holder: list[Rig] = []

    def real_apply(path: Path) -> ApplyResult:
        rig = holder[0]
        rig.applied.append(path)
        if apply is not None:
            return apply(path, rig)
        # The real verification (OpenSSL), the real archive checks and the real switch;
        # only venv creation, pip and the self-check are faked for speed.
        return apply_bundle(
            path,
            keys_dir=keys.keys_dir,
            target=TARGET,
            root=root,
            runner=FakeRunner(),
            self_check=SELF_CHECK,
            sync=lambda: None,
        )

    def reboot() -> None:
        rig = holder[0]
        if rig.reboot_error is not None:
            raise rig.reboot_error
        rig.reboots.append("reboot")

    support = UpdateSupport(
        apply=real_apply,
        dj_link_seen_within=lambda seconds: holder[0].dj_link_seen,
        request_reboot=reboot,
        max_bytes=max_bytes,
        work_dir=tmp_path,
    )
    app = create_app(store, assets_dir=store.assets_dir, hooks=hooks, clock=clock, updates=support)
    env = Env(app, app.test_client(), store, hooks, clock, tmp_path / "settings.json")
    if configured:
        assert env.login().status_code == 302
    rig = Rig(env, root, keys, support=support, form_page="/system" if configured else "/first-run")
    holder.append(rig)
    return rig


def text(response: TestResponse) -> str:
    return str(response.get_data(as_text=True))


def test_system_page_offers_the_form_only_with_update_support(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    rig = make_rig(tmp_path, signing_keys)
    page = text(rig.env.client.get("/system"))
    assert "Software update" in page
    assert 'name="bundle_file"' in page
    assert ".tipbundle" in page
    assert "32 MiB" in page


def test_system_page_without_support_has_no_form(tmp_path: Path) -> None:
    from setup_ui_helpers import make_logged_in

    env = make_logged_in(tmp_path)
    page = text(env.client.get("/system"))
    assert "bundle_file" not in page
    assert "Software version 1.2.3" in page
    assert env.post("/system/update", token_from="/system").status_code == 404  # noqa: S106


def test_a_signed_bundle_is_verified_installed_and_followed_by_a_reboot(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    rig = make_rig(tmp_path, signing_keys)
    bundle = signed_bundle(tmp_path, signing_keys.private, "2.0")
    response = rig.upload(bundle.read_bytes())
    assert response.status_code == 200
    page = text(response)
    assert "Update installed" in page
    assert "Version 2.0 is installed" in page
    assert "reboots now" in page
    assert link_version(rig.root, "current") == "2.0"
    assert read_state(rig.root).phase is UpdatePhase.CONFIRMED
    assert rig.reboots == ["reboot"]
    assert not rig.applied[0].exists()  # the upload is removed again


def test_a_second_update_starts_a_trial(tmp_path: Path, signing_keys: KeyPair) -> None:
    rig = make_rig(tmp_path, signing_keys)
    rig.upload(signed_bundle(tmp_path, signing_keys.private, "1.0").read_bytes())
    rig.env.login()  # a finished update ends the session
    response = rig.upload(signed_bundle(tmp_path, signing_keys.private, "1.1").read_bytes())
    assert "confirmed after it has run for 30 seconds" in text(response)
    assert read_state(rig.root).phase is UpdatePhase.TRIAL


def test_a_bundle_signed_with_an_unknown_key_is_rejected(
    tmp_path: Path, signing_keys: KeyPair, other_keys: KeyPair
) -> None:
    rig = make_rig(tmp_path, signing_keys)
    bundle = signed_bundle(tmp_path, other_keys.private, "2.0", key_id="other")
    response = rig.upload(bundle.read_bytes())
    assert response.status_code == 422
    page = text(response)
    assert "The update was rejected" in page
    assert "Nothing was installed" in page
    assert link_version(rig.root, "current") is None
    assert rig.reboots == []


def test_an_older_version_is_rejected(tmp_path: Path, signing_keys: KeyPair) -> None:
    rig = make_rig(tmp_path, signing_keys)
    rig.upload(signed_bundle(tmp_path, signing_keys.private, "2.0").read_bytes())
    rig.env.login()
    rig.reboots.clear()
    response = rig.upload(signed_bundle(tmp_path, signing_keys.private, "1.5").read_bytes())
    assert response.status_code == 422
    assert "not newer" in text(response)
    assert link_version(rig.root, "current") == "2.0"
    assert rig.reboots == []


def test_garbage_is_rejected(tmp_path: Path, signing_keys: KeyPair) -> None:
    rig = make_rig(tmp_path, signing_keys)
    response = rig.upload(b"this is not a bundle")
    assert response.status_code == 422
    assert "rejected" in text(response)
    assert rig.reboots == []


def test_update_is_refused_while_players_are_on_the_network(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    rig = make_rig(tmp_path, signing_keys)
    rig.dj_link_seen = True
    bundle = signed_bundle(tmp_path, signing_keys.private, "2.0")
    response = rig.upload(bundle.read_bytes())
    assert response.status_code == 409
    page = text(response)
    assert "within the last 60 seconds" in page
    assert "disturb a running set" in page
    assert rig.applied == []
    assert link_version(rig.root, "current") is None
    assert rig.reboots == []


def test_the_quiet_period_is_sixty_seconds(tmp_path: Path, signing_keys: KeyPair) -> None:
    asked: list[float] = []
    rig = make_rig(tmp_path, signing_keys)
    assert rig.support is not None
    original = rig.support.dj_link_seen_within

    def spy(seconds: float) -> bool:
        asked.append(seconds)
        return original(seconds)

    object.__setattr__(rig.support, "dj_link_seen_within", spy)
    rig.upload(b"x")
    assert asked == [60.0]


@pytest.mark.parametrize("name", ["update.zip", "update.tipbundle.exe", "bundle"])
def test_other_file_names_are_refused_without_reading_them(
    tmp_path: Path, signing_keys: KeyPair, name: str
) -> None:
    rig = make_rig(tmp_path, signing_keys)
    response = rig.upload(b"data", name=name)
    assert response.status_code == 422
    assert ".tipbundle" in text(response)
    assert rig.applied == []


def test_no_file_is_an_error(tmp_path: Path, signing_keys: KeyPair) -> None:
    rig = make_rig(tmp_path, signing_keys)
    response = rig.upload(b"data", field_name="other")
    assert response.status_code == 422
    assert "Choose an update file" in text(response)


def test_a_file_over_the_limit_is_refused_and_removed(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    rig = make_rig(tmp_path, signing_keys, max_bytes=2 * 1024 * 1024)
    response = rig.upload(bytes(3 * 1024 * 1024))
    assert response.status_code == 413
    assert "larger than 2 MiB" in text(response)
    assert rig.applied == []
    assert not list(tmp_path.glob("tip-update-*"))


def test_only_the_update_endpoint_takes_a_large_body(tmp_path: Path, signing_keys: KeyPair) -> None:
    rig = make_rig(tmp_path, signing_keys)
    assert rig.env.app.config["MAX_CONTENT_LENGTH"] > MAX_REQUEST_BYTES  # the server's limit
    body = {
        "csrf_token": rig.env.token("/system"),
        "settings_file": (io.BytesIO(bytes(MAX_REQUEST_BYTES + 1024)), "settings.json"),
    }
    response = rig.env.client.post("/system/import", data=body, content_type="multipart/form-data")
    assert response.status_code == 413


def test_a_failed_installation_is_reported_and_nothing_reboots(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    def failing(path: Path, rig: Rig) -> ApplyResult:
        raise UpdateFailed("wheel installation failed: boom")

    rig = make_rig(tmp_path, signing_keys, apply=failing)
    response = rig.upload(b"x")
    assert response.status_code == 500
    assert "could not be installed: wheel installation failed: boom" in text(response)
    assert rig.reboots == []


def test_a_write_error_is_reported(tmp_path: Path, signing_keys: KeyPair) -> None:
    def failing(path: Path, rig: Rig) -> ApplyResult:
        raise PermissionError(13, "Read-only file system")

    rig = make_rig(tmp_path, signing_keys, apply=failing)
    response = rig.upload(b"x")
    assert response.status_code == 500
    assert "Read-only file system" in text(response)


def test_a_rejection_message_reaches_the_user(tmp_path: Path, signing_keys: KeyPair) -> None:
    def rejecting(path: Path, rig: Rig) -> ApplyResult:
        raise UpdateRejected("not enough free space: 5 bytes needed")

    rig = make_rig(tmp_path, signing_keys, apply=rejecting)
    assert "not enough free space" in text(rig.upload(b"x"))


def test_a_failing_reboot_request_tells_the_user_to_power_cycle(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    rig = make_rig(tmp_path, signing_keys)
    rig.reboot_error = OSError("no systemd")
    response = rig.upload(signed_bundle(tmp_path, signing_keys.private, "2.0").read_bytes())
    assert response.status_code == 200
    assert "switch the device off and on" in text(response)
    assert link_version(rig.root, "current") == "2.0"


def test_only_one_update_runs_at_a_time(tmp_path: Path, signing_keys: KeyPair) -> None:
    rig = make_rig(tmp_path, signing_keys)
    assert rig.support is not None
    with rig.support.lock:
        response = rig.upload(b"x")
    assert response.status_code == 409
    assert "already running" in text(response)
    assert rig.applied == []


def test_the_update_needs_a_login_and_a_csrf_token(tmp_path: Path, signing_keys: KeyPair) -> None:
    rig = make_rig(tmp_path, signing_keys)

    def body() -> dict[str, object]:
        return {"bundle_file": (io.BytesIO(b"x"), "u.tipbundle"), "csrf_token": "wrong"}

    response = rig.env.client.post(
        "/system/update", data=body(), content_type="multipart/form-data"
    )
    assert response.status_code == 403
    anonymous = rig.env.app.test_client().post(
        "/system/update", data=body(), content_type="multipart/form-data"
    )
    assert anonymous.status_code in (302, 403)
    assert rig.applied == []


def test_an_update_can_be_installed_before_the_first_time_setup(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    # Saves the reflashing when the installed version cannot complete the setup.
    rig = make_rig(tmp_path, signing_keys, configured=False)
    page = text(rig.env.client.get("/first-run"))
    assert "First-time setup" in page
    assert 'name="bundle_file"' in page
    bundle = signed_bundle(tmp_path, signing_keys.private, "2.0")
    response = rig.upload(bundle.read_bytes())
    assert response.status_code == 200
    assert "Version 2.0 is installed" in text(response)
    assert "continue with the first-time setup" in text(response)
    assert link_version(rig.root, "current") == "2.0"
    assert rig.reboots == ["reboot"]


def test_a_rejected_update_before_the_setup_returns_to_the_setup_page(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    rig = make_rig(tmp_path, signing_keys, configured=False)
    response = rig.upload(b"not a bundle")
    assert response.status_code == 422
    page = text(response)
    assert "First-time setup" in page
    assert "Nothing was installed." in page
    assert rig.reboots == []


def test_before_the_setup_only_the_update_is_opened_and_it_needs_a_csrf_token(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    rig = make_rig(tmp_path, signing_keys, configured=False)
    client = rig.env.client
    assert client.get("/system").status_code == 302  # still the first-time setup
    response = client.post(
        "/system/update",
        data={"bundle_file": (io.BytesIO(b"x"), "u.tipbundle"), "csrf_token": "wrong"},
        content_type="multipart/form-data",
    )
    assert response.status_code == 403
    assert rig.applied == []


def test_a_large_upload_is_linked_instead_of_copied_again(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    links: list[int] = []

    def apply(path: Path, rig: Rig) -> ApplyResult:
        links.append(path.stat().st_nlink)
        assert path.read_bytes() == payload
        raise UpdateRejected("not a real bundle")

    payload = b"x" * (700 * 1024)  # more than the 500 KiB kept in memory
    rig = make_rig(tmp_path, signing_keys, apply=apply)
    rig.upload(payload)
    # The parsed upload in the work directory was linked, not written a second time.
    assert links == [2]
    assert not list(tmp_path.glob("tip-upload-*"))
    assert not list(tmp_path.glob("tip-update-*"))


def test_a_small_upload_is_copied(tmp_path: Path, signing_keys: KeyPair) -> None:
    links: list[int] = []

    def apply(path: Path, rig: Rig) -> ApplyResult:
        links.append(path.stat().st_nlink)
        raise UpdateRejected("not a real bundle")

    rig = make_rig(tmp_path, signing_keys, apply=apply)
    rig.upload(b"small")
    assert links == [1]
