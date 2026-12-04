# 0010: Hardware-free testability and simulation

- Status: accepted
- Date: 2026-12-04

## Context

Contributors rarely have several generations of DJ players at home. The main
development setup has CDJ-900NXS players only. Compatibility with CDJ-2000NXS2
and CDJ-3000 has to be verified separately. Real `export.pdb` files and
firmware must not be committed.

## Decision

- Protocol parsing, PDB parsing, selection and receipt layout are pure
  functions with unit tests.
- Packet captures used in tests contain only Pro DJ Link packets, as few as a
  test needs, and no personal data. Where possible, packets are built in code
  from documented field layouts instead.
- Synthetic `export.pdb` files are produced by a fixture builder in `tests/`
  with invented tracks; `*.pdb` files are ignored by git.
- The NFS client is tested against an in-process fake server, including stale
  handles, timeouts and lost replies.
- A simulation mode runs the full service on a normal computer: replay a
  capture or scenario, press the button via the keyboard, write receipts as PNG.
- Every hardware component has a fake implementation.
- Real-hardware compatibility is a separate milestone (M6) with a written test
  protocol.

## Consequences

- CI runs everything on standard GitHub-hosted runners without special
  hardware.
- The fixture builder must stay close to the real format; differences are
  found in M3/M6 and turned into new synthetic test cases.

## Alternatives considered

- **Tests against real exports:** not shareable (manufacturer format with
  personal music libraries) and not reproducible in CI.
- **Hardware-in-the-loop CI on a self-hosted runner:** not acceptable for a
  public repository (security of self-hosted runners) and not needed.
