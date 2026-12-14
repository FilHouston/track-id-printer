# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""System files in update bundles (ADR 0022): allow-list, build, boot-time check and install."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

import pytest

from conftest import KeyPair
from track_id_printer.update.bundle import sign_manifest
from track_id_printer.update.commands import run_command
from track_id_printer.update.system_files import (
    EXEC_MODE,
    FILE_MODE,
    MAX_SYSTEM_FILE_BYTES,
    SystemFile,
    SystemFilesError,
    allowed_mode,
    collect_system_files,
    install_files,
    is_at_least,
    load_release_files,
    main,
    openssl_verifier,
    version_key,
)
from update_builders import within

UNIT = "/etc/systemd/system/track-id-printer.service"
ACTION = "/usr/local/lib/track-id-printer/privileged-action"


def _entry(path: str, data: bytes, mode: int = FILE_MODE) -> SystemFile:
    return SystemFile(path, len(data), hashlib.sha256(data).hexdigest(), mode)


# --- Allow-list ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "mode"),
    [
        (UNIT, FILE_MODE),
        ("/etc/systemd/system/tip-action@.service", FILE_MODE),
        ("/etc/systemd/system/tip-action@data-ro.service.d/10-data-mount.conf", FILE_MODE),
        ("/etc/systemd/system/track-id-printer.service.d/20-fix.conf", FILE_MODE),
        ("/etc/systemd/system/tip-new-helper.service", FILE_MODE),
        ("/etc/polkit-1/rules.d/50-track-id-printer.rules", FILE_MODE),
        ("/etc/NetworkManager/conf.d/10-track-id-printer.conf", FILE_MODE),
        ("/etc/NetworkManager/dnsmasq-shared.d/10-track-id-printer.conf", FILE_MODE),
        ("/etc/nftables.conf", FILE_MODE),
        ("/etc/track-id-printer/firewall.nft", FILE_MODE),
        ("/etc/sysctl.d/90-track-id-printer.conf", FILE_MODE),
        (ACTION, EXEC_MODE),
        ("/usr/local/lib/track-id-printer/bin/iw", EXEC_MODE),
        ("/usr/local/lib/track-id-printer/save-previous-log", EXEC_MODE),
        ("/usr/local/lib/track-id-printer/ethernet-profile", EXEC_MODE),
        ("/etc/systemd/system/tip-ethernet-profile.service", FILE_MODE),
        ("/etc/systemd/system/tip-log-save.service", FILE_MODE),
        ("/usr/local/lib/track-id-printer/bin/hwclock", EXEC_MODE),
    ],
)
def test_allowed_paths_and_their_modes(path: str, mode: int) -> None:
    assert allowed_mode(path) == mode


@pytest.mark.parametrize(
    "path",
    [
        # The boot guard, the system files step, their modules and units, the keys.
        "/etc/systemd/system/tip-boot-guard.service",
        "/etc/systemd/system/tip-boot-guard-watch.service",
        "/etc/systemd/system/tip-boot-guard.service.d/10-x.conf",
        "/etc/systemd/system/tip-system-files.service",
        "/etc/systemd/system/tip-system-files.service.d/10-x.conf",
        "/usr/local/lib/track-id-printer/boot-guard.py",
        "/usr/local/lib/track-id-printer/system-files.py",
        "/usr/local/lib/track-id-printer/tip_update_state.py",
        "/usr/local/lib/track-id-printer/tip_system_files.py",
        "/usr/local/share/track-id-printer/keys/tip-release-1.pem",
        # Anything that is not the application's own.
        "/etc/shadow",
        "/etc/sudoers.d/tip",
        "/etc/systemd/system/sshd.service",
        "/etc/systemd/system/nftables.service.d/10-x.conf",
        "/etc/systemd/system/multi-user.target.wants/track-id-printer.service",
        "/etc/systemd/system/track-id-printer.timer",
        "/etc/polkit-1/rules.d/49-other.rules",
        "/etc/NetworkManager/system-connections/tip-ethernet.nmconnection",
        "/etc/avahi/avahi-daemon.conf",
        "/usr/local/bin/tip",
        # Traversal and malformed paths.
        "/etc/track-id-printer/../shadow",
        "/etc/track-id-printer/./firewall.nft",
        "/etc/track-id-printer/..",
        "/etc/track-id-printer/a/b",
        "/usr/local/lib/track-id-printer/bin/../privileged-action",
        "//etc/nftables.conf",
        "/etc//nftables.conf",
        "etc/nftables.conf",
        "/etc/nftables.conf/",
        "/etc/track-id-printer/fïrewall.nft",
        "/etc/track-id-printer/" + "a" * 300,
        "",
        None,
        42,
    ],
)
def test_everything_else_is_refused(path: object) -> None:
    assert allowed_mode(path) is None


