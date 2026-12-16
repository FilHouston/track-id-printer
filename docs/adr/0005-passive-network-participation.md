# 0005: Passive network participation

- Status: superseded by [0020](0020-announce-with-a-virtual-device-number.md)
- Date: 2026-12-04

## Context

The device joins a network on which a live DJ set is running. Pro DJ Link
devices negotiate device numbers, exchange beat and status packets, elect a
tempo master and share media over NFS. A device that behaves like a player can
take a player number, change sync behaviour or slow down a player. Any of
these would be unacceptable during a performance.

## Decision

The device participates as passively as the protocol allows:

1. It listens on UDP ports 50000 (keep-alive), 50001 (beat) and 50002
   (status).
2. By default it sends nothing on these ports. If measurements in M3/M6 show
   that a player generation only sends status packets to devices that have
   announced themselves, the device sends keep-alive packets with a **fixed
   device number above every possible player number** and outside the mixer
   range, and with a neutral device name. It never runs the number-claim
   procedure for player slots and immediately goes silent if another device
   uses the same number.
3. It never sends beat packets, player or mixer status packets, tempo-master
   requests or responses, sync or fader-start commands.
4. Media access is read-only, rate limited and paused during track loading
   (see ADR 0006).
5. Networking: DHCP client with link-local fallback (169.254.0.0/16); no DHCP
   server, no routing, no bridging.

All sending code lives in one module with tests that enumerate the complete
set of packets it can produce.

## Consequences

- Features that need a player number (for example querying the dbserver on
  older firmware) are out of scope.
- If a future player generation requires active participation for status
  updates, the keep-alive mechanism above is the only permitted escalation.

## Alternatives considered

- **Act as a virtual player (number 1–4/1–6), as some libraries do:** gives
  access to more metadata, but takes a slot a real player may need and can
  confuse number assignment. Rejected.
- **Port mirroring on a managed switch:** fully passive, but requires special
  switches and configuration that typical DJ setups do not have.
