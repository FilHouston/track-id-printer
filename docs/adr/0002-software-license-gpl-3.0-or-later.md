# 0002: Software license GPL-3.0-or-later

- Status: accepted
- Date: 2026-12-04

## Context

The software is meant to be freely usable and rebuildable. Improvements made
by people who distribute modified devices should flow back to the community.
The device is a typical embedded product: someone could sell a closed,
modified version on pre-built hardware.

## Decision

All software and its documentation are licensed under
**GPL-3.0-or-later**. Every source file carries an SPDX license identifier
header with `GPL-3.0-or-later` and an SPDX copyright line; files that
cannot carry a header are covered by `REUSE.toml`. The repository is
[REUSE](https://reuse.software/) compliant, checked by `reuse lint` in CI.

Contributions are accepted under the Developer Certificate of Origin
(`Signed-off-by`) instead of a contributor license agreement.

Every third-party dependency must be compatible with GPL-3.0-or-later and is
listed in [docs/licenses.md](../licenses.md).

## Consequences

- Distributors of devices must provide the corresponding source code,
  including modifications. GPL-3.0's installation-information clause also
  means that people who buy a pre-built device can replace its software.
- Dependencies under GPL-incompatible licenses (for example EPL-2.0 without a
  secondary-license notice) cannot be used; see ADR 0011.
- No CLA means the project cannot be relicensed without the consent of all
  contributors. This is intended.

## Alternatives considered

- **MIT / Apache-2.0:** maximally permissive, but allows closed derivative
  devices.
- **AGPL-3.0:** the network clause adds nothing for a device without a public
  network service.
- **GPL-2.0-only:** lacks GPL-3.0's protection against locked-down hardware
  and is incompatible with Apache-2.0 dependencies.
