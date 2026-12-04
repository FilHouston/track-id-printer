# 0009: Setup via a temporary Wi-Fi access point

- Status: superseded by [0014](0014-wifi-client-and-timed-access-point.md)
- Date: 2026-12-04

## Context

Users want to change the logo, texts and QR target, set the clock and update
the software. The device has no display, and the DJ network must not be used
for configuration (it is not ours, and it may have no other clients).

## Decision

- Holding the button during power-up enters setup mode: the device starts a
  Wi-Fi access point with a random password and prints network name, password
  and setup address on a receipt.
- A small web interface offers: logo upload, header and footer text, QR
  target, clock, test print, software update.
- Setup mode ends after saving, on a button press or after an inactivity
  timeout. In normal operation Wi-Fi is off.
- The access point never routes or bridges to the Ethernet side.

## Consequences

- No app needed; any phone works.
- The printed password means physical access is required to configure the
  device, which is the intended trust model.
- The web interface must be small, dependency-light and robust against
  malformed uploads.

## Alternatives considered

- **Configuration on the DJ network:** visible to everyone on the network and
  violates the "quiet client" idea.
- **Config file on a USB stick:** works without Wi-Fi, but needs a computer and
  gives no preview or test print. May be added as a secondary path.
- **Bluetooth:** needs an app or browser support that is not universal.
