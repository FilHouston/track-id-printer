# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The image's boot step for system files (ADR 0022): wrapper, unit ordering and build wiring.

The checks of the module itself are in ``test_update_system_files.py``; here
the wrapper on the read-only root runs against temporary directories, with the
vendored modules loaded from the application's sources as the image build
installs them.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from conftest import KeyPair
from image_scripts import IMAGE_DIR, REPOSITORY_ROOT, load_script, vendored_copies
from track_id_printer.update.bundle import sign_manifest
from track_id_printer.update.commands import run_command
from track_id_printer.update.system_files import allowed_mode, collect_system_files

UPDATE_SOURCES = REPOSITORY_ROOT / "src" / "track_id_printer" / "update"
SYSTEM_FILES_SOURCE = UPDATE_SOURCES / "system_files.py"
LIB_DIR = IMAGE_DIR / "files" / "usr" / "local" / "lib" / "track-id-printer"
UNIT_DIR = IMAGE_DIR / "files" / "etc" / "systemd" / "system"

# The wrapper imports the vendored copies under these names.
vendored_state = load_script(UPDATE_SOURCES / "state.py", "tip_update_state")
vendored_files = load_script(SYSTEM_FILES_SOURCE, "tip_system_files")
step = load_script(LIB_DIR / "system-files.py", "tip_system_files_step")

UNIT = "/etc/systemd/system/track-id-printer.service"
POLKIT = "/etc/polkit-1/rules.d/50-track-id-printer.rules"
SYSCTL = "/etc/sysctl.d/90-track-id-printer.conf"


