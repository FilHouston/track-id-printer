# 0006: Data path: status packets and export.pdb over NFS

- Status: accepted
- Date: 2026-12-04

## Context

To print a track, the device needs to know which track each player has loaded
and whether it is playing (status packets), and the track's title and artist.
Status packets only contain a rekordbox track ID and where it was loaded from.

Ways to resolve the ID:

1. Query the player's dbserver (TCP). Older players do not answer it, and some
   firmware versions only answer requests from a player number.
2. Read the rekordbox database `export.pdb` from the medium over the NFS
   export that players use for link loads.
3. Use a rekordbox laptop on the network as a source.

## Decision

- Deck state comes from Pro DJ Link status packets.
- Metadata come from `export.pdb`, fetched over NFSv2 with a minimal,
  user-space, read-only client and parsed by the project's own parser.
- Reads are serialised across all players, rate limited, paused while any
  player is loading a track, and recover from stale file handles by
  re-mounting and continuing at the same offset. Every mount is followed by an
  unmount.
- The combination is implemented behind a `TrackSource` interface in
  `sources`, so a second data path can be added later without changing
  selection, layout or printing.

## Consequences

- Works with players that do not answer dbserver queries (tested target:
  CDJ-900NXS) and does not need a player number.
- Tracks played from a laptop (link export), CDs and unanalysed files have no
  `export.pdb` entry and cannot be printed.
- Large exports take time to read under the rate limit. Reading starts as
  soon as a deck loads a track from a medium, not on button press.
  *Note:* an earlier version of this text said "as soon as a medium appears".
  This device learns of a medium through the source player and slot of a
  loaded track, so reading starts then and not when a stick is inserted.
  Interrupted reads
  continue at the byte offset reached, as long as size and modification time
  of the file are unchanged.
- The device is an additional NFS client on the players. This is the most
  likely way to disturb a set and is therefore throttled and covered by
  invariant 5.

## Alternatives considered

- **dbserver first, NFS as fallback:** fewer bytes over the network on newer
  players, but risks invariant 2 on some firmware. May be added later as a
  second `TrackSource` if it can be done from a non-player device number.
- **Kernel NFS mount:** simpler code, but mounts can hang, are harder to
  throttle and make write access possible in principle.