def test_a_system_file_enforces_path_mode_and_limits() -> None:
    with pytest.raises(SystemFilesError, match="not an allowed"):
        _entry("/etc/shadow", b"x")
    with pytest.raises(SystemFilesError, match="must have mode 0755"):
        _entry(ACTION, b"x", FILE_MODE)
    with pytest.raises(SystemFilesError, match="invalid size"):
        SystemFile(UNIT, MAX_SYSTEM_FILE_BYTES + 1, "0" * 64, FILE_MODE)
    with pytest.raises(SystemFilesError, match="invalid sha256"):
        SystemFile(UNIT, 1, "z" * 64, FILE_MODE)


# --- Build side ------------------------------------------------------------------------------


def _write(root: Path, path: str, data: bytes = b"x\n", mode: int = 0o644) -> Path:
    target = root / path.lstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    target.chmod(mode)
    return target


def test_collect_takes_allow_listed_files_only_sorted(tmp_path: Path) -> None:
    _write(tmp_path, UNIT, b"[Unit]\n")
    _write(tmp_path, ACTION, b"#!/bin/sh\n", 0o755)
    _write(tmp_path, "/etc/adjtime")
    _write(tmp_path, "/usr/local/lib/track-id-printer/boot-guard.py", mode=0o755)
    _write(tmp_path, "/etc/systemd/system/tip-boot-guard.service")
    found = collect_system_files(tmp_path)
    assert [(entry.path, entry.mode) for entry, _ in found] == [
        (UNIT, FILE_MODE),
        (ACTION, EXEC_MODE),
    ]
    entry, source = found[0]
    assert source == tmp_path / UNIT.lstrip("/")
    assert entry.sha256 == hashlib.sha256(b"[Unit]\n").hexdigest()
    assert entry.size == len(b"[Unit]\n")


def test_collect_refuses_symbolic_links(tmp_path: Path) -> None:
    _write(tmp_path, UNIT)
    link = tmp_path / "etc" / "nftables.conf"
    link.symlink_to(tmp_path / UNIT.lstrip("/"))
    with pytest.raises(SystemFilesError, match="symbolic link"):
        collect_system_files(tmp_path)


def test_collect_refuses_a_linked_directory(tmp_path: Path) -> None:
    _write(tmp_path, UNIT)
    real = tmp_path / "elsewhere"
    real.mkdir()
    (tmp_path / "etc" / "track-id-printer").symlink_to(real)
    with pytest.raises(SystemFilesError, match="symbolic link"):
        collect_system_files(tmp_path)


@pytest.mark.parametrize(("path", "mode"), [(UNIT, 0o755), (ACTION, 0o644)])
def test_collect_refuses_an_executable_bit_against_the_rule(
    tmp_path: Path, path: str, mode: int
) -> None:
    _write(tmp_path, path, mode=mode)
    with pytest.raises(SystemFilesError, match="executable bit"):
        collect_system_files(tmp_path)


def test_collect_refuses_oversized_files_and_empty_trees(tmp_path: Path) -> None:
    with pytest.raises(SystemFilesError, match="no allow-listed"):
        collect_system_files(tmp_path)
    _write(tmp_path, UNIT, b"x" * (MAX_SYSTEM_FILE_BYTES + 1))
    with pytest.raises(SystemFilesError, match="larger than"):
        collect_system_files(tmp_path)


def test_collect_refuses_special_files_at_allowed_paths(tmp_path: Path) -> None:
    fifo = tmp_path / "etc" / "nftables.conf"
    fifo.parent.mkdir(parents=True)
    os.mkfifo(fifo)
    with pytest.raises(SystemFilesError, match="not a regular file"):
        collect_system_files(tmp_path)


def test_command_line_lists_the_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path, ACTION, mode=0o755)
    assert main(["list", str(tmp_path)]) == 0
    assert capsys.readouterr().out == f"0755 {ACTION}\n"
    _write(tmp_path, UNIT, mode=0o755)
    assert main(["list", str(tmp_path)]) == 1
    assert "executable bit" in capsys.readouterr().err


