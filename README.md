# TrainerMenuKit

One trainer menu for all cracks: built once while the display is blanked, then
only changed cells are rewritten in the lower border. No KERNAL, no IRQ; CIA1
keyboard matrix plus joystick ports 1 and 2. A gliding multicolour sprite bar
marks the cursor.

Used by the Katakis, Space Taxi, Flimbo's Quest, Tie Break and Rubicon cracks
(github.com/mburgst/Crack-*), each with its own JSON config.

## Requirements

Python 3, [64tass](https://sourceforge.net/projects/tass64/) (tested 1.60) and, for
the tests, VICE 3.10 (`x64sc`, Windows; the test keeps its window hidden). Set the
`TASS` and `VICE` environment variables if they are not in the default
`C:\C64\Tools` locations.

## Use

```
python tools/build_menu.py examples/demo.json build/demo
```

Outputs in the target folder:

| File | Content |
| --- | --- |
| `trainer-menu.bin` | raw binary for the configured `base` (no load address) |
| `trainer-menu.inc` | `TM_COLD`, `TM_RESUME`, `TM_RESULT`, `TM_VALUES`, `TM_VAL_<id>`, `TM_RET_<id>`; plain `NAME = $xxxx` lines that ACME, DASM, ca65 and 64tass all accept |
| `report.json` | size, end address, labels |

Caller: `jsr TM_COLD` (defaults) or `jsr TM_RESUME` (keep values and cursor).
A returns the `return` value of the action/start item. On exit the configured
`store` targets are written, then `$01`, VIC, CIA1 DDR/port A and 6 zero-page
bytes are restored. The display stays blanked (`exit_blank`).

## Config (JSON)

Top level: `base`, `screen`, `charset` (`"rom"` in VIC banks 0/2, or
`{"copy_to": addr}`), `sprite` (64-byte block in the screen's bank, or `null`
for no bar), `zp` (6 bytes, saved), `theme` (`blue`, `gold`, `grey`),
`colors` (overrides), `title` (lines), `footer`, `help`, `shimmer`,
`show_keys`, `exit_blank`, `max_size`.

Item types: `master`, `toggle` (`values`), `number` (`range`), `choice`
(`choices`), `separator`, `text`, `space`, `action`, `start` (`return`).
Common fields: `id`, `text`, `key` (matrix key name, see `MATRIX` in the
builder), `help` (max 38 chars), `default`, `gated` (greyed while the master
is off and stored as its lowest value: OFF, or the range minimum), `cursor` (initial cursor item).

`store`: `{"addr": a}` value, `{"addr": a, "sub": n}` / `"add"`,
`{"addr": a, "map": [..]}` lookup, `{"addr": a, "bit": mask}`; a list for
several targets. Targets in `$D000-$DFFF` are written with `$01=$34`.

## Test

```
python tests/demo_test.py          # PAL and NTSC, hidden VICE 3.10
```

Checks that every screen change after the first frame ends outside raster
lines 51..250, that the display never blanks, that each input changes only
the expected rows, and values/hotkeys/master gating/actions/stored results.
Keys are pressed in the real CIA matrix through VICE's KEYBOARD snapshot
module; the joystick through the monitor with joyport device 37.

## License

MIT, see [LICENSE](LICENSE).
