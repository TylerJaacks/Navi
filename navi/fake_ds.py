"""Simulated DS for testing the emulator without a cartridge.

It applies the checks the real receiver at 0x020A7050 applies (start marker,
header CRC, known command code, a pending request with the same command and
sequence number) and then does what the game does with map data: prepare a
map, fetch strips two at a time, and decode them with the game's tile codec
into its 8 KiB buffers.

    python -m navi.fake_ds 5500 [--png out.png --rom game.nds]
"""
from __future__ import annotations

import argparse
import socket
import struct
import sys
import time
import zlib

from . import ccrle, geo, nitrofs
from .mcl import COMMANDS, Decoder, Frame, rd_s8, rd_s32, s8, s16, s32, u8

TILE_BUFFER = 0x2000
MAP_HEADER = 32
VIEW_W, VIEW_H = 512, 384


def tile_req(idx, x, y, w, h):
    return s8(idx) + b"\0\0\0" + s16(x) + s16(y) + s16(w) + s16(h)


class FakeDS:
    def __init__(self, port: int) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.dec, self.failures, self.ps_seen, self.seq = Decoder(), [], 0, 100
        self.last_ps = None

    def _unsolicited(self, f: Frame) -> None:
        if f.command == "ps":
            self.ps_seen += 1
            if len(f.body) < 48:
                self.failures.append("ps body shorter than 48 bytes")
                return
            n1, n2 = rd_s32(f.body, 40), rd_s32(f.body, 44)
            if n1 > 48 or n2 > 48 or len(f.body) != 48 + n1 + n2:
                self.failures.append(f"ps lengths inconsistent: {n1} {n2} {len(f.body)}")
            self.last_ps = f.body
        elif f.command != "pp":
            self.failures.append(f"unsolicited {f.command} seq={f.seq} would be dropped")

    def pump(self, seconds: float, want=None):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.sock.settimeout(max(0.01, deadline - time.monotonic()))
            try:
                data = self.sock.recv(65536)
            except socket.timeout:
                return None
            if not data:
                return None
            got = None
            for f in self.dec.feed(data):
                if f.command not in COMMANDS:
                    self.failures.append(f"unknown command {f.command!r}")
                elif want == (f.command, f.seq):
                    got = f
                else:
                    self._unsolicited(f)
            if got:
                return got
        return None

    def request(self, cmd: str, body: bytes = b"") -> bytes | None:
        self.seq += 1
        self.sock.sendall(b"\x55" + Frame(cmd, self.seq, body).encode())  # junk byte: tests resync
        f = self.pump(3, (cmd, self.seq))
        if f is None:
            self.failures.append(f"no reply to {cmd}")
            return None
        print(f"  {cmd} seq={self.seq} -> {len(f.body)} bytes")
        return f.body

    def decode_tile(self, body: bytes, o: int, w: int, h: int):
        """Returns (pixels, offset after this entry), as the game's handler walks the reply."""
        n = rd_s32(body, o + 28)
        data = body[o + MAP_HEADER:o + MAP_HEADER + n]
        if n > TILE_BUFFER:
            self.failures.append(f"tile of {n} bytes overflows the DS's {TILE_BUFFER}-byte buffer")
        if len(data) != n:
            self.failures.append("tile data shorter than its length field")
        px, used = ccrle.decode(data, w, h)
        if used > n or ccrle.UNSET in px:
            self.failures.append(f"tile {w}x{h} did not decode cleanly (used {used} of {n})")
        return px, o + MAP_HEADER + n


def write_png(path, w, h, idx, pal):
    rgb = b"".join(pal[i] for i in idx)
    raw = b"".join(b"\0" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))
    def ch(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))


def palette(rom):
    if rom:
        blob = nitrofs.read_file(rom, "/rommap/map_lostchara_01.5bg")[0x1C:0x21C]
        vals = struct.unpack("<256H", blob)
        return [bytes(((v & 31) << 3, ((v >> 5) & 31) << 3, ((v >> 10) & 31) << 3)) for v in vals]
    return [bytes(((i * 37) & 255, (i * 91) & 255, (i * 53) & 255)) for i in range(256)]


def run(port: int, png: str | None, rom: str | None) -> int:
    ds = FakeDS(port)
    ds.request("in", s8(1) + u8(1) + b"\0\0")
    for cmd in ("ns", "gs", "mh"):
        ds.request(cmd)

    # wait for a position, then prepare a map around it as the game does (16 px aligned)
    ds.pump(1.5)
    if ds.last_ps is None:
        ds.failures.append("no periodic status with a position")
        lat = lon = 0
    else:
        lat, lon = rd_s32(ds.last_ps, 0), rd_s32(ds.last_ps, 4)
    cx, cy = (v & ~15 for v in geo.to_pixel(lat, lon))
    plat, plon = geo.to_location(cx, cy)
    ds.request("pm", s8(0) + s8(0) + b"\0\0" + s32(plat) + s32(plon))

    # fill a 512x384 view from the middle of the 1024x1024 prepared map, two strips per request
    x0, y0 = 512 - VIEW_W // 2, 512 - VIEW_H // 2
    view = bytearray(VIEW_W * VIEW_H)
    rows = list(range(0, VIEW_H, 16))
    largest = 0
    for i in range(0, len(rows), 2):
        pair = rows[i:i + 2]
        body = ds.request("mm", s8(len(pair)) + b"\0\0\0"
                          + b"".join(tile_req(0, x0, y0 + r, VIEW_W, 16) for r in pair))
        if body is None:
            break
        if rd_s8(body, 0) != len(pair):
            ds.failures.append("mm reply count differs from the request")
            break
        o = 4
        for r in pair:
            largest = max(largest, rd_s32(body, o + 28))
            px, o = ds.decode_tile(body, o, VIEW_W, 16)
            view[r * VIEW_W:(r + 16) * VIEW_W] = px
    # one vertical strip through the single-fetch command must match what the rows gave
    body = ds.request("fm", tile_req(0, x0 + 96, y0, 16, VIEW_H))
    if body is not None:
        px, _ = ds.decode_tile(body, 0, 16, VIEW_H)
        if any(px[r * 16:(r + 1) * 16] != view[r * VIEW_W + 96:r * VIEW_W + 112] for r in range(VIEW_H)):
            ds.failures.append("column strip disagrees with row strips")
    print(f"  largest tile: {largest} bytes (DS buffer {TILE_BUFFER})")

    ds.request("rt", s8(0) + u8(0) + b"\0\0" + s32(-3) + s32(4))
    ds.pump(2.5)
    ds.request("fi")
    ds.sock.close()
    if png:
        write_png(png, VIEW_W, VIEW_H, view, palette(rom))
        print(f"  wrote {png}")
    if ds.ps_seen < 2:
        ds.failures.append(f"expected periodic status frames, saw {ds.ps_seen}")
    for msg in ds.failures:
        print("FAIL:", msg)
    print(f"periodic status frames: {ds.ps_seen}")
    print("simulated DS: " + ("FAILED" if ds.failures else "all checks passed"))
    return 1 if ds.failures else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("port", type=int, nargs="?", default=5500)
    ap.add_argument("--png", help="save the map the DS would show")
    ap.add_argument("--rom", help="ROM dump, for the real palette in --png")
    a = ap.parse_args()
    sys.exit(run(a.port, a.png, a.rom))
