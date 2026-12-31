"""Read the memory of the game while it runs in melonDS (Windows only).

    python tools/game_memory.py          # print what the game currently knows from the navi

or from Python, started in the project folder:

    import sys; sys.path.insert(0, "tools")
    import game_memory
    m = game_memory.live()
    m.u32(0x020AE18C)

Needs rom/extracted/bin/arm9.bin (tools/extract_rom.py) to find the game's RAM inside
the melonDS process. Addresses are the game's own, as in PROTOCOL.md.
"""
import ctypes
import ctypes.wintypes as wt
import os
import struct
import subprocess

ARM9 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "rom", "extracted", "bin", "arm9.bin")

k32 = ctypes.WinDLL("kernel32", use_last_error=True)

class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("PartitionId", wt.WORD), ("RegionSize", ctypes.c_size_t),
                ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]

k32.OpenProcess.restype = wt.HANDLE
k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                  ctypes.POINTER(ctypes.c_size_t)]

def pid_of(name="melonDS.exe"):
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    try:
        return int(out.split(",")[1].strip('"'))
    except (IndexError, ValueError):
        raise RuntimeError(f"{name} is not running") from None

class DS:
    def __init__(self, arm9=ARM9, sig_off=0xAF5F4, check=None):
        self.h = k32.OpenProcess(0x0410, False, pid_of())      # QUERY_INFORMATION | VM_READ
        sig = open(arm9, "rb").read()[sig_off:sig_off + 48]
        self.base = None
        addr, mbi = 0, MBI()
        while k32.VirtualQueryEx(self.h, addr, ctypes.byref(mbi), ctypes.sizeof(mbi)):
            size = mbi.RegionSize
            if mbi.State == 0x1000 and mbi.Protect in (0x04, 0x02, 0x40, 0x20) and size >= 0x400000:
                data = self._raw(mbi.BaseAddress, min(size, 0x1000000))
                i = data.find(sig) if data else -1
                while i >= 0:                                   # the ROM image matches too; main RAM
                    base = mbi.BaseAddress + i - sig_off        # is the copy whose heap is in use
                    self.base = base
                    if check is None or check(self):
                        break
                    self.base = None
                    i = data.find(sig, i + 1)
                if self.base is not None:
                    break
            addr = (mbi.BaseAddress or 0) + size
        if self.base is None:
            raise RuntimeError("main RAM not found")

    def _raw(self, addr, n):
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.h, addr, buf, n, ctypes.byref(got)):
            return b""
        return buf.raw[:got.value]

    def read(self, addr, n):
        return self._raw(self.base + (addr - 0x2000000), n)

    def u32(self, addr, n=1):
        v = struct.unpack("<%dI" % n, self.read(addr, 4 * n))
        return v[0] if n == 1 else list(v)

    def s32(self, addr, n=1):
        v = struct.unpack("<%di" % n, self.read(addr, 4 * n))
        return v[0] if n == 1 else list(v)


def live():
    """Main RAM of the running game (the copy whose navi object pointer is set)."""
    def ok(m):
        try:
            return 0x2000000 <= m.u32(m.u32(0x20AE18C) + 20) < 0x2400000
        except Exception:
            return False
    return DS(check=ok)


def main() -> int:
    try:
        m = live()
    except (RuntimeError, OSError) as exc:
        print(f"cannot read the game: {exc}")
        return 1
    navi = m.u32(m.u32(0x20AE18C) + 20)                 # the game's navi object
    status = m.s32(navi + 3600, 18)                     # its copy of the periodic status
    speed, target = m.s32(navi + 27392, 2)
    print(f"navi object at {navi:#010x}")
    print(f"position (lat, lon in 1/256 arc-second): {status[0]}, {status[1]}")
    print(f"municipality code {status[3]}, heading {status[6]}, speed sent by the navi {status[7]}")
    print(f"speedometer {speed} km/h, easing towards {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
