"""Where map pixels come from.  A source returns palette indices (the palette
is the 256-colour PALT block of /rommap/map_lostchara_01.5bg on the cartridge).
"""
from __future__ import annotations

import struct

from . import ccrle, nitrofs

TILE_BUFFER = 0x2000         # the DS copies a tile reply into an 8 KiB buffer, unchecked

# palette indices seen in the cartridge's own sample map
BACKGROUND, ROAD, ROAD_MINOR, WATER, DARK = 4, 5, 6, 21, 1


class TestPattern:
    """No data needed: a 64 px road grid with a diagonal river, so scrolling is visible."""

    def render(self, x0: int, y0: int, w: int, h: int) -> bytearray:
        out = bytearray(w * h)
        for r in range(h):
            y = y0 + r
            for c in range(w):
                x = x0 + c
                if (x % 256) < 6 or (y % 256) < 6:
                    v = ROAD
                elif (x % 64) < 2 or (y % 64) < 2:
                    v = ROAD_MINOR
                elif (x + y) % 1024 < 40:
                    v = WATER
                elif (x % 256) in (120, 121) and (y % 256) in (120, 121):
                    v = DARK
                else:
                    v = BACKGROUND
                out[r * w + c] = v
        return out


class RomMap:
    """Serves one of the cartridge's built-in maps (/rommap/*.bin), repeated everywhere."""

    def __init__(self, blob: bytes) -> None:
        self.w, self.h, self.ts = struct.unpack_from("<HHH", blob, 0x14)
        table, = struct.unpack_from("<I", blob, 0x1C)
        nx, ny = self.w // self.ts, self.h // self.ts
        self.ox = self.oy = 0       # world pixel where one copy of the map starts
        self.repeat = True          # False: plain background outside that one copy
        self.pixels = bytearray(self.w * self.h)
        for t in range(nx * ny):
            off, = struct.unpack_from("<I", blob, table + 4 * t)
            px, _ = ccrle.decode(blob[off:off + 4 * self.ts * self.ts], self.ts, self.ts)
            tx, ty = (t % nx) * self.ts, (t // nx) * self.ts
            for r in range(self.ts):
                base = (ty + r) * self.w + tx
                self.pixels[base:base + self.ts] = px[r * self.ts:(r + 1) * self.ts]

    @classmethod
    def from_rom(cls, rom_path: str, name: str = "/rommap/rommap_kyoto.bin") -> "RomMap":
        return cls(nitrofs.read_file(rom_path, name))

    def render(self, x0: int, y0: int, w: int, h: int) -> bytearray:
        out = bytearray(w * h)
        for r in range(h):
            y = y0 - self.oy + r
            row = (y % self.h) * self.w
            for c in range(w):
                x = x0 - self.ox + c
                if self.repeat or (0 <= x < self.w and 0 <= y < self.h):
                    out[r * w + c] = self.pixels[row + x % self.w]
                else:
                    out[r * w + c] = BACKGROUND
        return out


def encode_tile(pixels: bytearray, w: int, h: int, limit: int = TILE_BUFFER) -> bytes:
    """CCRLE-encode, dropping fine detail until the result fits the DS buffer."""
    data = ccrle.encode(pixels, w, h)
    min_run = 2
    while len(data) > limit:
        px = bytearray(pixels)
        i = 0
        while i < len(px):
            j = i
            while j < len(px) and px[j] == px[i]:
                j += 1
            if j - i < min_run and i:
                px[i:j] = bytes([px[i - 1]]) * (j - i)
            i = j
        data = ccrle.encode(px, w, h)
        min_run += 1
    return data


def load_drive(rom_path: str) -> list[tuple[int, int, int, int]]:
    """The cartridge's recorded demo drive: (lat, lon, heading_deg, speed) per sample (10 a second)."""
    blob = nitrofs.read_file(rom_path, "/rommap/RouteGuide_NaviStatus.bin")
    out = []
    for i in range(0, len(blob) - 43, 44):
        lat, lon, _, _, _, heading, speed = struct.unpack_from("<iiHHiIh", blob, i)
        out.append((lat, lon, heading, speed))
    return out
