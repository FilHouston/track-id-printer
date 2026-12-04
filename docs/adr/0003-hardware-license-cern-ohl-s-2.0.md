# 0003: Hardware license CERN-OHL-S-2.0

- Status: accepted
- Date: 2026-12-04

## Context

The repository also contains hardware design files: wiring, schematics,
enclosure CAD and the bill of materials. Software licenses do not fit hardware
well (terms such as "object code" or "installation" are unclear for physical
products).

## Decision

Everything under `hardware/` is licensed under the **CERN Open Hardware
Licence Version 2 – Strongly Reciprocal (CERN-OHL-S-2.0)**. The full text is in
`hardware/LICENSE` and `LICENSES/CERN-OHL-S-2.0.txt`; `REUSE.toml` assigns it
to `hardware/**`.

## Consequences

- People who make and distribute modified hardware must publish their
  modified design sources, mirroring the reciprocity of the GPL on the
  software side.
- Off-the-shelf modules (Raspberry Pi, printer, HAT) are "available
  components" in the sense of the licence and are not affected.
- Documentation inside `hardware/` follows the hardware licence;
  documentation elsewhere follows the software licence (see README).

## Alternatives considered

- **CERN-OHL-W-2.0 / CERN-OHL-P-2.0:** weaker or no reciprocity; inconsistent
  with the software choice.
- **CC-BY-SA-4.0:** widely used for designs, but not written for hardware and
  unclear about design sources.
- **GPL-3.0 for hardware too:** legally possible but awkward for physical
  products.
