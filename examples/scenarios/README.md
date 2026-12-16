# Example scenarios

Scenario files for `track-id-printer simulate`. They cover the track selection
(single deck, transition, mixed-out master with and without a mixer, a fresh
on-air deck with a mixer, track just started, no metadata) and the tracklist
receipt, and use invented titles and artists only.

```sh
track-id-printer simulate examples/scenarios/transition.toml --out out
```

| File | What it shows | Result |
| --- | --- | --- |
| `single-deck.toml` | One deck, mid-track; a second press during the cooldown | prints the track, ignores the press during the cooldown, prints again afterwards |
| `transition.toml` | Two decks on air, then deck 1 faded out | first press prints both tracks (master first), second press only deck 2 |
| `mixed-out-master-with-mixer.toml` | Master deck off air, mixer present | prints only the deck that is on air |
| `fresh-on-air-deck-with-mixer.toml` | Faded-out master at 98 %, deck 2 on air 15 s into its track, mixer present | prints only deck 2 through the fallback, never the off-air master |
| `mixed-out-master-without-mixer.toml` | Master deck near the end, no mixer | prints only the deck that is mid-track |
| `track-just-started.toml` | Track started 3 s ago | prints it through the fallback (playing tempo master; no mixer) |
| `no-metadata.toml` | Tracks missing from every database | prints nothing |
| `tracklist.toml` | Three tracks played in sequence, no mixer, then a double press | prints the tracklist receipt with all three tracks, newest first |

Each file starts with a comment that states the expected result.

## Interactive mode

```sh
track-id-printer simulate examples/scenarios/tracklist.toml --out out --interactive
```

The scenario runs in real time and its `press` and `press_double` events are
ignored; you type the gestures instead (each followed by Enter), the same
mapping as `track-id-printer run --fake-hardware`:

| Input | Gesture | Result |
| --- | --- | --- |
| Enter | single press | the track receipt |
| `d` | double press | the tracklist receipt (if the scenario sets `tracklist = true`) |
| `l` | long press | the credentials receipt, with a pretend access point (`track-id-printer-SIM1` and a fixed sample password) |
| `q` | quit | ends the run |

Other input is ignored.

## Format

```toml
[settings]                 # optional
max_tracks = 2             # 1 or 2
min_percent = 10           # mid-track window
max_percent = 90
cooldown_s = 10            # 0 to 120
paper_width_mm = 58        # 58 or 80
header_text = "NOW PLAYING\n{event}"
footer_text = "Thanks for dancing"
event_name = "Example Night"
qr_mode = "off"            # "off", "fixed" or "template"
qr_url = ""
track_fields = ["album", "bpm"]
tracklist = false          # double press prints the tracklist receipt (default false)
tracklist_length = 10      # 3 to 20

[[players]]                # at least one
device_number = 1          # 1 to 32
ip = "169.254.10.1"
reports_beat_number = true # default true

[mixer]                    # optional; a mixer sends keep-alives as device 33
present = true

[[media]]                  # a medium in a player, with exactly one of:
player = 1
slot = "usb"               # "usb" or "sd"
tracks = [{ id = 1, title = "...", artist = "...", album = "...", bpm = 128.0, duration_s = 300 }]
# pdb = "relative/path/to/export.pdb"   # a synthetic export, relative to the scenario file

[[events]]                 # sorted by `at` (seconds from the start)
at = 0.0
type = "load"              # deck, source_player, slot, track_id
deck = 1
source_player = 1
slot = "usb"
track_id = 1
```

Other event types: `play` and `pause` (`deck`), `on_air` (`deck`, `value`),
`master` (`deck`), `press` (the button), `press_double` (double press: the
tracklist receipt, if `tracklist` is on) and `end`. Without an `end` event the
simulation stops one second after the last event. Decks are not on air and not
master until an event says so.

Never use real `export.pdb` files from your own library; generate synthetic
ones.
