"""Which municipality the car is in, as the JIS code the game shows a place name for.

The game has its own table of names by code (/message/Japanese/AreaName.bin, labels in
/debug/AreaName_label.txt).  OpenStreetMap knows which prefecture, city and ward contain
a point but not their codes, so the names are matched against the game's table.

Asking costs one small request to the Overpass server each time the car has moved a few
hundred metres; answers are remembered in a file.
"""
from __future__ import annotations

import json
import os
import re
import struct
import threading
import time
import urllib.parse
import urllib.request

from . import geo, nitrofs

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
QUERY = '[out:json][timeout:25];is_in({lat:.6f},{lon:.6f})->.a;area.a["boundary"="administrative"];out tags;'
GRID = 128                  # world pixels (~250 m): one lookup per square
MARKUP = re.compile(r"@R\([^)]*\)|@[A-Z]")


def _label_id(label: str) -> int:
    """Message id of a label: the game's string hash, h = h * 137 + character."""
    h = 0
    for c in label.encode("ascii"):
        h = (h * 137 + c) & 0xFFFFFFFF
    return h


def game_names(rom_path: str) -> dict[int, str]:
    """JIS code -> name as the game writes it, without the reading marks."""
    labels = nitrofs.read_file(rom_path, "/debug/AreaName_label.txt").decode("ascii", "replace").split()
    text = nitrofs.read_file(rom_path, "/message/Japanese/AreaName.bin")
    count, = struct.unpack_from("<I", text, 20)
    where = dict(struct.unpack_from("<II", text, 0x18 + 8 * i) for i in range(count))
    out = {}
    for label in labels:
        label = label.split(",")[0]
        m = re.fullmatch(r"AREA_NAME_(\d+)", label)
        off = where.get(_label_id(label))
        if not m or off is None:
            continue
        n, = struct.unpack_from("<H", text, off + 0x24)
        name = text[off + 0x26:off + 0x26 + n].split(b"\0")[0].decode("cp932", "replace")
        out[int(m.group(1))] = MARKUP.sub("", name)
    return out


def match(names: dict[int, str], prefecture: int, parts: list[str]) -> int | None:
    """Find the code in a prefecture whose name is some run of the place's parts joined up."""
    local = {name: code for code, name in names.items() if code // 1000 == prefecture}
    for size in range(len(parts), 0, -1):               # most specific first
        for i in range(len(parts) - size, -1, -1):
            code = local.get("".join(parts[i:i + size]))
            if code:
                return code
    return None


class AreaLookup:
    def __init__(self, rom_path: str, cache_path: str | None = None, log=lambda s: print(s, flush=True)) -> None:
        self.names = game_names(rom_path)
        self.log = log
        self.code: int | None = None                    # latest answer; None until one arrives
        self._cache_path = cache_path
        self._cache: dict[str, int] = {}
        self._lock = threading.Lock()
        self._busy = False
        self._retry_at = 0.0
        if cache_path and os.path.exists(cache_path):
            try:
                with open(cache_path, encoding="utf-8") as fh:
                    self._cache = {k: int(v) for k, v in json.load(fh).items()}
            except (OSError, ValueError):
                pass

    def update(self, x: int, y: int) -> int | None:
        """Call with the car's world pixel; returns the code to report, if known."""
        key = f"{x // GRID},{y // GRID}"
        with self._lock:
            if key in self._cache:
                self.code = self._cache[key] or self.code
            elif not self._busy and time.monotonic() >= self._retry_at:
                self._busy = True
                threading.Thread(target=self._ask, args=(key, x, y), daemon=True).start()
            return self.code

    def _ask(self, key: str, x: int, y: int) -> None:
        lat, lon = geo.to_location(x, y)
        try:
            query = QUERY.format(lat=lat / geo.UNITS_PER_DEGREE, lon=lon / geo.UNITS_PER_DEGREE)
            req = urllib.request.Request(OVERPASS_URL, data=urllib.parse.urlencode({"data": query}).encode(),
                                         headers={"User-Agent": "kuruma-navi-bridge/0.1"})
            with urllib.request.urlopen(req, timeout=40) as resp:
                found = json.load(resp).get("elements", [])
            code = self._resolve(found)
            with self._lock:
                self._cache[key] = code or 0            # 0: asked, nothing the game knows
                if code:
                    if code != self.code:
                        self.log(f"now in {self.names.get(code, '?')} ({code})")
                    self.code = code
                self._save()
        except Exception as exc:                        # never let a lookup stop the navi
            self.log(f"place lookup failed ({exc})")
            self._retry_at = time.monotonic() + 30
        finally:
            self._busy = False

    def _resolve(self, elements: list) -> int | None:
        prefecture, parts = None, []
        for el in sorted(elements, key=lambda e: int(e.get("tags", {}).get("admin_level", "99") or 99)
                         if str(e.get("tags", {}).get("admin_level", "")).isdigit() else 99):
            tags = el.get("tags", {})
            level = tags.get("admin_level", "")
            iso = tags.get("ISO3166-2", "")
            if level == "4" and iso.startswith("JP-") and iso[3:].isdigit():
                prefecture = int(iso[3:])
            elif level in ("5", "6", "7", "8") and tags.get("name"):
                parts.append(tags["name"])
        if prefecture is None or not parts:
            return None
        return match(self.names, prefecture, parts)

    def _save(self) -> None:
        if self._cache_path:
            try:
                with open(self._cache_path, "w", encoding="utf-8") as fh:
                    json.dump(self._cache, fh)
            except OSError:
                pass
