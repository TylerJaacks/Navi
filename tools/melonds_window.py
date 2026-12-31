"""See and operate the melonDS window from a script (Windows only), for unattended tests.

    python tools/melonds_window.py shot out.png        # picture of the two DS screens
    python tools/melonds_window.py tap 128 300         # touch: x 0-255, y 192-383 (bottom screen)
    python tools/melonds_window.py key a               # a b x y l r start select up down left right

Coordinates are DS pixels with the two screens stacked: y 0-191 is the top screen and
y 192-383 the touch screen.  Keys use melonDS's default keyboard mapping.  The window does
not need to be in front; nothing is sent to any other program.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from navi import planner  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
user32.SetProcessDPIAware()
for fn in (user32.GetDC, user32.GetWindowDC):
    fn.restype = wt.HDC
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
gdi32.DeleteObject.argtypes = [wt.HANDLE]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]

KEYS = {"a": 0x58, "b": 0x5A, "x": 0x53, "y": 0x41, "l": 0x51, "r": 0x57,       # X Z S A Q W
        "start": 0x0D, "select": 0x10, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27}


def find_window() -> int:
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if "melonDS" in buf.value:
                found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    if not found:
        raise RuntimeError("no melonDS window")
    return found[0]


def capture(hwnd: int) -> tuple[int, int, bytes]:
    """Client area of the window as (width, height, RGB bytes)."""
    rect = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    wdc = user32.GetDC(hwnd)
    mdc = gdi32.CreateCompatibleDC(wdc)
    bmp = gdi32.CreateCompatibleBitmap(wdc, w, h)
    gdi32.SelectObject(mdc, bmp)
    user32.PrintWindow(hwnd, mdc, 1 | 2)            # client only, full content
    head = (ctypes.c_uint32 * 10)(40, w, (-h) & 0xFFFFFFFF, 1 | 32 << 16, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mdc, bmp, 0, h, buf, head, 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mdc)
    user32.ReleaseDC(hwnd, wdc)
    raw = buf.raw
    rgb = bytearray(w * h * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = raw[2::4], raw[1::4], raw[0::4]
    return w, h, bytes(rgb)


def screens(hwnd: int) -> tuple[int, int, int, int]:
    """Left, top, width, height of the DS picture (both screens) inside the client area."""
    rect = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    _, _, rgb = capture(hwnd)                       # the menu bar is a light strip at the top
    menu = 0
    while menu < h // 4 and min(rgb[(menu * w + w - 3) * 3:(menu * w + w - 3) * 3 + 3]) > 200:
        menu += 1
    ah = h - menu
    scale = min(w / 256, ah / 384)
    pw, ph = round(256 * scale), round(384 * scale)
    return (w - pw) // 2, menu + (ah - ph) // 2, pw, ph


def shot(path: str) -> None:
    hwnd = find_window()
    w, h, rgb = capture(hwnd)
    with open(path, "wb") as fh:
        fh.write(planner._png(w, h, rgb))
    print(f"{w}x{h} -> {path}; DS picture at {screens(hwnd)}")


def tap(x: int, y: int, hold: float = 0.15) -> None:
    hwnd = find_window()
    left, top, pw, ph = screens(hwnd)
    cx, cy = left + round((x + 0.5) * pw / 256), top + round((y + 0.5) * ph / 384)
    target = user32.FindWindowExW(hwnd, None, None, None) or hwnd
    pt = wt.POINT(cx, cy)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    user32.ScreenToClient(target, ctypes.byref(pt))
    lp = (pt.y << 16) | (pt.x & 0xFFFF)
    user32.PostMessageW(target, 0x0200, 0, lp)      # move
    user32.PostMessageW(target, 0x0201, 1, lp)      # left button down
    time.sleep(hold)
    user32.PostMessageW(target, 0x0202, 0, lp)      # up


def key(name: str, hold: float = 0.15) -> None:
    hwnd = find_window()
    vk = KEYS[name.lower()]
    user32.PostMessageW(hwnd, 0x0100, vk, 0)
    time.sleep(hold)
    user32.PostMessageW(hwnd, 0x0101, vk, 0xC0000001)


def main() -> int:
    a = sys.argv[1:]
    if len(a) == 2 and a[0] == "shot":
        shot(a[1])
    elif len(a) == 3 and a[0] == "tap":
        tap(int(a[1]), int(a[2]))
    elif len(a) == 2 and a[0] == "key":
        key(a[1])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        raise SystemExit(f"cannot reach melonDS: {exc}")
