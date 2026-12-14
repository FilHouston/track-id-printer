# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for applying bundles: checks, installation, failures and cleanup."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import KeyPair
from track_id_printer.update.apply import (
    ApplyResult,
    UpdateFailed,
    UpdateRejected,
    apply_bundle,
    check_manifest,
    required_free_bytes,
)
from track_id_printer.update.bundle import BundleReader, build_bundle, sign_manifest
from track_id_printer.update.manifest import Target, Version, parse_manifest
from track_id_printer.update.state import (
    UpdatePhase,
    link_version,
    read_state,
    rollback,
)
from track_id_printer.update.system_files import load_release_files, openssl_verifier
from update_builders import (
    TARGET,
    FakeRunner,
    make_wheel,
    manifest_document,
    raw_archive,
    signed_bundle,
    system_entry,
)

SELF_CHECK = ("-c", "import tinypkg")


def _apply(
    bundle: Path, root: Path, keys: KeyPair, runner: FakeRunner | None = None, **overrides: object
) -> ApplyResult:
    options: dict[str, object] = {
        "keys_dir": keys.keys_dir,
        "target": TARGET,
        "root": root,
        "runner": runner if runner is not None else FakeRunner(),
        "self_check": SELF_CHECK,
        "sync": lambda: None,
    }
    options.update(overrides)
    return apply_bundle(bundle, **options)  # type: ignore[arg-type]


def _releases(root: Path) -> list[str]:
    releases = root / "releases"
    return sorted(entry.name for entry in releases.iterdir()) if releases.is_dir() else []


def _snapshot(root: Path) -> list[str]:
    """Everything on disk below ``root`` except the staging area, as comparable text."""
    return sorted(
        f"{path.relative_to(root)} -> {path.readlink() if path.is_symlink() else ''}"
        for path in root.rglob("*")
        if "staging" not in path.parts
    )


# --- Pure checks -------------------------------------------------------------------------------


def _manifest(**changes: object) -> object:
    document = {**manifest_document({"payload/a.whl": b"x"}, version="2.0"), **changes}
    return parse_manifest(json.dumps(document).encode())


@pytest.mark.parametrize(
    ("changes", "installed", "signing_key", "message"),
    [
        ({}, "1.0", "test", None),
        ({}, None, "test", None),
        ({"min_version": "1.0"}, "1.0", "test", None),
        ({}, "2.0", "test", "not newer"),
        ({}, "2.0.0", "test", "not newer"),
        ({}, "3.0", "test", "not newer"),
        ({"version": "2.0rc1"}, "2.0", "test", "not newer"),
        ({"min_version": "1.5"}, "1.0", "test", "required minimum"),
        ({"name": "something-else"}, "1.0", "test", "not 'track-id-printer'"),
        ({"target": {"python_tag": "cp311", "platform_tag": "manylinux_2_28_aarch64",
                     "image_api": 1}}, "1.0", "test", "does not match"),
        ({"target": {"python_tag": "cp312", "platform_tag": "manylinux_2_28_aarch64",
                     "image_api": 2}}, "1.0", "test", "does not match"),
        ({}, "1.0", "other", "signed it"),
    ],
)  # fmt: skip
def test_check_manifest(
    changes: dict[str, object], installed: str | None, signing_key: str, message: str | None
) -> None:
    manifest = _manifest(**changes)
    call = {
        "signing_key_id": signing_key,
        "target": TARGET,
        "installed": None if installed is None else Version.parse(installed),
    }
    if message is None:
        check_manifest(manifest, **call)  # type: ignore[arg-type]
    else:
        with pytest.raises(UpdateRejected, match=message):
            check_manifest(manifest, **call)  # type: ignore[arg-type]


# --- Success paths -----------------------------------------------------------------------------