# --- Boot side: verify a release -------------------------------------------------------------


def _release(
    root: Path,
    files: dict[str, tuple[bytes, str]],
    *,
    version: str = "2.0",
    key_id: str = "test",
    document: dict[str, object] | None = None,
) -> Path:
    """Write a release directory with system files and an unsigned manifest of format 2."""
    release = root / "releases" / version
    release.mkdir(parents=True)
    entries = []
    for path, (data, mode) in files.items():
        _write(release / "system", path, data)
        entries.append(
            {
                "path": path,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "mode": mode,
            }
        )
    manifest = {"format": 2, "version": version, "key_id": key_id, "system": entries}
    manifest.update(document or {})
    (release / "manifest.json").write_text(json.dumps(manifest), encoding="ascii")
    (release / "manifest.sig").write_bytes(bytes(64))
    return release


def _sign(release: Path, keys: KeyPair) -> None:
    signature = sign_manifest(
        (release / "manifest.json").read_bytes(), keys.private, runner=run_command
    )
    (release / "manifest.sig").write_bytes(signature)


def _accept(manifest: bytes, signature: bytes) -> str:
    return "test"


FILES = {UNIT: (b"[Unit]\n", "0644"), ACTION: (b"#!/bin/sh\n", "0755")}


def test_a_signed_release_is_verified_with_openssl(tmp_path: Path, signing_keys: KeyPair) -> None:
    release = _release(tmp_path, FILES)
    _sign(release, signing_keys)
    verify = openssl_verifier(signing_keys.keys_dir, openssl="openssl", scratch_dir=tmp_path)
    loaded = load_release_files(release, "2.0", verify)
    assert loaded is not None
    assert [(entry.path, entry.mode, data) for entry, data in loaded] == [
        (UNIT, FILE_MODE, b"[Unit]\n"),
        (ACTION, EXEC_MODE, b"#!/bin/sh\n"),
    ]


def test_a_tampered_manifest_or_another_key_is_refused(
    tmp_path: Path, signing_keys: KeyPair, other_keys: KeyPair
) -> None:
    release = _release(tmp_path, FILES)
    _sign(release, signing_keys)
    other = openssl_verifier(other_keys.keys_dir, openssl="openssl", scratch_dir=tmp_path)
    with pytest.raises(SystemFilesError, match="no installed key"):
        load_release_files(release, "2.0", other)
    manifest = release / "manifest.json"
    manifest.write_bytes(manifest.read_bytes().replace(b"2.0", b"2.1"))
    verify = openssl_verifier(signing_keys.keys_dir, openssl="openssl", scratch_dir=tmp_path)
    with pytest.raises(SystemFilesError, match="no installed key"):
        load_release_files(release, "2.0", verify)


def test_a_missing_openssl_verifies_nothing(tmp_path: Path, signing_keys: KeyPair) -> None:
    release = _release(tmp_path, FILES)
    _sign(release, signing_keys)
    verify = openssl_verifier(signing_keys.keys_dir, openssl=str(tmp_path / "no-openssl"))
    with pytest.raises(SystemFilesError, match="no installed key"):
        load_release_files(release, "2.0", verify)


def test_releases_without_system_files(tmp_path: Path) -> None:
    release = tmp_path / "releases" / "1.0"
    release.mkdir(parents=True)
    # First release of an image: no manifest at all.
    assert load_release_files(release, "1.0", _accept) is None
    # Installed by an older version: manifest without signature.
    (release / "manifest.json").write_text('{"format": 2}', encoding="ascii")
    assert load_release_files(release, "1.0", _accept) is None
    # A wheels-only bundle.
    (release / "manifest.sig").write_bytes(bytes(64))
    (release / "manifest.json").write_text('{"format": 1}', encoding="ascii")
    assert load_release_files(release, "1.0", _accept) is None


