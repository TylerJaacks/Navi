"""Reference codec for the Kuruma de DS <-> navi "MCL" frames. See PROTOCOL.md.

Run this file directly to execute the self-test.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

HEADER_LEN = 16
MAX_BODY = 0x100000

COMMANDS = [
    "in", "fi", "ps", "ns", "sm", "gs", "pm", "fm", "mm", "ol", "ar", "cs",
    "ca", "ls", "os", "py", "ts", "tp", "rt", "rp", "dc", "pi", "pl", "pd",
    "as", "ad", "ai", "sv", "dl", "pp", "pc", "mh",
]


def crc16(data: bytes, crc: int = 0) -> int:
    """CRC-16/XMODEM: poly 0x1021, init 0, MSB first (matches 0x020A5688)."""
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


# Sign-magnitude, big-endian scalars -----------------------------------------

def _sm_enc(value: int, bits: int) -> int:
    limit = (1 << (bits - 1)) - 1
    mag = min(abs(value), limit)
    return mag | (1 << (bits - 1)) if value < 0 else mag


def _sm_dec(raw: int, bits: int) -> int:
    mag = raw & ((1 << (bits - 1)) - 1)
    return -mag if raw >> (bits - 1) else mag


def s8(v: int) -> bytes: return bytes([_sm_enc(v, 8)])
def s16(v: int) -> bytes: return struct.pack(">H", _sm_enc(v, 16))
def s32(v: int) -> bytes: return struct.pack(">I", _sm_enc(v, 32))
def u8(v: int) -> bytes: return bytes([v & 0xFF])
def u16(v: int) -> bytes: return struct.pack(">H", v & 0xFFFF)
def u32(v: int) -> bytes: return struct.pack(">I", v & 0xFFFFFFFF)


def rd_s8(b: bytes, o: int) -> int: return _sm_dec(b[o], 8)
def rd_s16(b: bytes, o: int) -> int: return _sm_dec(struct.unpack_from(">H", b, o)[0], 16)
def rd_s32(b: bytes, o: int) -> int: return _sm_dec(struct.unpack_from(">I", b, o)[0], 32)
def rd_u16(b: bytes, o: int) -> int: return struct.unpack_from(">H", b, o)[0]
def rd_u32(b: bytes, o: int) -> int: return struct.unpack_from(">I", b, o)[0]


# Frames ---------------------------------------------------------------------

@dataclass
class Frame:
    command: str
    seq: int
    body: bytes = b""

    def encode(self) -> bytes:
        if len(self.command) != 2:
            raise ValueError("command code must be two characters")
        if len(self.body) > 0xFFFF:
            raise ValueError("body too long for the 16-bit length field")
        head = (
            b"\x01" + self.command.encode("ascii") + b"nn\x04"
            + u16(self.seq) + b"\x01\x01" + u16(len(self.body)) + s16(0)
        )
        return head + u16(crc16(head)) + self.body


class Decoder:
    """Incremental parser; mirrors the DS receiver (resync on 0x01, CRC check)."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self._buf += data
        frames: list[Frame] = []
        while True:
            while self._buf and self._buf[0] != 0x01:
                del self._buf[0]
            if len(self._buf) < HEADER_LEN:
                return frames
            head = bytes(self._buf[:HEADER_LEN])
            length = rd_u16(head, 10)
            if crc16(head[:14]) != rd_u16(head, 14) or length > MAX_BODY:
                del self._buf[0]  # not a real header; keep scanning
                continue
            if len(self._buf) < HEADER_LEN + length:
                return frames
            body = bytes(self._buf[HEADER_LEN:HEADER_LEN + length])
            del self._buf[:HEADER_LEN + length]
            frames.append(Frame(head[1:3].decode("latin1"), rd_u16(head, 6), body))


def reply(request: Frame, body: bytes = b"") -> Frame:
    """A reply echoes the request's command code and sequence number."""
    return Frame(request.command, request.seq, body)


def result_body(code: int = 0) -> bytes:
    """MCLF_BODY_RESULT_NV: s8 result + 3 pad."""
    return s8(code) + b"\x00\x00\x00"


def _selftest() -> None:
    assert crc16(b"123456789") == 0x31C3  # standard XMODEM check value
    assert s8(-5) == b"\x85" and rd_s8(b"\x85", 0) == -5
    assert s16(-1) == b"\x80\x01" and rd_s16(b"\x80\x01", 0) == -1
    assert s32(1000) == b"\x00\x00\x03\xe8"
    assert s8(200) == b"\x7f" and s8(-200) == b"\xff"  # clamps like the DS

    init = Frame("in", 7, s8(1) + u8(2) + b"\x00\x00")
    raw = init.encode()
    assert len(raw) == 20 and raw[:6] == b"\x01innn\x04" and raw[6:8] == b"\x00\x07"
    assert raw[8:14] == b"\x01\x01\x00\x04\x00\x00"

    dec = Decoder()
    # garbage, a frame split across reads, a corrupted frame, then a good one
    bad = bytearray(Frame("ns", 8).encode()); bad[14] ^= 0xFF
    out = dec.feed(b"\xaa\x01\x02" + raw[:9])
    assert out == []
    out = dec.feed(raw[9:] + bytes(bad) + reply(init, result_body(0)).encode())
    assert [f.command for f in out] == ["in", "in"], out
    assert out[0] == init and out[1].seq == 7 and out[1].body == b"\x00\x00\x00\x00"
    assert len(COMMANDS) == 32 and len(set(COMMANDS)) == 32
    print("mcl self-test OK")


if __name__ == "__main__":
    _selftest()
