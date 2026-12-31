"""Print glyphs from the cartridge's kanji fonts as text, to check navi/font.py.

    python tools/view_font.py rom/game.nds 名古屋駅
    python tools/view_font.py rom/game.nds --size 12 --index 0 282 1410

Shades are the font's 4-bit coverage values; see navi/font.py for the file format.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from navi import font, nitrofs  # noqa: E402

SHADES = " .:-=+*#"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("text", nargs="?", default="", help="characters to show")
    ap.add_argument("--index", type=int, nargs="+", default=[], help="glyph numbers to show instead")
    ap.add_argument("--size", type=int, default=10, choices=(8, 10, 12, 14, 16, 18, 20))
    args = ap.parse_args()
    n = args.size
    data = nitrofs.read_file(args.rom, f"/font/font_{n:02d}{n:02d}d.bin")
    record = n * n // 2
    wanted = list(args.index)
    for ch in args.text:
        i = font.glyph_index(ch)
        if i is None:
            print(f"{ch!r} is not in the font", file=sys.stderr)
        else:
            wanted.append(i)
    for start in range(0, len(wanted), 6):
        row = wanted[start:start + 6]
        glyphs = []
        for i in row:
            g = data[i * record:(i + 1) * record]
            nib = [v for b in g for v in (b & 15, b >> 4)]
            glyphs.append(["".join(SHADES[min(v, 7)] for v in nib[y * n:(y + 1) * n]) for y in range(n)])
        print("   ".join(f"{i:<{n}}" for i in row))
        for y in range(n):
            print(" | ".join(g[y] for g in glyphs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
