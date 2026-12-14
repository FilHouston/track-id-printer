# Enclosure

3D-printable enclosure for the Track ID Printer, design 1. It holds the parts
of [ADR 0017](../../docs/adr/0017-battery-powered-usb-receipt-printer.md):
a battery-powered 58 mm receipt printer (reference model Netum NT-1809DD), a
Raspberry Pi 4 Model B ([ADR 0018](../../docs/adr/0018-platform-raspberry-pi-4.md)),
the DS3231 RTC module, the MOSFET breakout, a 19 mm illuminated button, a USB-C panel socket
and an RJ45 panel feed-through.

**Status: not verified on a reference build.** The design is complete, but
this form of the enclosure has not been printed or built. The printer compartment, the receipt
slot, the button hole, the USB-C cut-out and the lid fit were printed and
checked on an earlier prototype; the electronics compartment for the Pi 4 is
new. Several
part dimensions are estimates (see [assumptions](#assumptions-and-unverified-dimensions)).
Check them against your parts before printing.

![Enclosure with lid and mounting bracket](images/enclosure-assembly.png)

![Enclosure without lid](images/enclosure-assembly-open.png)

## Files

| File | Content |
| --- | --- |
| [stl/enclosure-base.stl](stl/enclosure-base.stl) | Base, in print orientation |
| [stl/enclosure-lid.stl](stl/enclosure-lid.stl) | Lid, in print orientation |
| [stl/mounting-bracket.stl](stl/mounting-bracket.stl) | Optional clamp bracket, in print orientation |
| [step/enclosure-base.step](step/enclosure-base.step) | Base, in assembly position (editable source) |
| [step/enclosure-lid.step](step/enclosure-lid.step) | Lid, in assembly position (editable source) |
| [step/mounting-bracket.step](step/mounting-bracket.step) | Bracket, in assembly position (editable source) |
| [step/enclosure-assembly.step](step/enclosure-assembly.step) | Complete assembly with simplified models of all purchased parts (Pi 4 modelled after the official drawing) and a 13 mm example wall |

The STEP files are the editable design source; any CAD program that imports
STEP (FreeCAD, Fusion, Onshape, build123d, …) can modify them. Coordinates:
X = width, Y = depth (0 = front with the button), Z = height.

## Layout

- Outside 150.7 × 197.5 × 58.5 mm (base 56.1 mm + lid 2.4 mm); with the
  bracket it reaches 40 mm below the base. Walls and floor 2.4 mm.
- **Front part:** the printer lies loose in a compartment with stop ribs.
  The receipt leaves through a 68 × 30 mm slot in the lid with a 45° chamfer
  on one lower edge. In front of the printer there are 20 mm for its USB plug.
  The 19 mm button sits in the front wall (hole Ø 19.5 mm with a small teardrop
  tip so it prints without supports).
- **Rear part (electronics):** the Pi 4 lies flat behind the printer on four
  printed columns with M2.5 heat-set inserts, 5 mm above the floor (about
  3 mm clearance under the solder joints). Its USB and Ethernet ports point to
  the right, the GPIO header to the back. The Pi's USB-C, micro-HDMI and audio
  sockets face the printer and are not used.
- **Connector zone on the right:** the channel to the right of the printer
  was designed for a printer cable plugged into the Pi's front USB socket. The
  printer is now charged directly from the USB-C panel socket
  ([ADR 0021](../../docs/adr/0021-charge-the-printer-from-the-power-socket.md));
  its cable (USB-A plug cut off) runs from the socket through this channel
  and in front of the printer to its USB socket. The Pi's USB ports stay free.
  Behind it, the RJ45 panel cable is plugged into the Pi's Ethernet port; its
  spare length is tied to a loop between the plugs.
- **microSD card:** on the left of the Pi, with 11 mm free to the wall; it is
  pulled out upwards with the lid removed.
- **Back wall:** USB-C panel socket on the left (wall thinned to 1.6 mm so its
  snap latches hold), close to the header pins it feeds; RJ45 panel
  feed-through on the right (two 4-40 screws, 25 mm apart); twelve vents
  2.5 × 20 mm behind the Pi as air inlet.
- **Channel left of the printer:** low frames for the DS3231 module and the
  MOSFET breakout (15 × 10 mm, double-sided tape). Five cable-tie loops in
  total: two on the left, two in the right channel, one between the plugs.
- **Lid:** held by six pairs of 6 × 3 mm magnets (corners and the middle of the
  side walls), with a centring rim and finger recesses on both sides. Seven
  vents 2.5 × 30 mm above the Pi's processor serve as air outlet, well behind
  the receipt slot. There is room for a 14 × 14 × 6 mm heat sink on the
  processor. Without tools you reach the printer's power switch, the paper
  roll, the Pi and the microSD card. The printer can be lifted out.
- **Mounting:** the optional bracket clamps onto a wall or board of about
  9–15.8 mm with two M3 clamping screws, without drilling. It is screwed to
  four M3 heat-set inserts in the floor. Without the bracket, these inserts
  serve as screw points (corners, 6.65 mm from the outer edges, pattern
  137.4 × 184.2 mm).

The Pi is powered through the GPIO header (5 V on pins 2/4, GND on pin 6)
from the USB-C panel socket, as described in the
[wiring plan](../wiring.md).

## Printing

PETG (240 °C nozzle, 80 °C bed), 0.4 mm nozzle. Every part prints without
supports and without brim and fits a 220 × 220 mm bed.

| Part | Orientation | Layer | Walls | Infill | Time | Filament |
| --- | --- | --- | ---: | ---: | --- | ---: |
| enclosure-base | Upright, floor on the bed | 0.2 mm | 3 | 15 % | about 7.8 h | 167 g |
| enclosure-lid | Upside down, top face on the bed | 0.2 mm | 2 | 15 % | about 2.8 h | 60 g |
| mounting-bracket | Upside down, contact face on the bed, jaws up | 0.3 mm, 0.2 mm from 18 to 27 mm height (nut pockets) | 4 | 30 % | about 5 h | 108 g |

The bracket carries the enclosure, hence more walls and infill. Times are
slicer estimates for an Ender-3-class printer.

The RJ45 window has a 15.5 mm bridge at its top edge and the latch notches of
the USB-C window an 11.5 mm bridge; PETG normally bridges both without
supports.

## Hardware

| Qty | Part | Where |
| ---: | --- | --- |
| 4 | Heat-set insert M3, 6 mm long, 5 mm outer diameter | Floor (bracket or screw points) |
| 4 | Heat-set insert M2.5, 5 mm long, 3.5 mm outer diameter | Columns for the Pi |
| 4 | Socket head screw M2.5 × 6 | Pi onto the columns |
| 1 | Passive heat sink, about 14 × 14 × 6 mm, self-adhesive | Pi's processor |
| 12 | Neodymium disc magnet 6 × 3 mm | Lid (6 pairs; mark the polarity pairwise) |
| 2 | Screw 4-40 (supplied with the RJ45 feed-through) | RJ45 feed-through |
| 4 | Countersunk screw M3 × 8 | Bracket to the base (only with bracket) |
| 2 | Countersunk screw M3 × 14 + 2 nuts M3 | Bracket clamping (only with bracket) |
| – | Cable ties 3.6 mm, double-sided foam tape | Cables, RTC, MOSFET breakout |

## Fits

The holes and gaps were checked on an Ender 3 Pro with PETG. On other printers
they may need adjustment in the STEP files.

| Feature | Value |
| --- | --- |
| Hole for M3 heat-set insert | Ø 4.2 mm |
| Hole for M2.5 heat-set insert | Ø 3.6 mm |
| Magnet pocket for 6 × 3 mm | Ø 6.3 mm, 3.2 mm deep |
| Lid rim clearance | 0.6 mm |
| USB-C socket window | 12.3 × 5.6 mm with latch notches, wall 1.6 mm |
| Button hole | Ø 19.5 mm |
| Hole for 4-40 screw | Ø 3.6 mm (derived, not checked) |

## Assumptions and unverified dimensions

- **Raspberry Pi 4 Model B:** hole pattern and board outline from the
  official drawing; connector heights and overhangs measured on a third-party
  CAD model, the micro-HDMI sockets estimated. Check the socket positions of
  your Pi against the STEP model before printing.
- **Printer cable:** a cable of about 30 cm from the USB-C socket around the
  printer is assumed; the route is not yet adapted to the new start point at
  the socket.
- **Heat sink:** at most 14 × 14 × 6 mm assumed.
- **RJ45 panel feed-through (Adafruit 909 type):** screw spacing 25 mm
  according to the manufacturer (retailers also state 24 or 28.5 mm). Wall
  window 17.5 × 15 mm with 1 mm corner radius (estimated front 16.5 × 14 mm
  plus 1 mm clearance), flange about 34 × 20 mm estimated. Its 30 cm cable has
  to be coiled inside the enclosure.
- **DS3231 module (ZS-042 type):** 38 × 22 mm, battery holder on the underside,
  estimated.
- **Printer:** 78 × 103.5 × 45.5 mm from the manufacturer's product images;
  button and USB positions estimated from photos.
- **Button:** typical 19 mm metal button; the hole size was checked on the
  earlier prototype.