class Device:
    """A data partition with releases 1.0 (previous) and 2.0 (current) and an empty root."""

    def __init__(self, base: Path) -> None:
        self.data = base / "data"
        self.root = base / "root"
        self.root.mkdir()
        self.floor = base / "system-files-floor"
        self.floor.write_text("1.0\n", encoding="ascii")
        self.commands: list[list[str]] = []
        self.command_status = 0
        for version in ("1.0", "2.0"):
            release = self.data / "releases" / version
            release.mkdir(parents=True)
            (release / "COMPLETE").write_text("")
        vendored_state.switch_link(self.data, "previous", "1.0")
        vendored_state.switch_link(self.data, "current", "2.0")

    def ship(self, version: str, files: dict[str, bytes], *, key_id: str = "test") -> Path:
        """Give a release system files and an (unsigned) manifest of format 2."""
        release = self.data / "releases" / version
        entries = []
        for path, data in files.items():
            target = release / "system" / path.lstrip("/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            mode = allowed_mode(path)
            assert mode is not None
            entries.append(
                {
                    "path": path,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "mode": f"{mode:04o}",
                }
            )
        manifest = {"format": 2, "version": version, "key_id": key_id, "system": entries}
        (release / "manifest.json").write_text(json.dumps(manifest), encoding="ascii")
        (release / "manifest.sig").write_bytes(bytes(64))
        return release

    def run(self, args: Sequence[str]) -> int:
        self.commands.append(list(args))
        return self.command_status

    def env(self, **changes: Any) -> Any:
        options: dict[str, Any] = {
            "root": self.data,
            "target_root": self.root,
            "floor_file": self.floor,
            "owner": None,
            "runner": self.run,
            "verify": lambda manifest, signature: "test",
        }
        options.update(changes)
        return step.Environment(**options)

    def installed(self, path: str) -> bytes | None:
        target = self.root / path.lstrip("/")
        return target.read_bytes() if target.exists() else None


@pytest.fixture
def device(tmp_path: Path) -> Device:
    return Device(tmp_path)


RELOAD = [step.SYSTEMCTL, "daemon-reload"]
REQUEUE = [step.SYSTEMCTL, "start", "--no-block", "default.target"]


def test_the_current_release_files_are_installed_and_units_reloaded(device: Device) -> None:
    device.ship("2.0", {UNIT: b"[Unit]\nDescription=2.0\n", POLKIT: b"// 2.0\n"})
    assert step.run_apply(device.env()) == 0
    assert device.installed(UNIT) == b"[Unit]\nDescription=2.0\n"
    assert device.installed(POLKIT) == b"// 2.0\n"
    assert device.commands == [RELOAD, REQUEUE]


def test_nothing_is_reloaded_when_nothing_changed(device: Device) -> None:
    device.ship("2.0", {UNIT: b"[Unit]\n"})
    step.run_apply(device.env())
    device.commands.clear()
    assert step.run_apply(device.env()) == 0
    assert device.commands == []


def test_files_other_than_units_need_no_reload(device: Device) -> None:
    device.ship("2.0", {POLKIT: b"// rule\n"})
    assert step.run_apply(device.env()) == 0
    assert device.commands == []


def test_sysctl_files_are_applied(device: Device) -> None:
    device.ship("2.0", {SYSCTL: b"net.ipv4.ip_forward = 0\n"})
    assert step.run_apply(device.env()) == 0
    assert device.commands == [[step.SYSTEMD_SYSCTL, SYSCTL]]


def test_failed_commands_are_reported(device: Device) -> None:
    device.ship("2.0", {UNIT: b"[Unit]\n", SYSCTL: b"x = 1\n"})
    device.command_status = 1
    assert step.run_apply(device.env()) == 1
    # The files are in place; only the reload failed.
    assert device.installed(UNIT) == b"[Unit]\n"
    assert device.commands == [RELOAD, [step.SYSTEMD_SYSCTL, SYSCTL]]


def test_a_release_without_system_files_leaves_the_image_alone(device: Device) -> None:
    assert step.run_apply(device.env()) == 0
    assert list(device.root.iterdir()) == []
    assert device.commands == []


def test_no_release_leaves_the_image_alone(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    env = step.Environment(root=data, target_root=tmp_path, owner=None, verify=None)
    assert step.run_apply(env) == 0


def test_an_incomplete_release_is_ignored(device: Device) -> None:
    device.ship("2.0", {UNIT: b"[Unit]\n"})
    (device.data / "releases" / "2.0" / "COMPLETE").unlink()
    assert step.run_apply(device.env()) == 0
    assert device.installed(UNIT) is None


def _trial(device: Device, boot_count: int) -> None:
    trial = vendored_state.begin_trial("2.0", "1.0")
    vendored_state.write_state(
        device.data,
        vendored_state.UpdateState(trial.phase, trial.version, trial.previous_version, boot_count),
    )


def test_a_trial_boot_applies_the_release_on_trial(device: Device) -> None:
    device.ship("1.0", {UNIT: b"1.0\n"})
    device.ship("2.0", {UNIT: b"2.0\n"})
    _trial(device, boot_count=1)
    step.run_apply(device.env())
    assert device.installed(UNIT) == b"2.0\n"
    # Read only: the guard counts the boot, not this step.
    assert vendored_state.read_state(device.data).boot_count == 1


def test_a_boot_the_guard_rolls_back_applies_the_previous_release(device: Device) -> None:
    device.ship("1.0", {UNIT: b"1.0\n"})
    device.ship("2.0", {UNIT: b"2.0\n"})
    _trial(device, boot_count=vendored_state.MAX_TRIAL_BOOTS)
    step.run_apply(device.env())
    assert device.installed(UNIT) == b"1.0\n"
    # The guard itself does the rollback later in this boot.
    assert vendored_state.link_version(device.data, "current") == "2.0"
    assert vendored_state.read_state(device.data).phase is vendored_state.UpdatePhase.TRIAL


@pytest.mark.parametrize("floor", ["2.0", "1.5", "2.0.0"])
def test_a_release_at_or_above_the_floor_gets_its_files(device: Device, floor: str) -> None:
    device.ship("2.0", {UNIT: b"2.0\n"})
    device.floor.write_text(f"{floor}\n", encoding="ascii")
    assert step.run_apply(device.env()) == 0
    assert device.installed(UNIT) == b"2.0\n"


def test_a_release_below_the_floor_gets_no_system_files(
    device: Device, capsys: pytest.CaptureFixture[str]
) -> None:
    # Code running as tip can put an old signed release on /data and point
    # current at it; the image's floor keeps its system files out.
    device.ship("2.0", {UNIT: b"old and vulnerable\n"})
    device.floor.write_text("2.0.1\n", encoding="ascii")
    assert step.run_apply(device.env()) == 0
    assert device.installed(UNIT) is None
    assert "older than 2.0.1" in capsys.readouterr().out


def test_a_rollback_below_the_floor_keeps_the_image_files(device: Device) -> None:
    device.ship("1.0", {UNIT: b"1.0\n"})
    device.ship("2.0", {UNIT: b"2.0\n"})
    device.floor.write_text("2.0\n", encoding="ascii")
    _trial(device, boot_count=vendored_state.MAX_TRIAL_BOOTS)
    step.run_apply(device.env())
    assert device.installed(UNIT) is None


@pytest.mark.parametrize("content", [None, b"", b"latest\n", b"\xff", b"1" * 200])
def test_without_a_valid_floor_nothing_is_installed(device: Device, content: bytes | None) -> None:
    device.ship("2.0", {UNIT: b"2.0\n"})
    if content is None:
        device.floor.unlink()
    else:
        device.floor.write_bytes(content)
    assert step.run_apply(device.env()) == 0
    assert device.installed(UNIT) is None


def test_a_forged_release_installs_nothing(device: Device) -> None:
    device.ship("2.0", {UNIT: b"[Unit]\n", POLKIT: b"// rule\n"})

    def refuse(manifest: bytes, signature: bytes) -> str:
        raise vendored_files.SystemFilesError("no installed key verifies the release manifest")

    with pytest.raises(vendored_files.SystemFilesError):
        step.run_apply(device.env(verify=refuse))
    assert list(device.root.iterdir()) == []


def test_main_reports_a_failure_with_exit_status_one(
    device: Device, capsys: pytest.CaptureFixture[str]
) -> None:
    device.ship("2.0", {UNIT: b"[Unit]\n"})
    empty_keys = device.data.parent / "keys"
    empty_keys.mkdir()
    args = [
        "apply", "--data-dir", str(device.data), "--keys-dir", str(empty_keys),
        "--floor-file", str(device.floor),
    ]  # fmt: skip
    assert step.main(args) == 1
    assert "not applied" in capsys.readouterr().out


def test_end_to_end_with_a_real_signature(device: Device, signing_keys: KeyPair) -> None:
    release = device.ship("2.0", {UNIT: b"[Unit]\nDescription=signed\n"})
    manifest = (release / "manifest.json").read_bytes()
    signature = sign_manifest(manifest, signing_keys.private, runner=run_command)
    (release / "manifest.sig").write_bytes(signature)
    verify = vendored_files.openssl_verifier(
        signing_keys.keys_dir, openssl="openssl", scratch_dir=device.data.parent
    )
    assert step.run_apply(device.env(verify=verify)) == 0
    assert device.installed(UNIT) == b"[Unit]\nDescription=signed\n"
    # Tampering with an installed release after the update is caught at the next boot.
    (release / "system" / UNIT.lstrip("/")).write_bytes(b"[Unit]\nDescription=evil\n")
    with pytest.raises(vendored_files.SystemFilesError, match="does not match"):
        step.run_apply(device.env(verify=verify))


# --- The unit: early, after /data, before everything it configures ------------------------------


def _unit(path: Path) -> dict[str, list[str]]:
    """Return every ``Key=value`` of a unit file, values split on white space."""
    values: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith(("#", "[")):
            key, value = line.split("=", 1)
            values.setdefault(key.strip(), []).extend(value.split())
    return values


def test_the_unit_runs_early_after_data_and_before_its_consumers() -> None:
    unit = _unit(UNIT_DIR / "tip-system-files.service")
    assert unit["DefaultDependencies"] == ["no"]
    assert unit["RequiresMountsFor"] == ["/data"]
    assert {"sysinit.target", "nftables.service", "shutdown.target"} <= set(unit["Before"])
    assert unit["WantedBy"] == ["sysinit.target"]
    assert unit["Type"] == ["oneshot"]
    assert unit["ExecStart"] == [
        "/usr/bin/python3",
        "/usr/local/lib/track-id-printer/system-files.py",
        "apply",
    ]
    # Nothing is pulled in, and nothing waits for anything but /data: a missing
    # partition or a failure leaves the image's own files and the boot goes on.
    assert not {"Requires", "Wants", "After", "Requisite", "BindsTo"} & unit.keys()


def test_every_other_unit_starts_after_sysinit_and_does_not_depend_on_the_step() -> None:
    for path in UNIT_DIR.glob("*.service"):
        if path.name == "tip-system-files.service":
            continue
        unit = _unit(path)
        if path.name == "tip-ethernet-profile.service":
            # Early on purpose (before NetworkManager's profiles are read) and ordered after
            # the step only, so that it uses the release's script; it does not require it.
            assert unit["After"] == ["local-fs.target", "tip-system-files.service"]
            assert not {"Requires", "Requisite", "BindsTo"} & unit.keys()
            continue
        # Default dependencies order a unit after sysinit.target, and so after the step.
        assert unit.get("DefaultDependencies", ["yes"]) != ["no"], path.name
        assert "sysinit.target" not in unit.get("Before", []), path.name
        everything = " ".join(word for words in unit.values() for word in words)
        assert "tip-system-files" not in everything, path.name


def test_the_image_build_enables_the_unit_and_makes_the_script_executable() -> None:
    chroot = (IMAGE_DIR / "pi-gen/stage-tip/02-system/00-run-chroot.sh").read_text("utf-8")
    enable = chroot[chroot.index("systemctl enable") :].split("\n\n")[0]
    assert "tip-system-files.service" in enable.split()
    files = (IMAGE_DIR / "pi-gen/stage-tip/01-files/00-run.sh").read_text("utf-8")
    assert '"${ROOTFS_DIR}/usr/local/lib/track-id-printer/system-files.py"' in files


# --- Build wiring: one module, one allow-list ------------------------------------------------


def test_the_build_copies_the_module_under_the_name_the_step_imports() -> None:
    copies = vendored_copies()
    source = copies["usr/local/lib/track-id-printer/tip_system_files.py"]
    assert REPOSITORY_ROOT / source == SYSTEM_FILES_SOURCE
    assert not list((IMAGE_DIR / "files").rglob("tip_system_files*"))
    text = (LIB_DIR / "system-files.py").read_text(encoding="utf-8")
    assert "import tip_system_files as system_files" in text
    assert "import tip_update_state as state" in text


def test_the_module_can_be_vendored() -> None:
    """The copy must not import anything from the application package."""
    tree = ast.parse(SYSTEM_FILES_SOURCE.read_text(encoding="utf-8"))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    assert not [name for name in modules if name.startswith("track_id_printer")]


PROTECTED = [
    "/etc/systemd/system/tip-boot-guard.service",
    "/etc/systemd/system/tip-boot-guard-watch.service",
    "/etc/systemd/system/tip-system-files.service",
    "/usr/local/lib/track-id-printer/boot-guard.py",
    "/usr/local/lib/track-id-printer/system-files.py",
    "/usr/local/lib/track-id-printer/tip_update_state.py",
    "/usr/local/lib/track-id-printer/tip_system_files.py",
    "/usr/local/share/track-id-printer/keys/tip-release-1.pem",
    "/usr/local/share/track-id-printer/system-files-floor",
]


def test_a_bundle_carries_exactly_the_allow_listed_files_of_the_assembled_image(
    tmp_path: Path,
) -> None:
    out = tmp_path / "rootfs"
    result = subprocess.run(  # noqa: S603  # fixed arguments, no shell
        [str(IMAGE_DIR / "scripts" / "assemble-rootfs.sh"), str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    found = {entry.path: entry.mode for entry, _ in collect_system_files(out)}
    assert found == {
        "/etc/NetworkManager/conf.d/10-track-id-printer.conf": 0o644,
        "/etc/NetworkManager/dnsmasq-shared.d/10-track-id-printer.conf": 0o644,
        "/etc/nftables.conf": 0o644,
        "/etc/polkit-1/rules.d/50-track-id-printer.rules": 0o644,
        "/etc/sysctl.d/90-track-id-printer.conf": 0o644,
        "/etc/systemd/system/tip-action@.service": 0o644,
        "/etc/systemd/system/tip-action@data-ro.service.d/10-data-mount.conf": 0o644,
        "/etc/systemd/system/tip-bluetooth-on.service": 0o644,
        "/etc/systemd/system/tip-ethernet-profile.service": 0o644,
        "/etc/systemd/system/tip-log-save.service": 0o644,
        "/etc/systemd/system/tip-rtc-load.service": 0o644,
        "/etc/systemd/system/tip-wifi-off.service": 0o644,
        "/etc/systemd/system/track-id-printer.service": 0o644,
        "/etc/track-id-printer/firewall.nft": 0o644,
        "/usr/local/lib/track-id-printer/bin/hwclock": 0o755,
        "/usr/local/lib/track-id-printer/bin/iw": 0o755,
        "/usr/local/lib/track-id-printer/ethernet-profile": 0o755,
        "/usr/local/lib/track-id-printer/privileged-action": 0o755,
        "/usr/local/lib/track-id-printer/save-previous-log": 0o755,
    }
    # What recovers from a bad bundle is in the image and never in a bundle.
    for path in PROTECTED:
        assert (out / path.lstrip("/")).is_file(), path
        assert allowed_mode(path) is None, path
    # The floor defaults to the image's own version and never comes from a bundle.
    project = tomllib.loads((REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    floor_file = out / "usr/local/share/track-id-printer/system-files-floor"
    assert floor_file.read_text("ascii") == project["project"]["version"] + "\n"
    assert step.read_floor(floor_file) == project["project"]["version"]
    # The script lists what it found, for the build log.
    assert "0755 /usr/local/lib/track-id-printer/privileged-action" in result.stdout


def test_the_floor_can_be_set_for_the_build(tmp_path: Path) -> None:
    script = str(IMAGE_DIR / "scripts" / "assemble-rootfs.sh")
    env = {**os.environ, "TIP_SYSTEM_FILES_FLOOR": "0.3.0rc1"}
    subprocess.run([script, str(tmp_path / "a")], env=env, capture_output=True, check=True)  # noqa: S603
    floor = tmp_path / "a/usr/local/share/track-id-printer/system-files-floor"
    assert floor.read_text("ascii") == "0.3.0rc1\n"
    env["TIP_SYSTEM_FILES_FLOOR"] = "latest"
    result = subprocess.run(  # noqa: S603  # fixed arguments, no shell
        [script, str(tmp_path / "b")], env=env, capture_output=True, check=False
    )
    assert result.returncode != 0
    assert b"invalid floor version" in result.stderr
