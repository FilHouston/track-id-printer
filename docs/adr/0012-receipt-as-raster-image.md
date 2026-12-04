# 0012: Render the receipt as a raster image

- Status: accepted
- Date: 2026-12-04

## Context

Cheap ESC/POS printers support a few 8-bit code pages and built-in fonts.
Track titles and artist names contain arbitrary Unicode (accents, Cyrillic,
Japanese, symbols). Logo and QR code are images anyway.

## Decision

The whole receipt is rendered on the device as a 1-bit image of the printer's
width (384 dots for 58 mm paper) using a bundled font, and sent with the ESC/POS
raster image command in horizontal bands. The printer only needs to support
initialisation, raster images, paper feed and (optionally) cut.

The same renderer writes PNG files in simulation mode, so the simulation
output is pixel-identical to the printed receipt.

## Consequences

- Unicode works independently of the printer's code pages, limited only by
  the font's glyph coverage (a fallback glyph is printed for missing
  characters).
- Printing is slower than text mode and sends more data over the UART; at
  typical receipt lengths this is acceptable but has to be measured in M2.
- A font file must be bundled; its license must be compatible (see
  [docs/licenses.md](../licenses.md)).

## Alternatives considered

- **Text mode with code pages:** fast but breaks on non-Latin titles and
  depends on each printer's code page table.
- **Printer-side QR code command:** not supported by all cheap printers; a
  rendered QR code works everywhere.
