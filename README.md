# TrainerMenuKit

One trainer menu for all cracks: built once while the display is blanked, then
only changed cells are rewritten in the lower border. No KERNAL, no IRQ; CIA1
keyboard matrix plus joystick ports 1 and 2. A gliding multicolour sprite bar
marks the cursor. Written in KickAssembler.

![Demo menu](docs/menu-demo.png)

Used by the Katakis, Space Taxi, Flimbo's Quest, Tie Break, Rubicon and Grand Prix Circuit cracks
(github.com/mburgst/Crack-*), each with its own JSON config.

## Requirements

Python 3, Java and [KickAssembler](http://theweb.dk/KickAssembler/) (tested 5.25)
and, for the tests, VICE 3.10 (`x64sc`, Windows; the test keeps its window hidden).
Set the `KICKASS` (path to `KickAss.jar`), `JAVA` and `VICE` environment variables
if they are not in the default `C:\C64\Tools` locations.

The core is `core/menu.asm`; the builder generates `config.asm` (constants),
`data.asm` (tables, texts, store code) and `main.asm`, which `#import`s all three.

## Use

```
python tools/build_menu.py examples/demo.json build/demo
```

Outputs in the target folder:

| File | Content |
| --- | --- |
| `trainer-menu.bin` | raw binary for the configured `base` (no load address) |
| `trainer-menu-symbols.asm` | for KickAssembler (`#import`): `.label TM_COLD`, `TM_RESUME`, `TM_RESULT`, `TM_VALUES`, `TM_END`, `TM_FRAME`, `TM_VAL_<id>`; `.const TM_RET_<id>` |
| `trainer-menu.inc` | the same symbols as plain `NAME = $xxxx` lines (other assemblers) |
| `trainer-menu.labels` | all core labels as `name = $xxxx` (test tools) |
| `report.json` | size, end address, labels |

Caller: `jsr TM_COLD` (defaults) or `jsr TM_RESUME` (keep values and cursor).
A returns the `return` value of the action/start item. On exit the configured
`store` targets are written, then `$01`, VIC, CIA1 DDR/port A and 6 zero-page
bytes are restored. The display stays blanked (`exit_blank`).

KickAssembler caller (see `examples/demo-wrapper.asm`):

```
#import "trainer-menu-symbols.asm"
        jsr TM_COLD
        ...
* = TM_BASE "menu"
        .import binary "trainer-menu.bin"
```

Game instructions or any other extra screen: an `action` item (for example
`"key": "D", "return": 3`) ends the menu with that code; the caller shows its
page and then calls `TM_RESUME`, which redraws the menu with values and cursor
unchanged. The kit has no text reader of its own, to stay small.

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

## Guide reader

`guide/` holds the page reader for game instructions behind menu key D (same controls in
every crack) and the text packer for it. See [guide/README.md](guide/README.md).

## License

MIT, see [LICENSE](LICENSE).
