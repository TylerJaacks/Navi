"""CCRLE ("CCRLEncoding", ExtractionImage_CI8) - the map tile codec of Kuruma de DS.

Reverse engineered from the decoder at ARM9 0x020C45A0.  8-bit palette indices,
MSB-first bitstream.  The output starts filled with 0xFF ("unset"), so index
255 cannot be used as a real colour.

    stream  := length(=1)  run*
    run     := colour:8  flag:1  [marks]  length
    length  := (n-1 ones) 0  value:n        -> value + 2**n - 1   (n >= 1)
    marks   := repeated steps, each moving one row down from the run start:
               10 same column | 11 column+1 | 01 column-1
               0011 column+2 | 0010 column-2 | 000 end
               every step paints one pixel in the current colour.

A run paints `length` pixels left to right (wrapping over rows).  A pixel that
was already painted by an earlier run's marks is kept and *becomes the current
colour* for the rest of the run - that is how vertical edges are shared.
Decoding stops when width*height pixels are done.
"""

UNSET = 0xFF


class _Bits:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def bit(self):
        byte = self.data[self.pos >> 3] if (self.pos >> 3) < len(self.data) else 0
        b = (byte >> (7 - (self.pos & 7))) & 1
        self.pos += 1
        return b

    def bits(self, n):
        v = 0
        for _ in range(n):
            v = (v << 1) | self.bit()
        return v

    def length(self):
        n = 1
        while self.bit():
            n += 1
        return self.bits(n) + (1 << n) - 1


def decode(data, width, height, color_bits=8):
    """Return (pixels: bytearray of width*height, bytes consumed)."""
    total = width * height
    out = bytearray([UNSET]) * total
    br = _Bits(data)
    if br.length() != 1:
        raise ValueError("bad CCRLE stream (cache length != 1)")
    p = 0
    while p < total:
        colour = br.bits(color_bits)
        if br.bit():                       # vertical marks
            q = p
            while True:
                q += width
                if br.bit():
                    if br.bit():
                        q += 1
                elif br.bit():
                    q -= 1
                else:
                    if not br.bit():
                        break
                    q += 2 if br.bit() else -2
                if 0 <= q < total:
                    out[q] = colour
        run = br.length()
        while run and p < total:
            if out[p] == UNSET:
                out[p] = colour
            else:
                colour = out[p]
            p += 1
            run -= 1
    return out, (br.pos + 7) >> 3


class _Writer:
    def __init__(self):
        self.buf, self.acc, self.n = bytearray(), 0, 0

    def bits(self, v, n):
        for i in range(n - 1, -1, -1):
            self.acc = (self.acc << 1) | ((v >> i) & 1)
            self.n += 1
            if self.n == 8:
                self.buf.append(self.acc)
                self.acc = self.n = 0

    def length(self, v):
        n = (v + 1).bit_length() - 1
        self.bits((1 << (n - 1)) - 1, n - 1) if n > 1 else None
        self.bits(0, 1)
        self.bits(v + 1 - (1 << n), n)

    def done(self):
        if self.n:
            self.buf.append(self.acc << (8 - self.n))
        return bytes(self.buf)


def encode(pixels, width, height):
    """Encode palette indices with plain horizontal runs (no vertical marks).

    Index 255 is reserved by the format and is replaced by 254.
    """
    total = width * height
    if len(pixels) != total:
        raise ValueError("pixel count does not match width*height")
    w = _Writer()
    w.length(1)
    p = 0
    while p < total:
        c = pixels[p]
        q = p + 1
        while q < total and pixels[q] == c:
            q += 1
        w.bits(254 if c == UNSET else c, 8)
        w.bits(0, 1)
        w.length(q - p)
        p = q
    return w.done()


def _selftest():
    import random
    rnd = random.Random(1)
    for wd, ht in ((16, 16), (512, 16), (16, 512), (7, 3)):
        px = bytearray()
        while len(px) < wd * ht:
            px += bytes([rnd.randrange(255)]) * rnd.randrange(1, 40)
        px = px[:wd * ht]
        enc = encode(px, wd, ht)
        dec, used = decode(enc, wd, ht)
        assert dec == px and used == len(enc), (wd, ht)
    print("ccrle self-test OK")


if __name__ == "__main__":
    _selftest()
