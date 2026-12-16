# 0014: Wi-Fi client and time-limited access point for configuration

- Status: accepted
- Date: 2026-12-04
- Supersedes: [0009](0009-setup-via-temporary-access-point.md)

## Context

ADR 0009 kept Wi-Fi off in normal operation and opened an access point only
when the button was held during power-up. Users want to configure the device
comfortably through a web interface: at home on their own Wi-Fi, and on site
without any infrastructure.

Constraints:

- On site there is usually no Wi-Fi the device knows. An access point that is
  open whenever no Wi-Fi is connected would be available to every guest for
  the whole night.
- The Raspberry Pi Zero 2 W has a single radio. Running an access point and
  scanning for client networks at the same time is unreliable.
- The DJ network (Ethernet) must never carry configuration traffic, and the
  device must never connect it to anything else (invariant 6).

## Decision

**Wi-Fi client.** The device can store several known Wi-Fi networks. At
power-up it scans for them; if one is found, it connects as a client and
serves the web interface on that network. If the client connection drops
later, the device retries in the background and does **not** open an access
point by itself.

**Time-limited access point.** If no known network is found at power-up, the
device opens its own access point for a limited window (default 15 minutes,
configurable). The window is extended while someone is using the web
interface. When the window ends, Wi-Fi is switched off until the next
power-up.

**On demand.** A long press of the button (5 seconds) opens the access point
at any time for the same window and prints a receipt with network name,
password and address. The receipt is printed once the access point is up and
shows the name and password it is running with, which are the ones it was
opened with: a change in the settings applies the next time the access point
opens, and an open access point is not restarted by a long press. If the
access point does not start, nothing is printed.

**Security.**

- The access point always uses WPA2 with a per-device password, generated at
  first start and changeable in the web interface. It is printed only when the
  access point is opened on demand, never automatically.
- The web interface requires an admin password, which must be set on first
  use.
- The web interface listens only on the Wi-Fi interface, never on Ethernet. A
  firewall on Ethernet admits only the traffic the data path needs.
- Nothing is routed or bridged between Wi-Fi and Ethernet.

**Indication.** While the access point is open, the LED ring shows a distinct
short blink, separate from the breathing that means "a press will print".

**Time.** If the client network provides internet access, the clock is
synchronised via NTP and written to the RTC.

The settings that the web interface offers are listed in
[docs/settings.md](../settings.md).

## Consequences

- Configuration at home works without touching the device.
- On site, the access point is only open shortly after power-up (normally
  before guests arrive) or after a deliberate long press.
- A long press is reserved for the access point; other functions need other
  gestures.
- The image (M5) needs a network manager that supports client and access point
  profiles, plus firewall rules for Ethernet.
- Wi-Fi is no longer always off in operation, so the setup interface and its
  authentication are security-relevant (see SECURITY.md).

## Alternatives considered

- **Access point whenever no Wi-Fi is connected:** open all night at a gig and
  conflicts with scanning on a single radio. Rejected.
- **Button at power-up only (ADR 0009):** safe, but inconvenient and gives no
  way to configure the device at home over the normal network.
- **Configuration over Ethernet:** would put configuration traffic on the DJ
  network. Rejected (invariants 5 and 6).
