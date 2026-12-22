"""TrainerMenuKit builder.

Reads a per-game JSON menu description, generates config/data sources for
the KickAssembler core, assembles a raw binary at the configured base address
and writes the symbols twice: trainer-menu-symbols.asm for KickAssembler
(#import) and trainer-menu.inc as plain NAME = $xxxx lines.

usage: python build_menu.py CONFIG.json OUTDIR [--test] [--demo]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
KICKASS = Path(os.environ.get("KICKASS", r"C:\C64\Tools\Assembler\KickAssembler5\KickAss.jar"))
JAVA = os.environ.get("JAVA", "java")

TYPES = {"static": 0, "separator": 0, "space": 0, "text": 0,
         "toggle": 1, "master": 2, "number": 3, "choice": 4,
         "action": 5, "start": 6}
VALUE_TYPES = {"toggle", "master", "number", "choice"}

# C64 keyboard matrix: code = row*8 + column ($DC00 row bit, $DC01 column bit)
MATRIX = [
    ["DEL", "RETURN", "CRSR_RIGHT", "F7", "F1", "F3", "F5", "CRSR_DOWN"],
    ["3", "W", "A", "4", "Z", "S", "E", "LSHIFT"],
    ["5", "R", "D", "6", "C", "F", "T", "X"],
    ["7", "Y", "G", "8", "B", "H", "U", "V"],
    ["9", "I", "J", "0", "M", "K", "O", "N"],
    ["+", "P", "L", "-", ".", ":", "@", ","],
    ["POUND", "*", ";", "HOME", "RSHIFT", "=", "UP_ARROW", "/"],
    ["1", "LEFT_ARROW", "CTRL", "2", "SPACE", "C=", "Q", "RUN_STOP"],
]
KEYCODE = {name: r * 8 + c for r, row in enumerate(MATRIX) for c, name in enumerate(row)}
RESERVED_KEYS = {"RETURN", "SPACE", "CRSR_DOWN", "CRSR_RIGHT", "LSHIFT", "RSHIFT"}
KEY_LABEL = {"LEFT_ARROW": "\x1f", "UP_ARROW": "\x1e", "POUND": "\x1c", "C=": "C="}

THEMES = {
    "blue": dict(BORDER=0, BG=0, TITLE=1, TITLE2=15, LINE=6, LABEL=15, SEL=1, DIS=11,
                 VON=13, VOFF=12, FLASH=1, DOTS=11, SEP=14, HELP=3, FOOT=12, KEY=14,
                 BAR_C1=6, BAR_C2=14, BAR_C3=4, BAR_PATTERN="2111111112",
                 SHIMMER=[6, 6, 14, 14, 3, 3, 1, 1, 1, 1, 3, 3, 14, 14, 6, 6]),
    "gold": dict(BORDER=0, BG=0, TITLE=7, TITLE2=15, LINE=9, LABEL=15, SEL=1, DIS=11,
                 VON=7, VOFF=12, FLASH=1, DOTS=11, SEP=8, HELP=7, FOOT=12, KEY=8,
                 BAR_C1=9, BAR_C2=8, BAR_C3=2, BAR_PATTERN="2111111112",
                 SHIMMER=[9, 9, 8, 8, 7, 7, 1, 1, 1, 1, 7, 7, 8, 8, 9, 9]),
    "green": dict(BORDER=0, BG=0, TITLE=13, TITLE2=15, LINE=5, LABEL=15, SEL=1, DIS=11,
                  VON=7, VOFF=12, FLASH=1, DOTS=11, SEP=13, HELP=13, FOOT=12, KEY=13,
                  BAR_C1=5, BAR_C2=13, BAR_C3=5, BAR_PATTERN="2111111112",
                  SHIMMER=[5, 5, 13, 13, 7, 7, 1, 1, 1, 1, 7, 7, 13, 13, 5, 5]),
    "grey": dict(BORDER=0, BG=0, TITLE=1, TITLE2=15, LINE=12, LABEL=15, SEL=1, DIS=11,
                 VON=1, VOFF=11, FLASH=13, DOTS=11, SEP=12, HELP=15, FOOT=12, KEY=12,
                 BAR_C1=11, BAR_C2=12, BAR_C3=11, BAR_PATTERN="2111111112",
                 SHIMMER=[11, 11, 12, 12, 15, 15, 1, 1, 1, 1, 15, 15, 12, 12, 11, 11]),
}


def num(value):
    return int(value, 0) if isinstance(value, str) else int(value)


def scr(text: str) -> list[int]:
    """ASCII -> C64 screen codes (upper case/graphics set)."""
    out = []
    for ch in text.upper():
        o = ord(ch)
        if ch == "@":
            out.append(0)
        elif "A" <= ch <= "Z":
            out.append(o - 64)
        elif ch == "\x1c":
            out.append(28)
        elif ch == "\x1e":
            out.append(30)
        elif ch == "\x1f":
            out.append(31)
        elif ch in "[]":
            out.append(27 if ch == "[" else 29)
        elif 32 <= o <= 63:
            out.append(o)
        elif ch == "~":            # horizontal line graphic
            out.append(0x40)
        else:
            raise ValueError(f"character {ch!r} has no screen code")
    return out


def byte_list(values):
    return ",".join(f"${v & 0xff:02x}" for v in values)


class Menu:
    def __init__(self, cfg: dict, test: bool):
        self.cfg = cfg
        self.test = test
        self.items = cfg["items"]
        self.theme = dict(THEMES[cfg.get("theme", "blue")])
        self.theme.update({k.upper(): v for k, v in cfg.get("colors", {}).items()})
        self.base = num(cfg["base"])
        if self.base < 0x0200:
            raise ValueError("base must be $0200 or higher")
        self.screen = num(cfg.get("screen", "0x0400"))
        if self.screen & 0x3ff:
            raise ValueError("screen must be on a 1 KB boundary")
        self.bank = self.screen >> 14
        cs = cfg.get("charset", "rom")
        if cs == "rom":
            if self.bank not in (0, 2):
                raise ValueError("ROM charset is visible to the VIC only in banks 0 and 2")
            self.charset, self.charset_copy = (self.bank << 14) | 0x1000, 0
        else:
            self.charset, self.charset_copy = num(cs["copy_to"]), 1
            if self.charset & 0x7ff or self.charset >> 14 != self.bank:
                raise ValueError("charset copy must be 2 KB aligned in the screen's VIC bank")
        spr = cfg.get("sprite")
        self.sprites = spr is not None
        self.sprite = num(spr) if spr is not None else 0
        if self.sprites and (self.sprite & 63 or self.sprite >> 14 != self.bank):
            raise ValueError("sprite data must be 64-byte aligned in the screen's VIC bank")
        self.zp = num(cfg.get("zp", "0xf7"))
        self.show_keys = cfg.get("show_keys", True)
        self.help_on = cfg.get("help", True)
        self.layout()

    # -- layout -----------------------------------------------------------
    def layout(self):
        title = self.cfg.get("title", [])
        self.title = title
        top = len(title)
        self.line_rows = [top] if title else []
        if self.help_on:
            self.help_row, foot_row, foot_line = 24, 23, 22
        else:
            self.help_row, foot_row, foot_line = 0xff, 24, 23
        self.foot_row, self.foot_line = foot_row, foot_line
        self.line_rows.append(foot_line)
        first = top + 1 if title else 0
        last = foot_line - 1
        n = len(self.items)
        if first + 1 + n <= last:           # breathing space under the title
            first += 1
        if first + n - 1 > last:
            raise ValueError(f"{n} rows do not fit between rows {first} and {last}")
        for i, it in enumerate(self.items):
            it["_row"] = first + i
            if it["type"] not in TYPES:
                raise ValueError(f"unknown item type {it['type']}")
        self.labcol = 4 if self.show_keys else 2
        widths = [3]
        for it in self.items:
            t = it["type"]
            if t in ("toggle", "master"):
                it.setdefault("values", ["OFF", "ON"] if t == "toggle" else ["NO", "YES"])
                if len(it["values"]) != 2:
                    raise ValueError("toggle/master need exactly two value texts")
                widths += [len(v) for v in it["values"]]
            elif t == "choice":
                widths += [len(v) for v in it["choices"]]
        self.valw = max(widths)
        self.valcol = 38 - self.valw

    # -- generation ---------------------------------------------------------
    def generate(self, out: Path):
        th = self.theme
        items = self.items
        n = len(items)
        master = [i for i, it in enumerate(items) if it["type"] == "master"]
        start = [i for i, it in enumerate(items) if it["type"] == "start"]
        if len(master) > 1:
            raise ValueError("only one master switch")
        selectable = [i for i, it in enumerate(items) if TYPES[it["type"]]]
        if not selectable:
            raise ValueError("menu has nothing selectable")
        first_sel = next((i for i, it in enumerate(items) if it.get("cursor")), selectable[0])

        strings, str_index = [], {}

        def value_string(text):
            padded = text.rjust(self.valw)
            if padded not in str_index:
                str_index[padded] = len(strings)
                strings.append(padded)
            return str_index[padded]

        t_type, t_row, t_len, t_min, t_max, t_def = [], [], [], [], [], []
        t_key, t_ret, t_vbase, t_gated, helps = [], [], [], [], []
        runs = []
        for i, it in enumerate(items):
            t = it["type"]
            row = it["_row"]
            text = it.get("text", "")
            t_type.append(TYPES[t])
            t_row.append(row)
            t_len.append(max(1, len(text)))
            lo, hi, vb = 0, 0, 0
            if t in ("toggle", "master"):
                lo, hi = 0, 1
                vb = value_string(it["values"][0])
                value_string(it["values"][1])
                if str_index[it["values"][1].rjust(self.valw)] != vb + 1:
                    vb = len(strings)
                    strings.extend(v.rjust(self.valw) for v in it["values"])
            elif t == "number":
                lo, hi = it["range"]
            elif t == "choice":
                lo, hi = 0, len(it["choices"]) - 1
                vb = len(strings)
                strings.extend(c.rjust(self.valw) for c in it["choices"])
            default = it.get("default", lo)
            if isinstance(default, bool):
                default = int(default)
            if t == "choice" and isinstance(default, str):
                default = it["choices"].index(default)
            if not lo <= default <= hi:
                raise ValueError(f"default of {text!r} outside {lo}..{hi}")
            t_min.append(lo)
            t_max.append(hi)
            t_def.append(default)
            t_vbase.append(vb)
            t_gated.append(2 if it.get("readonly") else 1 if it.get("gated") else 0)
            t_ret.append(it.get("return", 0))
            key = it.get("key")
            if key is not None:
                key = str(key).upper()
                if key not in KEYCODE or key in RESERVED_KEYS:
                    raise ValueError(f"key {key} not available as hotkey")
                t_key.append(KEYCODE[key])
            else:
                t_key.append(0xfe)
            helps.append(it.get("help"))
            # static runs
            if t == "separator":
                label = f" {text} " if text else ""
                width = 36
                left = (width - len(label)) // 2
                line = "~" * left + label + "~" * (width - left - len(label))
                runs.append((row, 2, th["SEP"], line))
            elif t == "text":
                runs.append((row, self.labcol, th["LABEL"], text))
            elif t != "space":
                runs.append((row, self.labcol, th["LABEL"], text))
                if t in VALUE_TYPES:
                    dots_from = self.labcol + len(text) + 1
                    dots_to = self.valcol - 2
                    if dots_to >= dots_from:
                        runs.append((row, dots_from, th["DOTS"], "." * (dots_to - dots_from + 1)))
                if self.show_keys and key is not None:
                    runs.append((row, 1, th["KEY"], KEY_LABEL.get(key, key)[:2]))
        if len(strings) > 255:
            raise ValueError("too many value strings")
        for r, line in enumerate(self.title):
            runs.append((r, (40 - len(line)) // 2, th["TITLE"] if r == 0 else th["TITLE2"], line))
        for r in self.line_rows:
            runs.append((r, 0, th["LINE"], "~" * 40))
        foot = self.cfg.get("footer", "UP/DOWN SELECT  LEFT/RIGHT CHANGE  FIRE")
        runs.append((self.foot_row, (40 - len(foot)) // 2, th["FOOT"], foot))

        pattern = th["BAR_PATTERN"]
        shape = []
        for line in range(21):
            code = int(pattern[line]) if line < len(pattern) else 0
            shape += [(0, 0x55, 0xaa, 0xff)[code]] * 3
        shape.append(0)
        bar_x = [24 + 48 * k for k in range(7)]
        msb = sum(1 << k for k, x in enumerate(bar_x) if x > 255)

        cfg_lines = [
            f"BASE = ${self.base:04x}", f"SCREEN = ${self.screen:04x}",
            f"VICBANK_BITS = {3 - self.bank}",
            f"D018_VAL = ${(((self.screen & 0x3fff) >> 10) << 4) | (((self.charset & 0x3fff) >> 11) << 1):02x}",
            f"CHARSET_COPY = {self.charset_copy}", f"CHARSET_ADDR = ${self.charset:04x}",
            f"CURSOR_SPRITES = {int(self.sprites)}", f"SPRITE_ADDR = ${self.sprite:04x}",
            f"SPRITE_PTR = ${(self.sprite & 0x3fff) >> 6:02x}",
            f"ZP = ${self.zp:02x}", f"NUM_ITEMS = {n}",
            f"MASTER_IDX = ${master[0] if master else 0xff:02x}",
            f"START_IDX = ${start[0] if start else 0xff:02x}",
            f"FIRST_SEL = {first_sel}", f"LABCOL = {self.labcol}",
            f"VALCOL = {self.valcol}", f"VALW = {self.valw}",
            f"HELP_ROW = ${self.help_row:02x}",
            f"TITLE_SHIMMER = {int(bool(self.title) and self.cfg.get('shimmer', True))}",
            "TITLE_ROW = 0", f"EXIT_BLANK = {int(self.cfg.get('exit_blank', True))}",
            f"TEST_HOOKS = {int(self.test)}", "BAR_Y0 = 49", f"BAR_MSB = ${msb:02x}",
        ]
        for k in ("BORDER", "BG", "LABEL", "SEL", "DIS", "VON", "VOFF", "FLASH", "HELP"):
            cfg_lines.append(f"COL_{k} = {th[k]}")
        for k in ("BAR_C1", "BAR_C2", "BAR_C3"):
            cfg_lines.append(f"{k} = {th[k]}")
        (out / "config.asm").write_text("".join(f".const {l}\n" for l in cfg_lines))

        d = []
        d.append("it_type: .byte " + byte_list(t_type))
        d.append("it_row: .byte " + byte_list(t_row))
        d.append("it_len: .byte " + byte_list(t_len))
        d.append("it_min: .byte " + byte_list(t_min))
        d.append("it_max: .byte " + byte_list(t_max))
        d.append("it_def: .byte " + byte_list(t_def))
        d.append("it_key: .byte " + byte_list(t_key))
        d.append("it_ret: .byte " + byte_list(t_ret))
        d.append("it_vbase: .byte " + byte_list(t_vbase))
        d.append("it_gated: .byte " + byte_list(t_gated))
        d.append("scr_lo: .byte " + ",".join(f"<(SCREEN+{40 * r})" for r in range(25)))
        d.append("scr_hi: .byte " + ",".join(f">(SCREEN+{40 * r})" for r in range(25)))
        if strings:
            d.append("str_lo: .byte " + ",".join(f"<str{k}" for k in range(len(strings))))
            d.append("str_hi: .byte " + ",".join(f">str{k}" for k in range(len(strings))))
            for k, s in enumerate(strings):
                d.append(f"str{k}: .byte {byte_list(scr(s))}")
        else:
            d.append("str_lo:\nstr_hi:")
        if self.help_on:
            d.append("help_lo: .byte " + ",".join(f"<help{k}" if h else "0" for k, h in enumerate(helps)))
            d.append("help_hi: .byte " + ",".join(f">help{k}" if h else "0" for k, h in enumerate(helps)))
            for k, h in enumerate(helps):
                if h:
                    if len(h) > 38:
                        raise ValueError(f"help text longer than 38: {h!r}")
                    d.append(f"help{k}: .byte {(40 - len(h)) // 2},{byte_list(scr(h))},$ff")
        d.append("runs:")
        for row, col, colour, text in runs:
            codes = scr(text)
            if len(codes) > 3 and len(set(codes)) == 1:
                d.append(f"    .byte {row},{col},{colour},$fe,{codes[0]},{len(codes)}")
            else:
                d.append(f"    .byte {row},{col},{colour},{byte_list(codes)},$ff")
        d.append("    .byte $ff")
        if self.sprites:
            d.append("bar_shape: .byte " + byte_list(shape))
            d.append("bar_x: .byte " + byte_list(bar_x))
        if self.title:
            d.append("sh_tab: .byte " + byte_list(th["SHIMMER"]))
        d.append("apply_results:")
        d += self.apply_code(master[0] if master else None)
        d.append("    rts")
        (out / "data.asm").write_text("\n".join(d) + "\n")
        (out / "main.asm").write_text(
            f'#import "config.asm"\n* = BASE\n#import "{(KIT / "core" / "menu.asm").as_posix()}"\n'
            '#import "data.asm"\ntm_end:\n')

    def apply_code(self, master):
        code = []
        for i, it in enumerate(self.items):
            st = it.get("store")
            if not st:
                continue
            stores = st if isinstance(st, list) else [st]
            code.append(f"    // {it.get('text', '')}")
            code.append(f"    ldx tm_values+{i}")
            if it.get("gated") and master is not None:
                # master off: the item's lowest value (OFF, or the range minimum)
                low = it["range"][0] if it["type"] == "number" else 0
                code += [f"    lda tm_values+{master}", "    bne !f+", f"    ldx #{low}", "!f:"]
            for s in stores:
                addr = num(s["addr"])
                io = 0xd000 <= addr <= 0xdfff
                if io:
                    code += ["    lda #$34", "    sta $01"]
                if "bit" in s:
                    mask = num(s["bit"])
                    code += [f"    lda ${addr:04x}", f"    and #${~mask & 0xff:02x}", "    cpx #0",
                             "    beq !f+", f"    ora #${mask:02x}", f"!f: sta ${addr:04x}"]
                elif "map" in s:
                    code += [f"    lda map{i}_{stores.index(s)},x", f"    sta ${addr:04x}",
                             f"    jmp !f+", f"map{i}_{stores.index(s)}: .byte {byte_list([num(v) for v in s['map']])}",
                             "!f:"]
                else:
                    add = num(s.get("add", 0)) - num(s.get("sub", 0))
                    code += ["    txa"]
                    if add & 0xff:
                        code += ["    clc", f"    adc #${add & 0xff:02x}"]
                    code += [f"    sta ${addr:04x}"]
                if io:
                    code += ["    lda #$35", "    sta $01"]
        return code


def assemble(out: Path):
    cmd = [JAVA, "-jar", str(KICKASS), str(out / "main.asm"), "-binfile",
           "-o", str(out / "trainer-menu.bin"), "-symbolfile",
           "-bytedumpfile", str(out / "trainer-menu.lst")]
    r = subprocess.run(cmd, cwd=out, capture_output=True, text=True)
    (out / "kickass.log").write_text(r.stdout + r.stderr)
    if r.returncode or "Error" in r.stdout:
        sys.exit(r.stdout + r.stderr)
    labels = {}
    for line in (out / "main.sym").read_text().splitlines():
        m = re.match(r"\s*\.label\s+(\w+)\s*=\s*\$([0-9a-fA-F]+)", line)
        if m and not m[1].isupper():          # code/data labels, not config constants
            labels[m[1]] = int(m[2], 16)
    # plain label list for test tools (name = $xxxx)
    (out / "trainer-menu.labels").write_text(
        "".join(f"{k} = ${v:04x}\n" for k, v in sorted(labels.items())))
    return labels


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("outdir")
    ap.add_argument("--test", action="store_true", help="include key injection hook")
    ap.add_argument("--max-size", type=lambda v: int(v, 0), default=None)
    args = ap.parse_args()
    cfg = json.loads(Path(args.config).read_text())
    out = Path(args.outdir).absolute()
    out.mkdir(parents=True, exist_ok=True)
    menu = Menu(cfg, args.test)
    menu.generate(out)
    labels = assemble(out)
    size = (out / "trainer-menu.bin").stat().st_size
    limit = args.max_size or (num(cfg["max_size"]) if "max_size" in cfg else None)
    sym = [f"; TrainerMenuKit symbols for {cfg.get('name', 'menu')} (plain NAME = $xxxx: ACME/DASM/ca65/64tass)",
           f"TM_BASE = ${menu.base:04x}", f"TM_COLD = ${labels['tm_entry_cold']:04x}",
           f"TM_RESUME = ${labels['tm_entry_resume']:04x}", f"TM_RESULT = ${labels['tm_result']:04x}",
           f"TM_VALUES = ${labels['tm_values']:04x}", f"TM_END = ${labels['tm_end']:04x}",
           f"TM_FRAME = ${labels['tm_frame']:04x}"]
    if args.test:
        sym.append(f"TM_INJECT_KEY = ${labels['tm_inject_key']:04x}")
    for i, it in enumerate(menu.items):
        if "id" in it:
            sym.append(f"TM_VAL_{it['id'].upper()} = ${labels['tm_values'] + i:04x}")
            if it["type"] in ("action", "start"):
                sym.append(f"TM_RET_{it['id'].upper()} = {it.get('return', 0)}")
    (out / "trainer-menu.inc").write_text("\n".join(sym) + "\n")
    # KickAssembler: #import "trainer-menu-symbols.asm"
    kick = [f"// TrainerMenuKit symbols for {cfg.get('name', 'menu')} (KickAssembler)"]
    for line in sym[1:]:
        name, value = (x.strip() for x in line.split("="))
        kick.append(f".{'const' if name.startswith('TM_RET_') else 'label'} {name} = {value}")
    (out / "trainer-menu-symbols.asm").write_text("\n".join(kick) + "\n")
    report = {"base": f"${menu.base:04x}", "end": f"${labels['tm_end']:04x}", "bytes": size,
              "items": len(menu.items), "valw": menu.valw, "limit": limit,
              "labels": {k: f"${v:04x}" for k, v in sorted(labels.items())
                         if not k.startswith("_")}}
    (out / "report.json").write_text(json.dumps(report, indent=1))
    print(f"trainer-menu.bin {size} bytes at ${menu.base:04x}-${labels['tm_end'] - 1:04x}")
    if limit and size > limit:
        sys.exit(f"menu is {size} bytes, limit {limit}")


if __name__ == "__main__":
    main()
