# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""``track-id-printer-bundle``: build, sign, verify and inspect update bundles.

A tool for maintainers and the release build, not part of the device service.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from track_id_printer.update.bundle import (
    APPLICATION_NAME,
    BundleError,
    BundleReader,
    build_bundle,
    sign_bundle,
    verify_with_keys,
)
from track_id_printer.update.manifest import Manifest, ManifestError, Target, parse_manifest

EXIT_FAILURE = 1


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser."""
    parser = argparse.ArgumentParser(
        prog="track-id-printer-bundle",
        description="Build, sign, verify and inspect update bundles (ADR 0015).",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    build = commands.add_parser("build", help="build an unsigned bundle from wheel files")
    build.add_argument("wheels", nargs="+", type=Path, help="the application and dependency wheels")
    build.add_argument("--version", required=True, help="application version (PEP 440)")
    build.add_argument("--python-tag", required=True, help="for example cp313")
    build.add_argument("--platform-tag", required=True, help="for example manylinux_2_28_aarch64")
    build.add_argument("--image-api", required=True, type=int, help="image API level")
    build.add_argument("--key-id", required=True, help="id of the key that will sign the bundle")
    build.add_argument("--min-version", default="0", help="oldest version this may replace")
    build.add_argument(
        "--system-root",
        type=Path,
        help="assembled image tree (image/scripts/assemble-rootfs.sh); its allow-listed "
        "system files go into the bundle (format 2, ADR 0022)",
    )
    build.add_argument("--name", default=APPLICATION_NAME, help=argparse.SUPPRESS)
    build.add_argument("--out", required=True, type=Path, help="output file (.tipbundle)")

    sign = commands.add_parser("sign", help="sign a bundle in place (offline, manual step)")
    sign.add_argument("bundle", type=Path)
    sign.add_argument("--key", required=True, type=Path, help="Ed25519 private key (PEM)")

    verify = commands.add_parser("verify", help="check signature and payload of a bundle")
    verify.add_argument("bundle", type=Path)
    verify.add_argument(
        "--keys-dir", required=True, type=Path, help="directory with <key_id>.pem public keys"
    )

    inspect = commands.add_parser("inspect", help="show the manifest (signature not checked)")
    inspect.add_argument("bundle", type=Path)
    return parser


def _describe(manifest: Manifest) -> str:
    target = manifest.target
    lines = [
        f"name:        {manifest.name}",
        f"version:     {manifest.version}",
        f"min_version: {manifest.min_version}",
        f"target:      {target.python_tag} {target.platform_tag} image_api={target.image_api}",
        f"key_id:      {manifest.key_id}",
        f"format:      {manifest.format}",
        "files:",
        *(f"  {item.path}  {item.size} bytes  {item.sha256}" for item in manifest.files),
    ]
    if manifest.system:
        lines += [
            "system:",
            *(
                f"  {item.mode:04o} {item.path}  {item.size} bytes  {item.sha256}"
                for item in manifest.system
            ),
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Run the tool and return the process exit code."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "build":
            target = Target(args.python_tag, args.platform_tag, args.image_api)
            manifest = build_bundle(
                args.wheels,
                args.version,
                target,
                args.key_id,
                args.out,
                name=args.name,
                min_version=args.min_version,
                system_root=args.system_root,
            )
            print(
                f"built unsigned bundle {args.out} (version {manifest.version}, "
                f"{len(manifest.system)} system files)"
            )
        elif args.command == "sign":
            manifest = sign_bundle(args.bundle, args.key)
            print(f"signed {args.bundle} (version {manifest.version})")
        elif args.command == "verify":
            with BundleReader.open(args.bundle) as reader:
                manifest_bytes, signature = reader.read_signed_part()
                key_id = verify_with_keys(manifest_bytes, signature, args.keys_dir)
                manifest = parse_manifest(manifest_bytes)
                if manifest.key_id != key_id:
                    raise BundleError(f"manifest names key {manifest.key_id}, {key_id} signed")
                reader.read_payload(manifest, None)
            print(f"ok: version {manifest.version}, signed by {key_id}")
        else:
            with BundleReader.open(args.bundle) as reader:
                manifest_bytes, _ = reader.read_signed_part()
            print(_describe(parse_manifest(manifest_bytes)))
    except (BundleError, ManifestError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_FAILURE
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
