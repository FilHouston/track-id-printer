# Contributing

Thanks for your interest! This project is in early development. Issues,
measurements from real setups and pull requests are welcome.

Please read the [architecture](docs/architecture.md), in particular the
[invariants](docs/architecture.md#invariants): the device must never disturb a
running DJ set. Changes that weaken an invariant will not be merged.

## Ground rules

- Everything in this repository is written in English: code, comments,
  documentation, commit messages, issues and pull requests.
  The only exceptions are the German translations `README.de.md` and
  `docs/build-guide.de.md`. The English version is authoritative; when you
  change `README.md` or `docs/build-guide.md`, update the German file in the
  same pull request or say in the pull request that it needs updating. CI
  posts a warning (never a failure) when only the English file changed.
- Never commit manufacturer data: no firmware, no memory or network dumps of
  proprietary software, no real `export.pdb` files or music libraries. Test
  fixtures are generated synthetically by code in `tests/`.
- Packet captures from your own setup may only be contributed if they contain
  nothing but Pro DJ Link traffic, are reduced to the packets a test needs, and
  contain no personal data (track titles from your library count as personal
  data — replace them with synthetic ones).
- No secrets, no addresses from your private network, no personal data.

## Runtime dependencies

The device installs its dependencies from the lock file
`requirements/device.txt` (exact versions with hashes). When you add, remove or
change a runtime dependency in `pyproject.toml`, make the same change in
`requirements/device.in` and regenerate the lock file with Python 3.11:

```sh
pip-compile --generate-hashes --strip-extras --allow-unsafe \
    --output-file=requirements/device.txt requirements/device.in
```

The tests fail if the three files disagree.

## Workflow

1. Open an issue first for anything larger than a small fix, so we can agree on
   the approach.
2. Fork the repository and create a branch from `main`:
   `feat/<topic>`, `fix/<topic>`, `docs/<topic>`, `chore/<topic>`.
3. Make focused commits (see below) and open a pull request against `main`.
4. CI must be green. Pull requests are merged with squash merge.

Direct pushes to `main` are not possible; every change goes through a pull
request.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/):

```
<type>(<optional scope>): <summary in imperative mood>

<optional body: what and why>

Signed-off-by: Your Name <you@example.org>
```

Types: `feat`, `fix`, `docs`, `test`, `refactor`, `perf`, `build`, `ci`,
`chore`. Scopes follow the package layout, e.g. `prodj`, `library`,
`selection`, `ticket`, `printer`, `hardware`, `setup-ui`, `hw` (for the
`hardware/` design files).

The pull request title must also follow this format; it becomes the squash
commit title.

## Developer Certificate of Origin

