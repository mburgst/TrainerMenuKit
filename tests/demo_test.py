"""Headless VICE check of the demo menu.

Builds examples/demo.json, runs it in a hidden x64sc and verifies:
  * every screen change after the first frame happens in the border
    (raster position after draw_dirty is outside lines 51..250),
  * the display is never blanked while the menu runs,
  * each input changes only the expected screen rows,
  * values, hotkeys, master gating, actions/resume and stored results.
Screenshots go to build/demo-test/.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT / "tests"))
from hidden_vice import HiddenViceBinary  # noqa: E402
from keyboard_matrix import set_keys  # noqa: E402
import struct

VICE = Path(os.environ.get("VICE", r"C:\C64\Tools\GTK3VICE-3.10-win64\bin\x64sc.exe"))
TASS = Path(os.environ.get("TASS", r"C:\C64\Tools\64tass-1.60.3243\64tass.exe"))
BUILD = KIT / "build" / "demo"
OUT = KIT / "build" / "demo-test"

UP, DOWN, LEFT, RIGHT, FIRE = 1, 2, 4, 8, 16
JOY_PORT = 1  # VICE monitor joyports are 0-based: 1 = C64 port 2


def build():
    subprocess.run([sys.executable, str(KIT / "tools/build_menu.py"), str(KIT / "examples/demo.json"),
                    str(BUILD), "--test"], check=True)
    (BUILD / "demo-wrapper.asm").write_text((KIT / "examples/demo-wrapper.asm").read_text())
    subprocess.run([str(TASS), "-q", "-o", "demo.prg", "-l", "demo.labels", "demo-wrapper.asm"],
                   cwd=BUILD, check=True)
    labels = {}
    text = (BUILD / "trainer-menu.labels").read_text() + (BUILD / "demo.labels").read_text()
    for line in text.splitlines():
        m = re.match(r"(\w+)\s*=\s*\$([0-9a-fA-F]+)", line)
        if m:
            labels[m[1]] = int(m[2], 16)
    return labels


class Menu:
    def __init__(self, v, labels, machine):
        self.v, self.l, self.machine = v, labels, machine
        self.after_draw = labels["tm_frame"] + 6
        self.worst_raster = []
        self.frames = 0

    def raster(self):
        io = self.v.memory(0xd011, 0xd012, "io")
        return ((io[0] & 0x80) << 1) | io[1], io[0]

    def frame(self, n=1):
        for _ in range(n):
            self.v.resume_until(self.after_draw, timeout=20)
            line, d011 = self.raster()
            assert d011 & 0x10, f"display blanked during menu (d011={d011:02x})"
            assert not (51 <= line <= 250), f"screen update ran into visible area, raster {line}"
            self.worst_raster.append(line)
            self.frames += 1

    def screen(self):
        return self.v.memory(0x0400, 0x07e7), self.v.memory(0xd800, 0xdbe7, "io")

    def values(self):
        n = len(json.loads((KIT / "examples/demo.json").read_text())["items"])
        return list(self.v.memory(self.l["tm_values"], self.l["tm_values"] + n - 1))

    def sel(self):
        return self.v.memory(self.l["sel"], self.l["sel"])[0]

    def device(self, ident):
        name = b"JoyPort2Device"
        self.v.request(0x52, bytes([1, len(name)]) + name + b"\4" + struct.pack("<I", ident))

    def joy(self, bits, hold=2, settle=12):
        # VICE 3.10: the monitor joystick value reaches port 2 with device 37
        # (as in the Flimbo tests); that device also pulls PA5-7 low, so it is
        # attached only while the stick is used and keys are tested without it.
        self.device(37)
        self.v.joystick(JOY_PORT, 255 ^ bits)   # monitor value is active low
        self.frame(hold)
        self.v.joystick(JOY_PORT, 255)
        self.device(0)
        self.frame(settle)

    def key(self, *names, settle=12, exits=False):
        """Press real matrix keys for two frames. exits=True: menu leaves via tm_exit."""
        tmp = OUT / self.machine / "kbd"
        set_keys(self.v, tmp, names)
        if exits:
            self.v.resume_until(self.l["tm_exit"], timeout=20)
            set_keys(self.v, tmp, ())
            return
        self.frame(2)
        set_keys(self.v, tmp, ())
        self.frame(settle)


def rows_changed(a, b):
    """Rows whose characters or colours differ (row 0 colours shimmer)."""
    rows = set()
    for i in range(1000):
        if a[0][i] != b[0][i] or (a[1][i] & 15) != (b[1][i] & 15):
            rows.add(i // 40)
    return sorted(rows)


def run(machine):
    labels = build()
    out = OUT / machine
    out.mkdir(parents=True, exist_ok=True)
    report = {"machine": machine, "checks": []}

    def check(name, cond, detail=None):
        report["checks"].append({"name": name, "passed": bool(cond), "detail": detail})
        print(("PASS " if cond else "FAIL ") + name + ("" if detail is None else f"  {detail}"))

    v = HiddenViceBinary(VICE, out / "vice.log", machine=machine, warp=True)
    with v:
        v.load_ram_basic(BUILD / "demo.prg")
        v.resume_until(labels["tm_frame"], timeout=60)
        m = Menu(v, labels, machine)
        m.device(0)
        m.frame(20)
        v.screenshot(out / "01-initial.png")
        s0 = m.screen()
        check("cursor starts on START GAME", m.sel() == 11, m.sel())
        check("trainers greyed while master off", s0[1][5 * 40 + 4] & 15 == 11)

        m.joy(UP)
        s1 = m.screen()
        check("UP moves cursor to INSTRUCTIONS", m.sel() == 9, m.sel())
        check("UP changes only rows 13, 15 and help", rows_changed(s0, s1) == [0, 13, 15, 24],
              rows_changed(s0, s1))
        m.frame(10)
        v.screenshot(out / "02-up.png")

        m.key('1')                      # hotkey: master on
        s2 = m.screen()
        check("hotkey 1 switches master on", m.values()[0] == 1, m.values())
        check("cursor jumped to master", m.sel() == 0, m.sel())
        check("trainer rows lit after master on", s2[1][5 * 40 + 4] & 15 == 15)
        v.screenshot(out / "03-master-on.png")

        m.joy(DOWN)
        m.joy(FIRE)
        check("FIRE toggles UNLIMITED LIVES", m.values()[1] == 1, m.values())
        before = m.screen()
        m.joy(DOWN)
        m.joy(DOWN)
        m.joy(DOWN)                      # START LEVEL
        check("cursor on START LEVEL", m.sel() == 4, m.sel())
        for _ in range(3):
            m.joy(RIGHT)
        check("RIGHT x3 -> level 4", m.values()[4] == 4, m.values())
        m.joy(LEFT)
        m.joy(LEFT)
        m.joy(LEFT)
        m.joy(LEFT)
        check("LEFT wraps 1 -> 12", m.values()[4] == 12, m.values())
        v.screenshot(out / "04-level.png")
        m.key('8')                       # hotkey: loader choice -> KERNAL
        check("hotkey 8 cycles loader", m.values()[5] == 1, m.values())
        v.screenshot(out / "05-loader.png")
        # hold DOWN: autorepeat
        m.device(37)
        v.joystick(JOY_PORT, 255 ^ DOWN)
        m.frame(40)
        v.joystick(JOY_PORT, 255)
        m.device(0)
        m.frame(10)
        check("held DOWN auto-repeats", m.sel() not in (5, 6), m.sel())
        # action + resume
        m.key('V', exits=True)           # 'V' scores action
        v.resume_until(labels["tm_frame"], timeout=20)
        count = v.memory(0x02f1, 0x02f1)[0]
        check("action V returned and menu resumed", count == 1, count)
        m.frame(15)
        check("values kept after resume", m.values()[4] == 12 and m.values()[0] == 1, m.values())
        v.screenshot(out / "06-resumed.png")
        report["worst_raster_after_draw"] = sorted(set(m.worst_raster))[-5:]
        # start via RETURN key
        m.key('RETURN', exits=True)
        v.resume_until(labels["demo_done"], timeout=20)
        res = v.memory(0x02a0, 0x02a6)
        check("RETURN starts, result 0", v.memory(0x02f0, 0x02f0)[0] == 0)
        check("stored results", list(res) == [1, 1, 0, 0, 11, 1, 1], list(res))
    report["passed"] = all(c["passed"] for c in report["checks"])
    (out / "report.json").write_text(json.dumps(report, indent=1))
    return report["passed"]


if __name__ == "__main__":
    ok = all(run(m) for m in (sys.argv[1:] or ["pal", "ntsc"]))
    sys.exit(0 if ok else 1)