def test_apply_installs_with_real_venv_and_pip(tmp_path: Path, signing_keys: KeyPair) -> None:
    root = tmp_path / "data"
    first = signed_bundle(tmp_path, signing_keys.private, "1.0")
    second = signed_bundle(tmp_path, signing_keys.private, "1.1")
    # No runner given: the real python -m venv and pip install run here.
    result_one = apply_bundle(
        first,
        keys_dir=signing_keys.keys_dir,
        target=TARGET,
        root=root,
        self_check=SELF_CHECK,
    )
    assert result_one == ApplyResult("1.0", None, "test", trial=False)
    assert link_version(root, "current") == "1.0"
    assert read_state(root).phase is UpdatePhase.CONFIRMED

    result_two = apply_bundle(
        second,
        keys_dir=signing_keys.keys_dir,
        target=TARGET,
        root=root,
        self_check=SELF_CHECK,
    )
    assert result_two == ApplyResult("1.1", "1.0", "test", trial=True)
    assert link_version(root, "current") == "1.1"
    assert link_version(root, "previous") == "1.0"
    state = read_state(root)
    assert (state.phase, state.version, state.previous_version, state.boot_count) == (
        UpdatePhase.TRIAL,
        "1.1",
        "1.0",
        0,
    )
    assert (root / "releases" / "1.1" / "COMPLETE").is_file()
    assert (root / "releases" / "1.1" / "manifest.json").is_file()
    assert not (root / "staging").exists()
    output = subprocess.run(  # noqa: S603  # test: our own interpreter
        [
            str(root / "current" / "venv" / "bin" / "python"),
            "-c",
            "import tinypkg; print(tinypkg.VERSION)",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert output.strip() == "1.1"
    assert (root / "current").is_symlink()
    assert (root / "current").readlink() == Path("releases/1.1")
    # gpiozero and lgpio come from the operating system packages (ADR 0015).
    config = (root / "current" / "venv" / "pyvenv.cfg").read_text()
    assert "include-system-site-packages = true" in config


def test_heavy_steps_run_at_low_priority_and_in_order(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    runner = FakeRunner()
    bundle = signed_bundle(tmp_path, signing_keys.private, "1.0")
    _apply(bundle, tmp_path / "data", signing_keys, runner)
    steps = [call for call in runner.calls if "openssl" not in call]
    assert [("venv" in c, "pip" in c) for c in steps][:2] == [(True, False), (False, True)]
    assert all(call[:2] == ["nice", "-n"] for call in steps)
    assert steps[0][-3:-1] == ["venv", "--system-site-packages"]
    pip = steps[1]
    assert "--no-index" in pip
    assert "--no-deps" in pip
    assert "--ignore-installed" in pip
    assert pip[-1].endswith("tinypkg-1.0-py3-none-any.whl")
    assert steps[2][-1] == "import tinypkg"


def test_at_most_three_releases_are_kept(tmp_path: Path, signing_keys: KeyPair) -> None:
    root = tmp_path / "data"
    for minor in range(6):
        bundle = signed_bundle(tmp_path, signing_keys.private, f"1.{minor}")
        _apply(bundle, root, signing_keys)
        assert len(_releases(root)) <= 3
    assert _releases(root) == ["1.4", "1.5"]
    assert link_version(root, "current") == "1.5"
    assert link_version(root, "previous") == "1.4"


def test_incomplete_releases_and_stale_staging_are_cleaned(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    root = tmp_path / "data"
    _apply(signed_bundle(tmp_path, signing_keys.private, "1.0"), root, signing_keys)
    (root / "releases" / "1.5" / "venv").mkdir(parents=True)  # power loss during an install
    (root / "staging" / "old").mkdir(parents=True)
    _apply(signed_bundle(tmp_path, signing_keys.private, "1.1"), root, signing_keys)
    assert _releases(root) == ["1.0", "1.1"]
    assert not (root / "staging").exists()


def test_a_rolled_back_version_can_be_applied_again(tmp_path: Path, signing_keys: KeyPair) -> None:
    root = tmp_path / "data"
    _apply(signed_bundle(tmp_path, signing_keys.private, "1.0"), root, signing_keys)
    bundle = signed_bundle(tmp_path, signing_keys.private, "1.1")
    _apply(bundle, root, signing_keys)
    rollback(root, "test")
    assert link_version(root, "current") == "1.0"
    _apply(bundle, root, signing_keys)
    assert link_version(root, "current") == "1.1"
    assert read_state(root).phase is UpdatePhase.TRIAL


# --- Rejections: nothing is touched ------------------------------------------------------------


def _installed_root(tmp_path: Path, keys: KeyPair) -> Path:
    root = tmp_path / "data"
    _apply(signed_bundle(tmp_path, keys.private, "1.0"), root, keys)
    return root


def _signed_raw(keys: KeyPair, files: dict[str, bytes], document: dict[str, object]) -> bytes:
    """A correctly signed archive for a hand-made manifest."""
    manifest_bytes = json.dumps(document).encode()
    signature = sign_manifest(manifest_bytes, keys.private, runner=FakeRunner())
    return raw_archive(
        [("manifest.json", manifest_bytes), ("manifest.sig", signature), *files.items()]
    )


def test_rejects_without_touching_anything(
    tmp_path: Path, signing_keys: KeyPair, other_keys: KeyPair
) -> None:
    root = _installed_root(tmp_path, signing_keys)
    before = _snapshot(root)
    wheel = {"payload/a.whl": b"wheel"}
    good = manifest_document(wheel, version="2.0")
    cases: dict[str, tuple[bytes, str]] = {
        "wrong key": (
            (signed_bundle(tmp_path, other_keys.private, "2.0", key_id="other")).read_bytes(),
            "no installed key",
        ),
        "key id mismatch": (
            signed_bundle(tmp_path, signing_keys.private, "2.0", key_id="other").read_bytes(),
            "signed it",
        ),
        "wrong target": (
            signed_bundle(
                tmp_path, signing_keys.private, "2.0", target=Target("cp311", "any", 1)
            ).read_bytes(),
            "does not match",
        ),
        "min_version": (
            signed_bundle(tmp_path, signing_keys.private, "2.0", min_version="1.5").read_bytes(),
            "required minimum",
        ),
        "downgrade": (
            signed_bundle(tmp_path, signing_keys.private, "0.9").read_bytes(),
            "not newer",
        ),
        "hash mismatch": (
            _signed_raw(signing_keys, {"payload/a.whl": b"other"}, good),
            "SHA-256 mismatch",
        ),
        "extra member": (
            _signed_raw(signing_keys, {**wheel, "payload/b.whl": b"x"}, good),
            "extra member",
        ),
    }
    for label, (data, message) in cases.items():
        path = tmp_path / "bad.tipbundle"
        path.write_bytes(data)
        with pytest.raises(UpdateRejected, match=message):
            _apply(path, root, signing_keys)
        assert _snapshot(root) == before, label


def test_unsigned_and_tampered_bundles_are_rejected(tmp_path: Path, signing_keys: KeyPair) -> None:
    root = _installed_root(tmp_path, signing_keys)
    before = _snapshot(root)
    wheels = tmp_path / "w"
    wheels.mkdir()
    unsigned = tmp_path / "unsigned.tipbundle"
    build_bundle([make_wheel(wheels, "tinypkg", "2.0")], "2.0", TARGET, "test", unsigned)
    with pytest.raises(UpdateRejected, match="no installed key"):
        _apply(unsigned, root, signing_keys)
    signed = signed_bundle(tmp_path, signing_keys.private, "2.1")
    data = signed.read_bytes().replace(b'"2.1"', b'"9.9"', 1)
    signed.write_bytes(data)
    with pytest.raises(UpdateRejected, match="no installed key"):
        _apply(signed, root, signing_keys)
    assert _snapshot(root) == before


def test_rejects_oversize_bundle_and_missing_space(tmp_path: Path, signing_keys: KeyPair) -> None:
    root = _installed_root(tmp_path, signing_keys)
    before = _snapshot(root)
    bundle = signed_bundle(tmp_path, signing_keys.private, "2.0")
    with pytest.raises(UpdateRejected, match="larger than"):
        _apply(bundle, root, signing_keys, max_bytes=1000)
    needed: list[int] = []

    def free(_path: Path) -> int:
        needed.append(1)
        return required_free_bytes(parse_manifest(_manifest_bytes(bundle))) - 1

    with pytest.raises(UpdateRejected, match="free space"):
        _apply(bundle, root, signing_keys, free_bytes=free)
    assert needed
    assert _snapshot(root) == before


def _manifest_bytes(bundle: Path) -> bytes:
    with BundleReader.open(bundle) as reader:
        return reader.read_signed_part()[0]


# --- Failures during installation --------------------------------------------------------------


@pytest.mark.parametrize(("step", "message"), [
    ("venv", "venv creation failed: venv exploded"),
    ("pip", "wheel installation failed: pip exploded"),
    ("check", "self-check failed: check exploded"),
])  # fmt: skip
def test_failed_install_leaves_current_untouched(
    tmp_path: Path, signing_keys: KeyPair, step: str, message: str
) -> None:
    root = _installed_root(tmp_path, signing_keys)
    before = _snapshot(root)
    bundle = signed_bundle(tmp_path, signing_keys.private, "2.0")
    with pytest.raises(UpdateFailed, match=message):
        _apply(bundle, root, signing_keys, FakeRunner(fail_on=step))
    assert _snapshot(root) == before
    assert link_version(root, "current") == "1.0"
    assert read_state(root).phase is UpdatePhase.CONFIRMED


def test_a_release_keeps_its_signed_system_files_for_the_boot_step(
    tmp_path: Path, signing_keys: KeyPair
) -> None:
    """What an update installs is what the image's boot step verifies (ADR 0022)."""
    tree = tmp_path / "rootfs"
    unit = tree / "etc/systemd/system/track-id-printer.service"
    unit.parent.mkdir(parents=True)
    unit.write_bytes(b"[Unit]\nDescription=fixed\n")
    unit.chmod(0o644)
    root = tmp_path / "data"
    _apply(signed_bundle(tmp_path, signing_keys.private, "1.0"), root, signing_keys)
    bundle = signed_bundle(tmp_path, signing_keys.private, "2.0", system_root=tree)
    _apply(bundle, root, signing_keys)
    release = root / "releases" / "2.0"
    assert (release / "manifest.sig").stat().st_size == 64
    first = root / "releases" / "1.0"
    assert load_release_files(first, "1.0", openssl_verifier(signing_keys.keys_dir)) is None
    verify = openssl_verifier(signing_keys.keys_dir, openssl="openssl", scratch_dir=tmp_path)
    loaded = load_release_files(release, "2.0", verify)
    assert loaded is not None
    assert [(entry.path, data) for entry, data in loaded] == [
        ("/etc/systemd/system/track-id-printer.service", b"[Unit]\nDescription=fixed\n")
    ]


def test_required_space_counts_the_system_files(tmp_path: Path) -> None:
    document = {
        **manifest_document({"payload/a.whl": b"x"}, version="2.0"),
        "format": 2,
        "system": [system_entry("/etc/nftables.conf", b"y" * 1000)],
    }
    manifest = parse_manifest(json.dumps(document).encode())
    assert required_free_bytes(manifest) == required_free_bytes(_manifest()) + 3000  # type: ignore[arg-type]
