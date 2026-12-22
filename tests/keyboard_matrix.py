"""Press real C64 keyboard-matrix keys in VICE by editing the KEYBOARD module
of a snapshot (format: VICE keyboard.c, KEYBOARD v1.1). The binary-monitor
keyboard feed only fills the KERNAL buffer; the menu reads CIA1 directly.
Adapted from Crack_Flimbos_Quest/tests/keyboard_snapshot.py."""
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from build_menu import KEYCODE  # noqa: E402


def set_keys(vice, folder: Path, names=()):
    folder.mkdir(parents=True, exist_ok=True)
    before, after = folder / "kbd-before.vsf", folder / "kbd-after.vsf"
    vice.snapshot(before)
    data = bytearray(before.read_bytes())
    marker = b"KEYBOARD" + bytes(8)
    at = data.find(marker)
    assert at >= 0 and data.find(marker, at + 1) < 0, "missing/ambiguous KEYBOARD module"
    assert data[at + 16:at + 18] == b"\1\1", "unsupported KEYBOARD module version"
    assert struct.unpack_from("<I", data, at + 18)[0] == 118
    values = [0] * 24
    for name in names:
        row, column = divmod(KEYCODE[name], 8)
        values[row] |= 1 << column
        values[16 + column] |= 1 << row
    struct.pack_into("<24I", data, at + 22, *values)
    after.write_bytes(data)
    vice.restore(after)
