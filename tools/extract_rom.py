"""Unpack the game's code and files from your own ROM dump, for reverse engineering.

    python tools/extract_rom.py rom/game.nds                 # code and the file list
    python tools/extract_rom.py rom/game.nds --files /rommap # also copy that folder out
    python tools/extract_rom.py rom/game.nds --files /       # ... or every file

Writes into rom/extracted/ (ignored by git; it is the game's copyrighted content):

    bin/arm9.bin, bin/arm7.bin        the two programs, as loaded
    bin/ovl9_NNN_ADDRESS.bin          ARM9 overlays, named by number and load address
    kuruma_arm9_ovl0.bin              ARM9 with overlay 0 placed after it: load this in a
                                      disassembler at 0x02000000 (ARM, little-endian)
    filelist.txt                      every file on the cartridge with its size
    fs/...                            files asked for with --files

The navi emulator does not need any of this; it reads the ROM directly (--rom).
"""
from __future__ import annotations

import argparse
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from navi import nitrofs  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DEFAULT_OUT = os.path.join(ROOT, "rom", "extracted")
TESTED_CRC32 = 0x70E0BE36     # the dump everything here was worked out from


def write(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("--files", metavar="PREFIX", action="append", default=[],
                    help="also extract files whose path starts with PREFIX (repeatable)")
    ap.add_argument("--out", default=DEFAULT_OUT, help="where to write (default: rom/extracted)")
    args = ap.parse_args()

    try:
        nitrofs.check_rom(args.rom)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    with open(args.rom, "rb") as fh:
        rom = fh.read()
    crc = zlib.crc32(rom)
    print(f"ROM CRC32 {crc:08X}" + ("" if crc == TESTED_CRC32 else
                                    f" (tested with {TESTED_CRC32:08X}; addresses in PROTOCOL.md may not match)"))

    a9_off, _, a9_addr, a9_size, a7_off, _, a7_addr, a7_size = struct.unpack_from("<8I", rom, 0x20)
    fat_off, = struct.unpack_from("<I", rom, 0x48)
    ovt_off, ovt_size = struct.unpack_from("<2I", rom, 0x50)
    arm9 = rom[a9_off:a9_off + a9_size]
    write(os.path.join(args.out, "bin", "arm9.bin"), arm9)
    write(os.path.join(args.out, "bin", "arm7.bin"), rom[a7_off:a7_off + a7_size])
    print(f"arm9 {a9_size:#x} bytes at {a9_addr:#010x}, arm7 {a7_size:#x} bytes at {a7_addr:#010x}")

    overlays = []
    for i in range(0, ovt_size, 32):
        num, addr, size, _bss, _, _, file_id, flags = struct.unpack_from("<8I", rom, ovt_off + i)
        start, end = struct.unpack_from("<2I", rom, fat_off + file_id * 8)
        if flags >> 24 & 1:
            print(f"overlay {num} is compressed; written as stored", file=sys.stderr)
        overlays.append((num, addr, rom[start:end]))
        write(os.path.join(args.out, "bin", f"ovl9_{num:03d}_{addr:08x}.bin"), rom[start:end])
    print(f"{len(overlays)} overlays")

    if overlays:                        # ARM9 plus overlay 0, the part that is always loaded
        _, addr, data = overlays[0]
        image = arm9.ljust(addr - a9_addr, b"\0") + data
        write(os.path.join(args.out, "kuruma_arm9_ovl0.bin"), image)
        print(f"combined image {len(image):#x} bytes, load at {a9_addr:#010x}")

    files = list(nitrofs.walk(rom))
    write(os.path.join(args.out, "filelist.txt"),
          "".join(f"{e - s:9d} {name}\n" for name, s, e in files).encode("utf-8"))
    copied = 0
    for name, s, e in files:
        if any(name.startswith(p) for p in args.files):
            write(os.path.join(args.out, "fs", *name.strip("/").split("/")), rom[s:e])
            copied += 1
    print(f"{len(files)} files listed" + (f", {copied} extracted" if args.files else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
