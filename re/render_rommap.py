"""Decode a ROM map (/rommap/*.bin, little-endian) to PNG to validate navi.ccrle."""
import struct, sys, zlib
sys.path.insert(0, '.')
from navi import ccrle
def png(path, w, h, rgb):
    raw = b''.join(b'\0' + rgb[y*w*3:(y+1)*w*3] for y in range(h))
    def ch(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b''))
def pal555(b):
    out = []
    for i in range(256):
        v, = struct.unpack_from('<H', b, i*2)
        out.append(bytes(((v & 31) << 3, ((v >> 5) & 31) << 3, ((v >> 10) & 31) << 3)))
    return out
src, palfile, paloff, dst = sys.argv[1], sys.argv[2], int(sys.argv[3], 0), sys.argv[4]
d = open(src, 'rb').read(); pal = pal555(open(palfile, 'rb').read()[paloff:])
w, h, ts = struct.unpack_from('<HHH', d, 0x14)
hdr, = struct.unpack_from('<I', d, 0x1C)
nx, ny = w // ts, h // ts
img = bytearray(w * h); used = set(); bad = 0
for t in range(nx * ny):
    off, = struct.unpack_from('<I', d, hdr + 4*t)
    nxt = struct.unpack_from('<I', d, hdr + 4*(t+1))[0] if t + 1 < nx*ny else len(d)
    px, n = ccrle.decode(d[off:], ts, ts)
    if n != nxt - off: bad += 1
    used.update(px)
    tx, ty = t % nx, t // nx
    for r in range(ts):
        img[(ty*ts + r)*w + tx*ts:(ty*ts + r)*w + tx*ts + ts] = px[r*ts:(r+1)*ts]
png(dst, w, h, b''.join(pal[i] for i in img))
print(w, h, ts, 'tiles', nx*ny, 'length mismatches', bad, 'colours', len(used), 'max', max(used), '255 used', 255 in used)
