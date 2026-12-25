# Shared guide reader

The page reader for game instructions behind menu key D, used by the Grand Prix Circuit
and Space Taxi cracks. Katakis, Flimbo's Quest and Tie Break have readers of their own
because their text has to fit into fixed space, but they use the same controls:

| Key | Action |
|-----|--------|
| SPACE, CRSR right/down, joystick right/down | next page |
| SHIFT+CRSR, joystick left/up | previous page |
| RETURN, D, RUN/STOP, left arrow, fire | back to the menu |

Both ends wrap around, and the bottom line shows the page number.

- `guide_text.py` turns a text file (`=== TITLE` starts a page, `# HEADING` a heading)
  into screen-code streams, optionally packed with byte pairs, and writes
  `guide-config.asm`, `guide-tables.asm` and `guide-text1.asm`/`guide-text2.asm`
  (the text can be split over two memory areas).
- `guide-reader.asm` (KickAssembler) shows the pages. Call `guide_show` between two runs
  of the menu, then `TM_RESUME`. It needs no KERNAL and no IRQ and restores `$01`, the
  VIC, the CIAs and the zero page it uses. The symbols it needs are listed at the top
  of the file.

Add `guide/` to the build's include path and to `sys.path`.