This project uses the [Developer Certificate of Origin 1.1](https://developercertificate.org/)
(DCO) instead of a contributor license agreement. By adding a `Signed-off-by`
line to a commit, you certify that you wrote the change or otherwise have the
right to submit it under the project's licenses.

Sign off every commit with:

```sh
git commit -s
```

The `Signed-off-by` name and e-mail must match the commit author. A CI check
verifies this for every commit in a pull request. To fix a missing sign-off on
your last commit: `git commit --amend -s --no-edit`, then force-push **your
branch**.

## Development setup

Requirements: Python 3.11 or newer. No DJ equipment and no Raspberry Pi are
needed for development.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
pre-commit install
```

The pre-commit hooks for Ruff and reuse use the tools installed in the
virtual environment, so their versions always match CI. Activate the
environment (`. .venv/bin/activate`) before committing.

Checks (the same ones run in CI):

```sh
pre-commit run --all-files   # Ruff, format, reuse, private keys, YAML/TOML, whitespace
mypy
pytest
```

`pytest` always tests the `src/` of the checkout it runs in, also its
subprocesses, even if the virtual environment holds an editable install of
another checkout. One virtual environment can therefore serve several git
worktrees. Commands such as `track-id-printer simulate` still run the
installed checkout; in a worktree, call them as
`PYTHONPATH=src python -m track_id_printer ...`.

## Changelog

Do not edit `CHANGELOG.md` in a pull request. A change users would notice gets
a fragment file in [changelog.d/](changelog.d/), for example
`changelog.d/+tracklist-order.fixed.md` with the text of one bullet. Parallel
pull requests then never conflict over the changelog. File names, types and
the preview command are described in
[changelog.d/README.md](changelog.d/README.md); CI checks that all fragments
render.

## Simulation and running on a computer

The whole software stack is designed to be tested without DJ equipment or a
Raspberry Pi: recorded or synthetic packets, synthetic `export.pdb` fixtures,
and a simulation mode that renders the receipt to a PNG file.

`track-id-printer simulate` replays a scenario file (players, an optional
mixer, media with invented tracks and a timeline of loads, plays, button
presses) through the whole pipeline and writes the receipts as PNG files. It
needs no network, DJ equipment or Raspberry Pi and does not wait in real time.

```sh
track-id-printer simulate examples/scenarios/transition.toml --out out
track-id-printer simulate examples/scenarios/single-deck.toml --interactive
```

Every press is logged with the simulated time, whether a receipt was printed
and why each deck was or was not selected. With `--interactive` the scenario
runs in real time and every Enter key is a button press (`q` quits). Scenario
format and the example scenarios: [examples/scenarios/](examples/scenarios/).

The device service runs on a normal computer as well, with fake hardware,
PNG output instead of the printer and the web interface on localhost:

```sh
track-id-printer run --fake-hardware --no-wifi --settings /tmp/tip/settings.json \
    --assets /tmp/tip/assets --png-dir out
```

On stdin, Enter is a button press, `d` a double press and `l` a long press.
It listens for real Pro DJ Link packets on UDP 50000 and 50002 if the computer
is connected to a DJ network, and never sends on these ports. The web
interface alone: `track-id-printer web --settings /tmp/tip/settings.json`.

The Raspberry Pi OS image (pi-gen stage, read-only root, firewall, systemd
units, update boot guard) is described in [image/](image/).

## Tests

- Every change to protocol parsing, metadata lookup or track selection needs
  tests.
- Tests must run without network access, DJ equipment or Raspberry Pi
  hardware. Use synthetic packets, synthetic `export.pdb` fixtures built in
  code, and the fake hardware back ends.
- Type hints are required; `mypy` runs in strict mode.
- A change to the image can be checked with a built image:
  `sudo scripts/boot-image-in-container.sh IMAGE.img` boots it in a container
  and runs the first-time setup (see `image/README.md`).

## Releases

A release is published only after its image has run on a device:

1. For a test image without a release, start the workflow `Release image`
   manually (or open a pull request that changes the build); the image is kept
   as the artifact `track-id-printer-image` for 7 days.
2. Set the version in `pyproject.toml` and `src/track_id_printer/__init__.py`,
   run `towncrier build --version <version>` (moves the fragments from
   `changelog.d/` into `CHANGELOG.md` and deletes them), add an introduction
   to the new section if useful, update the link references at the end of
   `CHANGELOG.md` (`[Unreleased]` and the new version) and bring the
   documentation up to date in the same pull request: both READMEs,
   the build guide and its translation, `docs/`, `image/README.md`,
   `hardware/`, the status of the ADRs, the UNTESTED markers and the roadmap.
   Then push the tag `v<version>`. The workflow creates a **draft** release with the
   image and the unsigned update bundle; drafts are not visible to the public.
3. Sign the bundle offline: `scripts/sign-release.sh v<version>`.
4. Flash the image, check the first-time setup, printing and an update from
   the previous release on a device. The bundle carries the image's
   allow-listed system files (ADR 0022); if the release changes any of them,
   check after the update that `journalctl -u tip-system-files` lists them and
   that the changed behaviour is there, because the trial boot only rolls back
   what keeps the application from reporting healthy.
5. Replace the draft's placeholder text with complete release notes (what is
   new, what changed, what was fixed, known limitations, how to flash or
   update) instead of a pointer to the changelog, then publish the draft. If
   the test fails, delete the draft and its tag, fix the problem and start
   again with the same version.

## Licensing of contributions

Contributions are accepted under the license of the part of the repository
they touch: GPL-3.0-or-later for software and documentation, CERN-OHL-S-2.0 for
files under `hardware/`. New files must carry REUSE-compatible license
information (an SPDX header or an entry in `REUSE.toml`); `reuse lint` must
pass.

New third-party dependencies must be compatible with GPL-3.0-or-later and must
be added to [docs/licenses.md](docs/licenses.md) in the same pull request.
