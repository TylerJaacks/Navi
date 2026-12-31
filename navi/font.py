"""The cartridge's own kanji fonts (/font/font_WWHHd.bin), used to letter the map.

Each file is 7330 glyphs of W x H pixels, 4 bits a pixel (coverage 0..7), low nibble
first, rows top to bottom.  Glyphs follow Shift-JIS order with the gaps closed up:
0x8140-0x83D6, 0x8740-0x875D, 0x889F-0xEAA4, 0xED40-0xEEFC.
"""
from __future__ import annotations

from . import nitrofs

RANGES = ((0x8140, 0x83D6), (0x8740, 0x875D), (0x889F, 0xEAA4), (0xED40, 0xEEFC))
GLYPHS = 7330


def _linear(code: int) -> int:
    """Position of a Shift-JIS double-byte code counting only valid lead/trail bytes."""
    lead, trail = code >> 8, code & 0xFF
    lead -= 0x81 if lead < 0xA0 else 0xC1
    trail -= 0x40 if trail < 0x7F else 0x41
    return lead * 188 + trail


def glyph_index(ch: str) -> int | None:
    if " " <= ch <= "~":                        # ASCII -> its full-width form
        ch = "\u3000" if ch == " " else chr(ord(ch) + 0xFEE0)
    try:
        raw = ch.encode("cp932")
    except UnicodeEncodeError:
        return None
    if len(raw) != 2 or not (0x40 <= raw[1] <= 0xFC and raw[1] != 0x7F):
        return None
    code, base = raw[0] << 8 | raw[1], 0
    for lo, hi in RANGES:
        if lo <= code <= hi:
            return base + _linear(code) - _linear(lo)
        base += _linear(hi) - _linear(lo) + 1
    return None


class RomFont:
    def __init__(self, rom_path: str, size: int = 10, threshold: int = 3) -> None:
        self.size, self.threshold = size, threshold
        self.data = nitrofs.read_file(rom_path, f"/font/font_{size:02d}{size:02d}d.bin")
        self.record = size * size // 2
        if len(self.data) != GLYPHS * self.record:
            raise ValueError("unexpected font file size")
        self._cache: dict[str, list[int] | None] = {}

    def glyph(self, ch: str) -> list[int] | None:
        """Rows of the glyph as bit masks (bit 0 = leftmost pixel); None if the font lacks it."""
        if ch not in self._cache:
            i, rows = glyph_index(ch), None
            if i is not None:
                g, n, rows = self.data[i * self.record:(i + 1) * self.record], self.size, []
                for y in range(n):
                    m = 0
                    for x in range(n):
                        k = y * n + x
                        if (g[k >> 1] >> (4 * (k & 1))) & 15 >= self.threshold:
                            m |= 1 << x
                    rows.append(m)
            self._cache[ch] = rows
        return self._cache[ch]

    def text(self, s: str) -> tuple[int, list[int]] | None:
        """(width, row masks) for a line of text, glyphs trimmed to their ink; None if unprintable."""
        width, rows = 0, [0] * self.size
        for ch in s:
            g = self.glyph(ch)
            if g is None:
                return None
            ink = 0
            for m in g:
                ink |= m
            if not ink:                         # a space
                width += self.size // 2
                continue
            left = (ink & -ink).bit_length() - 1
            for y, m in enumerate(g):
                rows[y] |= (m >> left) << width
            width += ink.bit_length() - left + 1
        return (width - 1, rows) if width > 1 else None
