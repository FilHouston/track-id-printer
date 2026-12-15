# No-disturbance test protocol

This protocol checks [invariant 1](../architecture.md#invariants): the device
never disturbs a running DJ set. It compares a Pro DJ Link setup without the
device to the same setup with the device, on real players. It is run in
milestone M3 on CDJ-900NXS players and again in M6 on CDJ-2000NXS2 and
CDJ-3000 setups. Everyone who has a Pro DJ Link setup is welcome to run it and
contribute the results.

**Status:** the protocol has not been run on real players yet (see the runs
table in [README.md](README.md)). Until it has, "does not disturb a set" is a
design goal, not a measured result. Do not use the device in a live
performance before you have run it on your own setup.

The protocol has two parts:

1. **Checks without players:** a packet capture of the device's own traffic.
   It is cheap, so it is done first and after every change to the network code.
2. **Checks on real players:** measurements with and without the device.

Do not connect the device to a network that carries a real performance until
both parts have passed for the player generation in use.

## Rules for every run

- **Test setup only.** Run this on a test setup, never during a gig. A failure
  must not cost anyone a performance.
- **Same setup for every condition.** Same players, firmware, mixer, switch,
  cables, media and tracks. Change only whether the device is connected.
- **Fixed criteria.** The pass/fail criteria below are read before the first
  measurement and not adjusted afterwards to make a result pass.
- **Alternate, do not batch.** Where possible, interleave conditions (see
  [order of measurements](#order-of-measurements)) so that warm-up, heat and
  media wear affect all conditions alike.
- **Keep the raw data.** Keep the notes and videos until the results are
  published; publish only the table.
- **Nothing personal in published results.** No venue names, person names,
  serial numbers, network addresses of your own network or track titles from
  your library. Use track numbers ("track 3") instead. The rules for captures
  in [CONTRIBUTING.md](../../CONTRIBUTING.md#ground-rules) apply.

## Setup description

Copy this template into the results and fill in every line. A result without a
setup description is not comparable.

| Item | Value |
| --- | --- |
| Date of the run | |
| Protocol version (commit of this file) | |
| Device software version (commit or release) | |
| Device hardware (Raspberry Pi model, power supply) | |
| Device announces itself on Pro DJ Link (yes/no, device number) | |
| Players (model, firmware version, number of players) | |
| Player numbering (automatic or fixed, per player) | |
| Mixer (model, firmware version, link-capable, connected via Ethernet) | |
| Network switch (model, managed or unmanaged, firmware, spanning tree, EEE or flow control if configurable) | |
| Other devices on the network (laptops, additional switches, Wi-Fi bridges) | |
| Cables (type, approximate length) | |
| Media (type, brand, capacity, file system) | |
| Media content (number of tracks, file formats, total size, size of `export.pdb`) | |
| rekordbox version used for the export | |
| Test tracks (list of 10 or more, by number: format, length, file size) | |
| Large export used for the reading test (number of tracks, size of `export.pdb`) | |
| Measurement method (stopwatch or phone video, frame rate) | |
| People involved (initials only) | |

## Preparation

1. **Media.**
   - Export the test tracks and at least one large library from rekordbox to
     separate media (USB stick or SD card). The large export has at least
     20 000 tracks, so that reading `export.pdb` takes long enough to overlap
     with several track loads.
   - Use the same media for every condition. Do not re-export between
     conditions.
   - For the link-load measurement the test tracks must be on the medium of
     player 1 only.
2. **Test tracks.** Choose at least 10 tracks of different length, format and
   file size. Number them. In every condition they are loaded in the same
   order.
3. **Players.** Connect all players and the mixer to the switch, with the
   firmware versions written down. Do not change player settings between
   conditions. Let everything warm up for 15 minutes.
4. **Measurement.** Prefer a phone filming the player display at 60 frames per
   second or more. A stopwatch is acceptable but adds human reaction time of a
   few tenths of a second, which limits what can be shown (see the criteria).
   Use the same method for all conditions.
5. **Event definition.** Fix these definitions once and use them everywhere.
   - *Start of a load:* the moment the selector is pressed to load the track
     (video: the first frame in which the press is visible, or an audible
     click).
   - *End of a load:* the moment the player is ready to play, meaning the
     track information and the waveform are fully shown (video: the first
     frame in which they are complete). Write down which display element you
     used and keep it.
6. **Device.** Software at the version under test, normal configuration, no
   debugging or logging that the final device would not have. Its status page
   or a developer console may be read, but not changed, during measurements.

## Conditions

| Code | Condition |
| --- | --- |
| A | **Baseline:** device not connected and powered off. |
| B | **Device idle:** device connected and running, at least 10 minutes after power-up, all `export.pdb` data already read. |
| C | **Device reading:** device connected and currently reading the large export from the medium used in the measurements. Read progress must be confirmed (status page, or read requests visible in a capture) for the whole series. If the read finishes before the series does, start it again (power-cycle the device, or use another medium with a large export). |

### Order of measurements

Run the series in this order and record all of them:

1. A (baseline, first time)
2. B
3. C
4. A (baseline, second time)

The two baselines show how much the setup drifts by itself (heat, media). The
difference between them is the *measurement noise* used in the criteria.

## Measurements

Do every measurement under every condition (A, B, C) unless stated otherwise.

### 1. Track load time from local media

A track is loaded on player 1 from the medium in player 1.

1. Load the 10 test tracks one after another, in the order of the list. Let
   the track play for about 10 seconds, then load the next one.
2. Measure start to end as defined above. Repeat the whole list at least
   once more so that every condition has **at least 10 measurements**; 20 are
   better.
3. Record every load that fails, hangs, or needs a second try as a failure,
   not as a long time.

### 2. Track load time with link load

A track is loaded on player 2 from the medium in player 1 (the track list is
the same). Player 1 may be playing another track during this measurement, as it
would in a real set.

Procedure and number of repetitions as for the local load. Under condition C
the device reads the medium that player 2 loads from, which is the worst case
for invariant 5.

### 3. Waveform and preview display

- During each series, watch the time until the waveform overview and the
  detail waveform are complete after a load (part of the load time above).
- Play a track on each player for at least 5 minutes per condition and watch
  for stutter or freezing of the scrolling waveform, jumps of the time display
  and missing or late beat grid. Record "none" or what was seen and when.

### 4. Sync and tempo master handover

Needs at least two players, with a link-capable mixer if available.

1. Start the same BPM range on players 1 and 2 with sync on. Let them play
   for 10 minutes. Record every unexpected change of the tempo master, sync
   loss or jump of the beat grid.
2. Hand over the tempo master between the players at least 10 times, by the
   ways a DJ would use it (master button, master player stops or ejects, sync
   toggled). Record for each handover whether the other player became master
   at once and whether tempo and beat position stayed aligned.
3. Check on every player's link display that the device does not show up as a
   player and that it never holds the master role.

### 5. Player numbering after power cycling

Run this with automatic numbering, and again with fixed numbers if the players
are normally used that way.

1. Power off all players, the mixer and the switch. Power them on in a fixed
   order (for example switch, mixer, player 1, player 2). Record the number
   each player takes.
2. Repeat 10 times, varying the order of power-up (including simultaneous).
   With the device connected (B), also vary when it is powered: before the
   players, after them, at the same time.
3. Record the numbers each time. The same power-up order must give the same
   numbers with and without the device.
4. Record whether a player ever shows a number conflict, a changed number or
   a message about a duplicate device number.

### 6. Large export read (condition C)

- Confirm on the device or in a capture that reads are rate limited and
  serialised (one request at a time).
- Start a track load on a player while a read is in progress (at least 5
  times). The device must pause reading while a player is loading. Record
  whether it did, and the load times (part of the load series under C).
- Record any player behaviour that is not seen under A: slower display,
  stuttering waveform, an error message, a track that fails to load.

### 7. Power-cycling the device during operation

Condition: players playing and loading as in a real set, device connected.

1. Pull the device's power while it is reading the large export. Plug it in
   again and let it boot. Repeat 10 times, at random moments, including during
   boot and during the first read.
2. Unplug and replug its Ethernet cable 10 times, with players loading tracks
   during some of the cycles.
3. During all of this, load a track on each player every few minutes. Record
   audio interruptions, failed loads, changed player numbers, master changes
   and link or display glitches on the players.

The device powering up and down must be invisible to the players.

### 8. Long run (M3 exit)

Once the checks above pass, run a two-hour test set under condition B or C
with the device connected, loading a track on a player about every 5 minutes
and pressing the device's button regularly. Record anything unusual. This is
the exit criterion of milestone M3.

## Checks without players

These checks prove what the device sends and nothing else, with a packet
capture. They need no players and can run on a bench: the device connected to
a computer with an Ethernet cable, or to a switch with a mirror port. They are
also valid on a real network. The capture must be taken **outside** the
device, or in a developer build that records on its own tmpfs, because the
root file system of a normal device is read-only
([ADR 0008](../adr/0008-read-only-root-and-rtc.md)).

### Capture

1. Find the device's Ethernet MAC address (status page or label) and note it
   as `DEVMAC`.
2. Start a capture on the computer's interface, with a capture filter on the
   device's MAC address, before the device is powered up:

   ```sh
   sudo tcpdump -i <interface> -n -s 0 -w device.pcapng 'ether host <DEVMAC>'
   ```

   Wireshark can be used instead, with the same capture filter.
3. Cover the whole life cycle: power-up and DHCP/link-local fallback, at least
   10 minutes idle, a period with players (or replayed or synthetic Pro DJ Link
   packets from the simulation, including a medium appearing and a player
   loading a track), a large read, button presses, and power-off.
4. Run it once with a DHCP server on the network and once without one (so that
   the link-local fallback is exercised).

The capture may contain network addresses and track data from your setup. Do
not publish it; publish only the results of the checks below.

### Checks

Use `tcpdump -r device.pcapng` with the filter shown, or the Wireshark display
filter. Every check has an expected result.

| # | Check | Filter (`tcpdump -r device.pcapng -n '<filter>'`) | Expected |
| --- | --- | --- | --- |
| 1 | Only claim and keep-alive on the Pro DJ Link ports | `ether src <DEVMAC> and udp and portrange 50000-50002` (Wireshark: `eth.src == <DEVMAC> && udp.port in {50000..50002}`) | Only broadcasts to port 50000 ([ADR 0020](../adr/0020-announce-with-a-virtual-device-number.md)): after start or a collision twelve claim packets 300 ms apart, then one keep-alive every 1.5 s, always with a device number from 7 to 15. Nothing on 50001 and 50002. |
| 2 | No DHCP server traffic | `ether src <DEVMAC> and udp src port 67` | No packets (no offers, no acknowledgements). |
| 3 | DHCP client only | `ether src <DEVMAC> and udp src port 68 and dst port 67` | Only discover/request messages, if any. |
| 4 | Link-local fallback only without DHCP | `ether src <DEVMAC> and arp` | Without a DHCP server: probes and announcements for an address in 169.254.0.0/16 only. |
| 5 | NFS only towards players | `ether src <DEVMAC> and udp and not port 68 and not portrange 50000-50002` | Every packet is a portmapper (port 111), mount or NFS request to a player's address, see check 6. |
| 6 | Read-only NFS procedures | Wireshark: Statistics, ONC-RPC Programs, and the list of procedures; or `tshark -r device.pcapng -Y nfs -T fields -e nfs.procedure_v2 \| sort \| uniq -c` | Only `GETATTR`, `LOOKUP` and `READ` for NFS and `MNT`/`UMNT` for the mount protocol, plus portmapper lookups. No `SETATTR`, `WRITE`, `CREATE`, `REMOVE`, `RENAME` or any other procedure. |
| 7 | No TCP towards players | `ether src <DEVMAC> and tcp` | No connection attempts to players (no dbserver, [ADR 0006](../adr/0006-data-path-status-packets-and-export-pdb.md)). |
| 8 | Nothing else | `ether src <DEVMAC> and not arp and not udp` | No packets, or a short explained list. IPv6 neighbour or router messages, mDNS and similar are findings: either they are disabled on the Ethernet side or the result is "fail" until they are. |
| 9 | Read rate and pauses | Wireshark: I/O graph of packets from the device, filter `nfs`, together with the (replayed) loading state | Rate not above the configured limit; no reads while a player is shown as loading. |
| 10 | No configuration on Ethernet | Port scan of the device's Ethernet address from the wired side (TCP and UDP, all ports, for example with `nmap`) | No open port; the web interface is not reachable. Run the scan only against your own device. |
| 11 | No bridging or routing | Capture on the device's Wi-Fi side (or the computer's Wi-Fi interface) while generating traffic on both sides | Traffic from one side never appears on the other. |

Checks 1 to 3 and 7 are the central ones: they show that the device does not
behave like a player or a DHCP server.

### Evidence to record

Per check: pass or fail, the number of packets that matched the filter, and
the length of the capture. Note the software version of the device and the
versions of tcpdump or Wireshark.

These captures are an independent check of the unit tests that list every
packet the sending module can produce
([architecture](../architecture.md#invariants)); they do not replace them.

## What to record

One row per measurement in the raw data; the published results contain the
summary tables below.

### Raw load times

| Condition | Path (local, link) | Run | Track no. | Time (s) | Failed (yes/no) | Remarks |
| --- | --- | --- | --- | --- | --- | --- |
| A | local | 1 | 1 | | | |

### Load time summary

Per condition and path, from the raw data:

| Condition | Path | n | Median (s) | Min (s) | Max (s) | 10th to 90th percentile (s) | Failures |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A (first) | local | | | | | | |
| A (first) | link | | | | | | |
| B | local | | | | | | |
| B | link | | | | | | |
| C | local | | | | | | |
| C | link | | | | | | |
| A (second) | local | | | | | | |
| A (second) | link | | | | | | |

Derived values, per path:

- **Noise** = absolute difference of the medians of A (first) and A (second).
- **Increase B** = median B minus the mean of the two A medians.
- **Increase C** = median C minus the mean of the two A medians.

### Other observations

| Measurement | Condition | Result (pass, fail, remarks) |
| --- | --- | --- |
| Waveform and preview display | A, B, C | |
| Sync, 10-minute run | A, B, C | |
| Tempo-master handover (10 times) | A, B, C | |
| Player numbering (10 power cycles) | A, B | |
| Large export read, pause during loads | C | |
| Device power cycled 10 times | B, C | |
| Ethernet cable pulled 10 times | B, C | |
| Two-hour test set | B or C | |

### Checks without players

| # | Check | Result | Packets matched | Remarks |
| --- | --- | --- | --- | --- |
| 1 | Nothing on UDP 50000 to 50002 | | | |
| 2 | No DHCP server traffic | | | |
| 3 | DHCP client only | | | |
| 4 | Link-local fallback | | | |
| 5 | NFS only towards players | | | |
| 6 | Read-only NFS procedures | | | |
| 7 | No TCP towards players | | | |
| 8 | Nothing else | | | |
| 9 | Read rate and pauses | | | |
| 10 | No configuration on Ethernet | | | |
| 11 | No bridging or routing | | | |

## Pass and fail criteria

A player generation **passes** only if every criterion is met. One failed
criterion fails the whole run.

**Checks without players**

- All checks 1 to 11 pass.

**Checks on players**

- **No failed loads:** zero failed, hanging or repeated loads, local and link,
  in B and C (A is expected to have none as well; if A has failures, the setup
  is not stable enough to test, and the run is repeated after fixing it).
- **Load time:** for both paths, the increase B and the increase C are within
  the measurement noise, that is, not larger than the noise of that path, with
  a floor of 0.2 s for stopwatch measurements and 0.05 s for video at 60 frames
  per second or more. In addition, the slowest load in B and C is not slower
  than the slowest load in both baselines by more than the same amount.
- **Display:** no stutter, freeze or error message on any player that does not
  also occur under A.
- **Sync and master:** no unexpected tempo-master change or sync loss in B and
  C; all handovers complete; the device never appears as a player and never
  holds the master role.
- **Player numbering:** identical numbers for identical power-up orders with
  and without the device, no conflicts.
- **Device power cycles and cable pulls:** no audio interruption, no failed
  load, no changed number, no master change and no visible glitch on any
  player.
- **Reading:** the device paused reading during every observed load.
- **Two-hour set:** no anomaly.

A result that is better than baseline is not a failure; the noise criterion
guards against slowdown only. If the noise itself is larger than 0.5 s, the
setup is too unstable for a meaningful comparison: improve the setup (media,
connections, method) and repeat the baselines.

## If something fails

1. **Stop.** Do not use the device on a real set with that player
   generation. A failure of this protocol is a bug in the project, not a
   tolerable side effect (invariant 1).
2. **Record exactly what happened:** condition, measurement, time, what the
   players showed, and what the device was doing (status page, log). Keep the
   video and the capture.
3. **Narrow it down** by repeating with fewer features of the device active,
   one at a time:
   - connected and silent, with media reading switched off,
   - reading enabled with a lower rate or longer pauses,
   - announcing itself on or off, if the device supports it,
   - Ethernet cable only, without the device powered.
   If the disturbance also occurs without the device powered, the cause is the
   setup, for example the cable or the switch port.
4. **Open an issue** with the setup description, the table rows that failed and
   the narrowing result. Contributions must follow the rules in
   [CONTRIBUTING.md](../../CONTRIBUTING.md).
5. **Fix the cause in the device**, for example slower reads, longer pauses,
   less activity on the network, or dropping the feature. Never change the
   criteria to make a failing result pass.
6. **Repeat** the affected measurement and, because a fix can change the other
   behaviour, the baselines and every measurement under conditions B and C for
   the player generation. Add a synthetic test case for anything that can be
   reproduced without players.
7. If the disturbance cannot be removed for a player generation, say so in the
   README's compatibility table and do not list it as supported.

## Document history

Results of each run are summarised in the pull request or issue that adds
them. [README](README.md) in this directory lists the runs.
