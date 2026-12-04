# 0008: Read-only root file system and real-time clock

- Status: accepted
- Date: 2026-12-04

## Context

The device is switched off by pulling the power, often in the middle of the
night. SD cards with a writable root file system get corrupted this way. DJ
networks usually have no internet access, so NTP is not available, but the
receipt prints the time.

## Decision

- The root file system runs read-only with an overlay (writes go to RAM and
  are discarded at shutdown).
- Settings (logo, texts, QR target) live on a small separate partition. It is
  mounted read-only in normal operation and only written in setup mode, using
  write-to-temporary-file, `fsync`, atomic rename.
- `export.pdb` data are cached in RAM only.
- A DS3231 real-time clock provides the time at boot. The setup interface can
  set the clock from the connected phone or laptop.
- Updates are applied as a whole bundle from a USB stick or by upload in setup
  mode; the bundle format is defined in milestone M5.

## Consequences

- Power loss is harmless in normal operation.
- Logs do not survive a reboot unless a log partition is added later.
- The image build (M5) must configure the overlay, the RTC overlay and the
  settings partition.

## Alternatives considered

- **Writable root with journaling:** still vulnerable to SD card wear and
  corruption on power loss.
- **NTP or GPS time:** no internet on most DJ networks; GPS needs sky view.