def test_the_signature_is_checked_before_the_manifest_is_parsed(tmp_path: Path) -> None:
    release = _release(tmp_path, FILES, document={"format": "not even parsed"})

    def refuse(manifest: bytes, signature: bytes) -> str:
        raise SystemFilesError("forged")

    with pytest.raises(SystemFilesError, match="forged"):
        load_release_files(release, "2.0", refuse)


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({"format": 3}, "unsupported manifest format"),
        ({"version": "1.0"}, "manifest is for '1.0'"),
        ({"key_id": "other"}, "names a key other than"),
        ({"system": [{"path": "/etc/shadow"}]}, "exactly path"),
        (
            {"system": [{"path": "/etc/shadow", "size": 1, "sha256": "0" * 64, "mode": "0644"}]},
            "not an allowed",
        ),
        ({"system": "all"}, "must be a list"),
    ],
)
def test_signed_but_invalid_manifests_are_refused(
    tmp_path: Path, document: dict[str, object], message: str
) -> None:
    release = _release(tmp_path, FILES, document=document)
    with pytest.raises(SystemFilesError, match=message):
        load_release_files(release, "2.0", _accept)


def test_manifest_must_be_a_json_object(tmp_path: Path) -> None:
    release = _release(tmp_path, FILES)
    (release / "manifest.json").write_text("[]", encoding="ascii")
    with pytest.raises(SystemFilesError, match="must be an object"):
        load_release_files(release, "2.0", _accept)
    (release / "manifest.json").write_bytes(b"\xff")
    with pytest.raises(SystemFilesError, match="not valid JSON"):
        load_release_files(release, "2.0", _accept)


def test_wrong_signature_length_is_refused(tmp_path: Path) -> None:
    release = _release(tmp_path, FILES)
    (release / "manifest.sig").write_bytes(bytes(63))
    with pytest.raises(SystemFilesError, match="wrong length"):
        load_release_files(release, "2.0", _accept)


def test_files_that_do_not_match_the_manifest_are_refused(tmp_path: Path) -> None:
    release = _release(tmp_path, FILES)
    unit = release / "system" / UNIT.lstrip("/")
    unit.write_bytes(b"[Unit]\nX")
    with pytest.raises(SystemFilesError, match="larger than"):
        load_release_files(release, "2.0", _accept)
    unit.write_bytes(b"[Unix]\n")
    with pytest.raises(SystemFilesError, match="does not match"):
        load_release_files(release, "2.0", _accept)
    unit.unlink()
    with pytest.raises(SystemFilesError, match="missing"):
        load_release_files(release, "2.0", _accept)


def test_a_release_file_behind_a_symbolic_link_is_refused(tmp_path: Path) -> None:
    release = _release(tmp_path, FILES)
    unit = release / "system" / UNIT.lstrip("/")
    copy = tmp_path / "copy"
    copy.write_bytes(unit.read_bytes())
    unit.unlink()
    unit.symlink_to(copy)
    with pytest.raises(SystemFilesError, match="cannot open"):
        load_release_files(release, "2.0", _accept)


# --- Boot side: install ----------------------------------------------------------------------


def _files(*items: tuple[str, bytes, int]) -> list[tuple[SystemFile, bytes]]:
    return [(_entry(path, data, mode), data) for path, data, mode in items]


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def test_install_writes_files_with_their_modes(tmp_path: Path) -> None:
    files = _files(
        (UNIT, b"[Unit]\n", FILE_MODE),
        ("/etc/systemd/system/track-id-printer.service.d/20-fix.conf", b"[Service]\n", FILE_MODE),
        (ACTION, b"#!/bin/sh\n", EXEC_MODE),
    )
    changed = install_files(files, tmp_path, owner=None)
    assert changed == (UNIT, "/etc/systemd/system/track-id-printer.service.d/20-fix.conf", ACTION)
    assert (tmp_path / UNIT.lstrip("/")).read_bytes() == b"[Unit]\n"
    assert _mode(tmp_path / UNIT.lstrip("/")) == 0o644
    assert _mode(tmp_path / ACTION.lstrip("/")) == 0o755
    drop_in_dir = tmp_path / "etc/systemd/system/track-id-printer.service.d"
    assert _mode(drop_in_dir) == 0o755
    # Nothing left behind but the targets.
    assert sorted(path.name for path in drop_in_dir.iterdir()) == ["20-fix.conf"]


def test_install_leaves_identical_files_alone_and_fixes_modes(tmp_path: Path) -> None:
    files = _files((UNIT, b"[Unit]\n", FILE_MODE))
    install_files(files, tmp_path, owner=None)
    assert install_files(files, tmp_path, owner=None) == ()
    (tmp_path / UNIT.lstrip("/")).chmod(0o666)
    assert install_files(files, tmp_path, owner=None) == (UNIT,)
    assert _mode(tmp_path / UNIT.lstrip("/")) == 0o644


