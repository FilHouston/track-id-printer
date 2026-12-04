# 0011: Own protocol, NFS and database parsers

- Status: accepted
- Date: 2026-12-04

## Context

The core building blocks — Pro DJ Link packet parsing, a read-only NFSv2
client and an `export.pdb` parser — exist in other open-source projects, but
under licenses that differ in GPL-3.0 compatibility (see
[docs/licenses.md](../licenses.md)):

- The most complete Java implementations are EPL-2.0 (beat-link) or EPL-2.0
  with MPL-2.0/LGPL-3.0 as secondary licenses (crate-digger, including its
  Kaitai Struct format descriptions). Plain EPL-2.0 is not GPL-compatible.
- The protocol documentation that the community relies on has no explicit
  license for its prose.
- python-prodj-link (Apache-2.0) contains a Python NFSv2 client and PDB
  parser; Apache-2.0 code may be used in GPL-3.0 projects.
- pyrekordbox (MIT) does not parse `export.pdb`.

The needed subset is small: a few packet types, five NFS procedures, and the
track and artist tables of the database.

## Decision

- The project writes its own packet parser, NFSv2 client and `export.pdb`
  parser in Python, using only the standard library (plus `construct` if it
  proves useful).
- Protocol and file-format **facts** (ports, offsets, field meanings) may be
  taken from public documentation and other implementations. **Code, prose,
  tables and diagrams** from EPL-only sources (beat-link, dysentery) and from
  unlicensed documentation are never copied.
- Code from Apache-2.0, MIT or BSD sources may be adapted if it is attributed
  in the file header and in `docs/licenses.md`.
- crate-digger's Kaitai Struct descriptions are not used for now. If they are
  ever needed, they are taken under their LGPL-3.0-only option, kept unmodified
  in a separate directory with their original notices, and annotated in
  `REUSE.toml`.
- The documentation credits the community projects whose published research
  made this possible.

## Consequences

- No license uncertainty in the core; the whole project stays
  GPL-3.0-or-later.
- More own code to write and test; mitigated by the small subset needed and
  by synthetic fixtures (ADR 0010).
- Parsers are designed for untrusted input (bounded lengths, offsets and page
  chains).

## Alternatives considered

- **Generate a parser from crate-digger's `.ksy` files:** possible via the
  LGPL-3.0-only option, but adds the Kaitai runtime and a mixed-license file
  for a small benefit.
- **Depend on python-prodj-link:** license-compatible, but it is an
  application rather than a library, not packaged for this use, and pulls in
  a larger surface than needed.
- **Port beat-link/crate-digger code:** not allowed (EPL-2.0 is incompatible
  with GPL-3.0 unless GPL is designated as a secondary license).
