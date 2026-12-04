# 0001: Record architecture decisions

- Status: accepted
- Date: 2026-12-04

## Context

The project is meant to be rebuilt and extended by others. Decisions such as
"why not use the dbserver protocol" or "why not announce as a player" are easy
to undo by accident if the reasoning is not written down.

## Decision

Every fundamental decision is recorded as a short architecture decision record
(ADR) in `docs/adr/`, numbered sequentially, using
[0000-template.md](0000-template.md). ADRs are not edited after acceptance
except for their status; a changed decision gets a new ADR that supersedes the
old one.

## Consequences

- Contributors can find the reasoning behind constraints.
- Pull requests that change a recorded decision must add a superseding ADR.

## Alternatives considered

- Decisions only in issues or pull requests: hard to find later.
- A single design document: loses the history of why something changed.
