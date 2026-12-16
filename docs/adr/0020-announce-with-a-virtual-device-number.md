# 0020: Announce on Pro DJ Link with a virtual device number

- Status: accepted
- Date: 2026-12-06
- Supersedes: [0005](0005-passive-network-participation.md)

## Context

[ADR 0005](0005-passive-network-participation.md) made the device a pure
listener and left open whether players send status packets to a device that
never announces itself. That question could only be answered by measurement,
and a design that might receive nothing is a poor base for a device others
are meant to rebuild.

Announcing as a non-player device is a known behaviour: an earlier,
separate setup on a Raspberry Pi 4 announced itself with a virtual device
number in the range 7–15 on CDJ-900NXS players while reading `export.pdb`
over NFS, with no disturbance reported. This project has not measured that
yet (see the [no-disturbance protocol](../testing/no-disturbance-protocol.md)).
Measured over 120 seconds there: twelve claim packets after five seconds of observation, then exactly
one keep-alive packet every 1.5 seconds, and nothing on the beat and status
ports. Two details turned out to matter:

- The broadcast must leave through the Ethernet interface. An unbound socket
  follows the default route (for example Wi-Fi), the players never see the
  device and send no status packets.
- The IP address in the keep-alive packet must be in the players' network,
  because players send status packets to it by unicast.

## Decision

- The device announces itself on UDP port 50000 with the device name
  "TrackID Printer" and a virtual device number from 7 to 15 (7 if free).
  Player numbers 1–6 and the mixer number 33 are never used.
- Sequence: wait until Ethernet has an address in the network of a device
  heard in the last 10 seconds, observe for 5 seconds, claim a free number
  with 12 claim packets 300 ms apart, then send one keep-alive every 1.5
  seconds, all as broadcast through the Ethernet interface only.
- If another device uses the same number, the device goes silent at once,
  observes again and picks another free number at random. If all numbers are
  taken, it stays silent. Even under permanent collision it never sends more
  than 12 packets in a row followed by a pause of at least 5 seconds.
- Still never sent: anything on the beat port 50001 or the status port 50002,
  tempo-master requests or responses, sync or fader-start commands, dbserver
  queries. Metadata still come from `export.pdb` over NFS
  ([ADR 0006](0006-data-path-status-packets-and-export-pdb.md)).
- The device number is not a setting; the automatic choice also separates two
  devices that start at the same time.
- The Ethernet firewall lets exactly these broadcasts out (UDP 50000 to
  255.255.255.255 with the packet lengths of claim and keep-alive packets).

This supersedes ADR 0005. Its other rules (no beats, no tempo master, no sync,
read-only and rate-limited media access, no DHCP server) stay.

## Consequences

- Players send status packets to the device as they do to any announced
  device; the open question of ADR 0005 no longer applies.
- The device appears in the players' device list as an additional device. It
  does not occupy a player slot, so link loads and player numbering are
  unaffected.
- Invariant 2 changes from "no player number" to "no player slot": the device
  holds a number outside the player range and gives it up immediately on
  collision.
- If the device gets an address by DHCP while the players stay on link-local
  addresses (or the other way round), it does not announce itself; the status
  page shows that it is waiting.
- Whether CDJ-2000NXS2 and CDJ-3000 behave like the CDJ-900NXS remains part
  of the compatibility test (M6).

## Alternatives considered

- **Stay purely passive (ADR 0005):** sends nothing at all, but may receive no
  status packets.
- **Claim a player number like a virtual CDJ:** enables dbserver queries, but
  takes a slot a real player might need and can change link behaviour.
- **A fixed number above the player range without the claim procedure
  (the fallback in ADR 0005):** simpler, but not the behaviour that has been
  proven on real players, and it cannot resolve a collision with a second
  device.

## Amendment (2026-12-15): fixed link-local address

The "DHCP client with link-local fallback" of ADR 0005 and invariant 6 is
implemented as two NetworkManager profiles: DHCP is tried first for 15
seconds, and when it fails NetworkManager falls back to a profile with a fixed
link-local address (169.254.x.y/16, derived from the board's serial number).
With one DHCP profile, NetworkManager 1.42 tore the connection down every 45
seconds on a network without a DHCP server, and it applies a static address
next to DHCP only after DHCP succeeded. The device is still never a DHCP server and sends no more than before;
see `image/README.md`, "Ethernet and link-local". This does not change a decision
of this ADR.
