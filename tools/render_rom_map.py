"""Draw the cartridge's built-in sample map to a PNG, to check the tile codec (navi/ccrle.py).

    python tools/render_rom_map.py rom/game.nds map.png

Decodes every tile of /rommap/rommap_kyoto.bin and reports any tile whose encoded
length disagrees with the file's own index: zero mismatches means the decoder consumed
exactly what the game stored.
"""
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from navi import ccrle, nitrofs, planner  # noqa: E402

MAP = "/rommap/rommap_kyoto.bin"
PALETTE = "/rommap/map_lostchara_01.5bg"       # 256 BGR555 colours at offset 0x1C


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    rom, dst = sys.argv[1:]
    d = nitrofs.read_file(rom, MAP)
    pal = nitrofs.read_file(rom, PALETTE)[0x1C:0x21C]
    colours = []
    for i in range(256):
        v, = struct.unpack_from("<H", pal, i * 2)
        colours.append(bytes(((v & 31) << 3, ((v >> 5) & 31) << 3, ((v >> 10) & 31) << 3)))
    w, h, ts = struct.unpack_from("<HHH", d, 0x14)
    index, = struct.unpack_from("<I", d, 0x1C)
    nx, ny = w // ts, h // ts
    img, bad = bytearray(w * h), 0
    for t in range(nx * ny):
        off, = struct.unpack_from("<I", d, index + 4 * t)
        end = struct.unpack_from("<I", d, index + 4 * (t + 1))[0] if t + 1 < nx * ny else len(d)
        px, used = ccrle.decode(d[off:], ts, ts)
        if t + 1 < nx * ny:                     # each stored tile has one trailing byte;
            bad += used + 1 != end - off        # the last one runs to the file's padding
        tx, ty = t % nx, t // nx
        for r in range(ts):
            o = (ty * ts + r) * w + tx * ts
            img[o:o + ts] = px[r * ts:(r + 1) * ts]
    with open(dst, "wb") as fh:
        fh.write(planner._png(w, h, b"".join(colours[i] for i in img)))
    print(f"{w}x{h}, {nx * ny} tiles of {ts}px, length mismatches: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
