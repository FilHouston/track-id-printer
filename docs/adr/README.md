# Architecture decision records

| No. | Decision | Status |
| --- | --- | --- |
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | accepted |
| [0002](0002-software-license-gpl-3.0-or-later.md) | Software license GPL-3.0-or-later | accepted |
| [0003](0003-hardware-license-cern-ohl-s-2.0.md) | Hardware license CERN-OHL-S-2.0 | accepted |
| [0004](0004-platform-raspberry-pi-zero-2-w.md) | Platform Raspberry Pi Zero 2 W, Raspberry Pi OS Lite, Python | superseded by [0018](0018-platform-raspberry-pi-4.md) |
| [0005](0005-passive-network-participation.md) | Passive network participation | superseded by [0020](0020-announce-with-a-virtual-device-number.md) |
| [0006](0006-data-path-status-packets-and-export-pdb.md) | Data path: status packets and export.pdb over NFS | accepted |
| [0007](0007-track-selection-rule.md) | Track selection rule | superseded by [0013](0013-track-selection-audible-and-mid-track.md) |
| [0008](0008-read-only-root-and-rtc.md) | Read-only root file system and real-time clock | accepted |
| [0009](0009-setup-via-temporary-access-point.md) | Setup via a temporary Wi-Fi access point | superseded by [0014](0014-wifi-client-and-timed-access-point.md) |
| [0010](0010-hardware-free-testability.md) | Hardware-free testability and simulation | accepted |
| [0011](0011-own-protocol-and-database-parsers.md) | Own protocol, NFS and database parsers | accepted |
| [0012](0012-receipt-as-raster-image.md) | Render the receipt as a raster image | accepted |
| [0013](0013-track-selection-audible-and-mid-track.md) | Track selection: audible and mid-track | accepted, amended by [0023](0023-fallback-prefers-on-air-with-mixer.md) |
| [0014](0014-wifi-client-and-timed-access-point.md) | Wi-Fi client and time-limited access point for configuration | accepted |
| [0015](0015-update-bundles.md) | Software updates as signed bundles applied atomically | accepted, amended by [0022](0022-system-files-in-update-bundles.md) |
| [0016](0016-web-interface-stack.md) | Web interface stack: Flask with server-rendered templates, served by waitress | accepted |
| [0017](0017-battery-powered-usb-receipt-printer.md) | Battery-powered 58 mm receipt printer on USB | accepted; data path superseded by [0019](0019-print-over-bluetooth.md) |
| [0018](0018-platform-raspberry-pi-4.md) | Platform Raspberry Pi 4 Model B | accepted |
| [0019](0019-print-over-bluetooth.md) | Send receipts to the printer over Bluetooth | accepted; power path superseded by [0021](0021-charge-the-printer-from-the-power-socket.md) |
| [0020](0020-announce-with-a-virtual-device-number.md) | Announce on Pro DJ Link with a virtual device number | accepted |
| [0021](0021-charge-the-printer-from-the-power-socket.md) | Charge the printer directly from the power socket | accepted |
| [0022](0022-system-files-in-update-bundles.md) | System files of the image in update bundles | accepted, amends [0015](0015-update-bundles.md) |
| [0023](0023-fallback-prefers-on-air-with-mixer.md) | Selection fallback prefers on-air decks when a mixer is present | accepted, amends [0013](0013-track-selection-audible-and-mid-track.md) |

New ADRs start from [0000-template.md](0000-template.md).
