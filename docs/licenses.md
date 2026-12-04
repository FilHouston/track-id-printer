# Third-party licenses

This project is licensed under GPL-3.0-or-later (software) and CERN-OHL-S-2.0
(hardware). This page lists every third-party component the project uses or
plans to use, its license, and whether it is compatible with
GPL-3.0-or-later. Licenses were checked against the projects' own license
files on 2026-12-04.

**Rule:** a new dependency is only added together with an entry here. Licenses
that are incompatible with GPL-3.0-or-later are not used.

Legend: **Yes** – compatible; **Conditional** – compatible only in the way
described; **No** – not compatible, not used; **Reference** – only read for
facts, nothing copied.

## Runtime dependencies

Pillow, segno and pyserial are used (receipt rendering, PNG output, QR codes,
printer UART), Flask and waitress serve the setup web interface
([ADR 0016](adr/0016-web-interface-stack.md)); all are declared in
`pyproject.toml`. gpiozero and lgpio are used through the optional extra `pi`
(Raspberry Pi only). The components in the planned table are added in the
milestone that needs them.

| Component | Purpose | License (SPDX) | GPL-3.0-or-later | Notes |
| --- | --- | --- | --- | --- |
| [Pillow](https://github.com/python-pillow/Pillow) | Receipt rendering, PNG output, logo processing | MIT-CMU | Yes | Used. Permissive (formerly listed as HPND). |
| [segno](https://github.com/heuer/segno) | QR code generation | BSD-3-Clause | Yes | Used. Preferred over `qrcode`: no dependencies, clean metadata. |
| [pyserial](https://github.com/pyserial/pyserial) | UART to the printer | BSD-3-Clause | Yes | Used. |
| [gpiozero](https://github.com/gpiozero/gpiozero) | Button input, PWM for the LED ring | BSD-3-Clause | Yes | Used (optional extra `pi`), imported lazily in `hardware/gpio.py`. |
| [lgpio](https://github.com/joan2937/lg) | GPIO back end for gpiozero | Unlicense | Yes | Used (optional extra `pi`). Public-domain dedication. |
| [Flask](https://github.com/pallets/flask) | Setup web interface (routing, sessions, templates) | BSD-3-Clause | Yes | Used (ADR 0016). Dependencies below. |
| [Werkzeug](https://github.com/pallets/werkzeug) | WSGI toolkit under Flask | BSD-3-Clause | Yes | Used (via Flask). |
| [Jinja2](https://github.com/pallets/jinja) | Server-rendered templates | BSD-3-Clause | Yes | Used (via Flask). |
| [MarkupSafe](https://github.com/pallets/markupsafe) | Escaping for Jinja2 | BSD-3-Clause | Yes | Used (via Flask). |
| [itsdangerous](https://github.com/pallets/itsdangerous) | Signed session cookies | BSD-3-Clause | Yes | Used (via Flask). |
| [click](https://github.com/pallets/click) | Command line support of Flask | BSD-3-Clause | Yes | Used (via Flask). |
| [blinker](https://github.com/pallets-eco/blinker) | Signals of Flask | MIT | Yes | Used (via Flask). |
| [waitress](https://github.com/Pylons/waitress) | WSGI server for the setup web interface | ZPL-2.1 | Yes | Used (ADR 0016). The FSF lists the Zope Public License 2.0 and 2.1 as a permissive free software license compatible with the GPL ([license list](https://www.gnu.org/licenses/license-list.html#Zope2.0), checked 2026-12-04). No dependencies. |

### Runtime dependencies (planned)

| Component | Purpose | License (SPDX) | GPL-3.0-or-later | Notes |
| --- | --- | --- | --- | --- |
| [qrcode](https://github.com/lincolnloop/python-qrcode) | Alternative QR code generator | BSD-3-Clause | Yes | Pulled in indirectly by python-escpos; PyPI metadata contains a stray "Proprietary" classifier, the license file is BSD-3-Clause. |
| [python-escpos](https://github.com/python-escpos/python-escpos) | ESC/POS printer commands (optional) | MIT | Yes | Optional; the few commands needed (ADR 0012) may be implemented directly. Its own dependencies are listed below. |
| [rpi-lgpio](https://github.com/waveform80/rpi-lgpio) | GPIO compatibility shim (if needed) | MIT | Yes | License file says MIT, PyPI says BSD-3-Clause; compatible either way. |
| [smbus2](https://github.com/kplindegaard/smbus2) | I2C access to the DS3231 (if not done by the kernel driver) | MIT | Yes | The kernel `rtc-ds3231` driver is preferred. |
| [construct](https://github.com/construct/construct) | Declarative binary parsing (optional) | MIT | Yes | Only if it simplifies the PDB parser. |
| Python standard library (`asyncio`, `socket`, …) | Networking, NFS client | PSF-2.0 | Yes | |
| [Bottle](https://github.com/bottlepy/bottle) | Setup web interface (alternative) | MIT | Yes | Not used; Flask was chosen (ADR 0016). |

### Dependencies of python-escpos (if used)

| Component | License (SPDX) | GPL-3.0-or-later |
| --- | --- | --- |
| argcomplete | Apache-2.0 | Yes |
| importlib_resources | Apache-2.0 | Yes |
| platformdirs | MIT | Yes |
| python-barcode | MIT | Yes |
| PyYAML | MIT | Yes |
| qrcode | BSD-3-Clause | Yes |
| Pillow | MIT-CMU | Yes |
| setuptools | MIT | Yes |
| pyusb (optional) | BSD-3-Clause | Yes |

## Fonts (bundled as data files)

The receipt is rendered with a bundled font (ADR 0012). Fonts are shipped as
separate files next to the program and are not compiled into it; this is
aggregation, not a combined work. Each font keeps its own license file in
`LICENSES/` and is annotated in `REUSE.toml`.

| Font | License | GPL-3.0-or-later | Notes |
| --- | --- | --- | --- |
| [DejaVu Sans](https://github.com/dejavu-fonts/dejavu-fonts) | Bitstream Vera license and Arev license (DejaVu changes are public domain) | Conditional | Free license; ship license text; modified versions must be renamed. Good Latin, Greek and Cyrillic coverage. |
| [Inter](https://github.com/rsms/inter) / [IBM Plex](https://github.com/IBM/plex) / Noto Sans | OFL-1.1 | Conditional | The FSF lists OFL-1.1 as a free license, not as GPL-compatible; fine as a separate data file. Ship license text, do not sell the font alone, respect reserved font names. |

Chosen: **IBM Plex Sans** 3.006 (Regular and Bold, static TTF, 208 KB and
207 KB; npm package `@ibm/plex-sans` 1.3.6), taken unmodified from
<https://github.com/IBM/plex> (`packages/plex-sans/fonts/complete/ttf/`).
Copyright 2017 IBM Corp. with Reserved Font Name "Plex", OFL-1.1. The files
are not modified or renamed, which respects the Reserved Font Name. They live
in `src/track_id_printer/ticket/fonts/` together with the upstream license
file and are annotated in `REUSE.toml`. Latin, Greek and Cyrillic are
covered; CJK is not, so such characters print as the font's fallback glyph.

## System components (separate programs)

These run as separate programs on Raspberry Pi OS and are not linked with the
project's code.

| Component | Purpose | License | Notes |
| --- | --- | --- | --- |
| Raspberry Pi OS Lite | Operating system | Various free licenses (Debian) | Distributed as part of the image (M5) with its own source offer. |
| NetworkManager or dhcpcd | DHCP client with link-local fallback, setup access point | GPL-2.0-or-later / BSD-2-Clause | |
| hostapd | Setup access point (if not via NetworkManager) | BSD-3-Clause | |
| dnsmasq | DHCP/DNS on the setup Wi-Fi only (never on Ethernet) | GPL-2.0-only OR GPL-3.0-only | Separate program. |
| OpenSSL (command line) | Verify Ed25519 signatures of update bundles (ADR 0015) | Apache-2.0 (OpenSSL 3.0 and newer) | Separate program, not linked; Apache-2.0 is compatible with GPL-3.0-or-later. |
| pip, venv (Python) | Install the wheels of an update into a new virtual environment (ADR 0015) | MIT (pip), PSF-2.0 (venv) | Separate programs. |
| rtc-ds3231 kernel driver, overlayfs | RTC, read-only root | GPL-2.0-only | Part of the Linux kernel. |

## Development and CI tools (not distributed)

| Component | License (SPDX) | GPL-3.0-or-later |
| --- | --- | --- |
| pytest | MIT | Yes |
| mypy | MIT | Yes |
| ruff | MIT | Yes |
| pre-commit, pre-commit-hooks | MIT | Yes |
| reuse | Apache-2.0 AND CC0-1.0 AND CC-BY-SA-4.0 AND GPL-3.0-or-later | Yes |
| hatchling | MIT | Yes |
| Kaitai Struct compiler (not planned) | GPL-3.0-or-later | Yes |

## Protocol and format references

Protocol facts (ports, offsets, field meanings) are not copyrightable; code,
prose, tables and diagrams are. See
[ADR 0011](adr/0011-own-protocol-and-database-parsers.md).

| Project | Content | License (SPDX) | GPL-3.0-or-later | How it is used |
| --- | --- | --- | --- | --- |
| [DJ Link Ecosystem Analysis](https://djl-analysis.deepsymmetry.org/) (Deep Symmetry) | Protocol and export format documentation | No explicit license for the prose (copyright Deep Symmetry); sources in the dysentery repository (EPL-1.0) | Reference | Read for facts only. No text, tables or diagrams copied. Credited. |
| [dysentery](https://github.com/Deep-Symmetry/dysentery) | Protocol analysis tool | EPL-1.0 | No | Not used. |
| [beat-link](https://github.com/Deep-Symmetry/beat-link) | Java Pro DJ Link library | EPL-2.0 (no secondary license) | No | Not used; no code ported. |
| [crate-digger](https://github.com/Deep-Symmetry/crate-digger) incl. `rekordbox_pdb.ksy`, `rekordbox_anlz.ksy` | Java export parser, Kaitai Struct format descriptions | EPL-2.0 with secondary licenses; `.ksy` files: EPL-2.0 OR MPL-2.0 OR LGPL-3.0-only | Conditional | Not used for now. If ever needed: only under the LGPL-3.0-only option, unmodified, with original notices (ADR 0011). |
| [python-prodj-link](https://github.com/flesniak/python-prodj-link) | Python Pro DJ Link client, NFSv2 client, PDB parser | Apache-2.0 | Yes | Reference; code may be adapted with attribution. |
| [rekordcrate](https://github.com/Holzhaus/rekordcrate) | Rust export parser | MPL-2.0 | Conditional | Reference only (different language). |
| [prolink-connect](https://github.com/EvanPurkhiser/prolink-connect) | TypeScript Pro DJ Link library | MIT | Yes | Reference only (different language). |
| [pyrekordbox](https://github.com/dylanljones/pyrekordbox) | rekordbox desktop database, ANLZ and XML | MIT | Yes | Not used: it does not parse `export.pdb`. |
| [libnfs-python](https://github.com/sahlberg/libnfs-python) | NFS client bindings | LGPL-2.1 | Conditional | Not used: needs a native library and is unmaintained; the project's own read-only NFSv2 client is smaller. |

## Result

No core building block is available only under an incompatible license. The
project implements its own packet parser, NFSv2 client and PDB parser (ADR
0011); all planned runtime dependencies are permissively licensed and
compatible with GPL-3.0-or-later.
