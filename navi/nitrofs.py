"""List / extract files from the NitroFS of an .nds ROM.  usage: nitrofs.py ROM [prefix [outdir]]"""
import struct, sys, os
def walk(rom):
    fnt_off, fnt_size, fat_off, fat_size = struct.unpack_from('<4I', rom, 0x40)
    def rd_dir(did, path):
        sub_off, first_id, _ = struct.unpack_from('<IHH', rom, fnt_off + (did & 0xFFF) * 8)
        p = fnt_off + sub_off; fid = first_id
        while True:
            t = rom[p]; p += 1
            if t == 0: break
            n = t & 0x7F
            name = rom[p:p+n].decode('shift_jis', 'replace'); p += n
            if t & 0x80:
                sid, = struct.unpack_from('<H', rom, p); p += 2
                yield from rd_dir(sid, path + name + '/')
            else:
                s, e = struct.unpack_from('<II', rom, fat_off + fid * 8)
                yield path + name, s, e; fid += 1
    yield from rd_dir(0xF000, '/')
GAME_CODE = b'UZCJ'         # Kuruma de DS (Japan)


def check_rom(rom_path):
    """Raise ValueError with a plain message unless this is a Kuruma de DS dump."""
    try:
        with open(rom_path, 'rb') as fh:
            head = fh.read(0x200)
    except OSError as exc:
        raise ValueError(f'cannot read the ROM: {exc}') from None
    if len(head) < 0x200 or head[12:16] != GAME_CODE:
        found = head[12:16].decode('ascii', 'replace') if len(head) >= 16 else 'nothing'
        raise ValueError(f'{rom_path} is not a Kuruma de DS (Japan) dump: '
                         f'game code is {found!r}, expected {GAME_CODE.decode()!r}')


def read_file(rom_path, name):
    rom = open(rom_path, 'rb').read()
    for n, s, e in walk(rom):
        if n == name:
            return rom[s:e]
    raise FileNotFoundError(name)


if __name__ == '__main__':
    rom = open(sys.argv[1], 'rb').read()
    prefix = sys.argv[2] if len(sys.argv) > 2 else '/'
    out = sys.argv[3] if len(sys.argv) > 3 else None
    for name, s, e in walk(rom):
        if name.startswith(prefix):
            print(f'{e-s:9d} {name}')
            if out:
                dst = os.path.join(out, name.lstrip('/')); os.makedirs(os.path.dirname(dst), exist_ok=True)
                open(dst, 'wb').write(rom[s:e])