def test_install_replaces_an_image_file(tmp_path: Path) -> None:
    _write(tmp_path, UNIT, b"old\n")
    assert install_files(_files((UNIT, b"new\n", FILE_MODE)), tmp_path, owner=None) == (UNIT,)
    assert (tmp_path / UNIT.lstrip("/")).read_bytes() == b"new\n"


def test_install_replaces_a_link_instead_of_following_it(tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.write_bytes(b"keep\n")
    target = tmp_path / UNIT.lstrip("/")
    target.parent.mkdir(parents=True)
    target.symlink_to(victim)
    install_files(_files((UNIT, b"new\n", FILE_MODE)), tmp_path, owner=None)
    assert not target.is_symlink()
    assert target.read_bytes() == b"new\n"
    assert victim.read_bytes() == b"keep\n"


def test_install_refuses_a_linked_directory_and_changes_nothing(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / "usr/local/lib").mkdir(parents=True)
    (tmp_path / "usr/local/lib/track-id-printer").symlink_to(elsewhere)
    files = _files((UNIT, b"[Unit]\n", FILE_MODE), (ACTION, b"#!/bin/sh\n", EXEC_MODE))
    with pytest.raises(SystemFilesError, match="not a directory"):
        install_files(files, tmp_path, owner=None)
    # The first file was prepared but never renamed into place.
    unit_dir = tmp_path / "etc/systemd/system"
    assert list(unit_dir.iterdir()) == []
    assert list(elsewhere.iterdir()) == []


def test_install_refuses_a_directory_at_the_target(tmp_path: Path) -> None:
    (tmp_path / UNIT.lstrip("/")).mkdir(parents=True)
    with pytest.raises(SystemFilesError, match="is a directory"):
        install_files(_files((UNIT, b"x", FILE_MODE)), tmp_path, owner=None)


def test_install_sets_the_owner(tmp_path: Path) -> None:
    owner = (os.getuid(), os.getgid())  # root on the device; the test user here
    install_files(_files((UNIT, b"x", FILE_MODE)), tmp_path, owner=owner)
    status = (tmp_path / UNIT.lstrip("/")).lstat()
    assert (status.st_uid, status.st_gid) == owner


def test_limits_mirrored_for_the_boot_step_agree_with_the_bundle_code() -> None:
    """The module cannot import the package (it is vendored), so it repeats a few limits."""
    from track_id_printer.update import bundle, manifest, system_files

    assert system_files.MAX_MANIFEST_BYTES == manifest.MAX_MANIFEST_BYTES
    assert system_files.SIGNATURE_BYTES == bundle.SIGNATURE_BYTES
    assert system_files.MAX_PUBLIC_KEYS == bundle.MAX_PUBLIC_KEYS
    assert system_files.OPENSSL_TIMEOUT_S == bundle.OPENSSL_TIMEOUT_S
    assert system_files.MANIFEST_FILE == bundle.MANIFEST_MEMBER
    assert system_files.SIGNATURE_FILE == bundle.SIGNATURE_MEMBER


@pytest.mark.parametrize("name", ["manifest.json", "manifest.sig", "system" + UNIT])
def test_a_fifo_in_a_release_is_refused_without_blocking(tmp_path: Path, name: str) -> None:
    release = _release(tmp_path, FILES)
    (release / name).unlink()
    os.mkfifo(release / name)
    with within(), pytest.raises(SystemFilesError, match="not a regular file"):
        load_release_files(release, "2.0", _accept)


@pytest.mark.parametrize(
    ("version", "floor", "expected"),
    [
        ("0.1.8", "0.1.8", True),
        ("0.1.8", "0.1.7", True),
        ("0.1.10", "0.1.9", True),
        ("1.0", "1.0.0", True),
        ("0.1.7", "0.1.8", False),
        ("0.2.0rc1", "0.2.0", False),
        ("0.2.0.post1", "0.2.0", True),
        ("0.2.0.dev1", "0.2.0a1", False),
        ("0.2.0", "not-a-version", False),
        ("0.2.0+local", "0.1.0", False),
        ("1abc", "0.1.0", False),
    ],
)
def test_is_at_least_compares_like_pep_440(version: str, floor: str, expected: bool) -> None:
    assert is_at_least(version, floor) is expected


def test_version_key_refuses_what_is_not_a_version() -> None:
    assert version_key(None) is None
    assert version_key("v1.0") is None
    assert version_key("1.0") == version_key("1")
