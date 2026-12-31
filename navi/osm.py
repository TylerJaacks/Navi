"""Real maps: OpenStreetMap data drawn in the game's palette and scale.

Data is kept as Overpass JSON files in a cache folder, one per ~4 km cell.
Rendering is offline and pure Python.  Downloading is opt-in:

    python -m navi.osm fetch 35.1709 136.8815 --radius-km 3     # at home, in advance
    python -m navi.server --tcp 5500 --osm                      # offline, cache only
    python -m navi.server --tcp 5500 --osm --osm-fetch          # also download on the go

The cache is data/mapcache unless another folder is given.

Downloading sends the area you ask for to the Overpass server.
Map data (c) OpenStreetMap contributors, ODbL.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.parse
import urllib.request

from . import geo

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
CELL = 2048                  # world pixels per data cell (~4 km); one download each
CHUNK = 256                  # world pixels per rendered chunk
MAX_CHUNKS = 400
DATA_VERSION = "b"           # part of the cache file name; change when QUERY changes
QUEUE_MAX = 60               # downloads waiting, at most

# palette indices, matched to the cartridge's own sample map
BACKGROUND, GREEN, WATER = 4, 17, 21
STREET, AVENUE = 6, 5                    # thin brown streets, wider yellow roads
MID_FILL, MID_EDGE = 11, 12              # main roads: lavender
MAJOR_FILL, MAJOR_EDGE = 13, 14          # expressways: blue
RAIL_A, RAIL_B = 15, 16

# highway class -> (edge colour, edge width, fill colour, fill width), widths in pixels
ROADS = {
    "motorway": (MAJOR_EDGE, 8, MAJOR_FILL, 6), "trunk": (MAJOR_EDGE, 7, MAJOR_FILL, 5),
    "primary": (MID_EDGE, 6, MID_FILL, 4), "secondary": (MID_EDGE, 5, MID_FILL, 3),
    "tertiary": (STREET, 4, AVENUE, 2),
    "unclassified": (None, 0, STREET, 1.5), "residential": (None, 0, STREET, 1.5),
    "living_street": (None, 0, STREET, 1), "pedestrian": (None, 0, STREET, 1),
    "service": (None, 0, STREET, 1),
}
GREEN_TAGS = {("leisure", "park"), ("leisure", "garden"), ("leisure", "pitch"), ("natural", "wood"),
              ("landuse", "forest"), ("landuse", "grass"), ("landuse", "meadow"),
              ("landuse", "recreation_ground"), ("landuse", "cemetery")}
WATERWAYS = {"river": 6, "canal": 4, "stream": 2}
RAILWAYS = {"rail", "light_rail", "subway", "tram", "monorail"}

QUERY = """[out:json][timeout:60];
(
  way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|pedestrian|service)(_link)?$"]({b});
  way["railway"~"^(rail|light_rail|subway|tram|monorail)$"]({b});
  way["waterway"~"^(river|canal|stream)$"]({b});
  way["natural"~"^(water|wood)$"]({b});
  relation["natural"="water"]({b});
  way["leisure"~"^(park|garden|pitch)$"]({b});
  relation["leisure"="park"]({b});
  way["landuse"~"^(forest|grass|meadow|recreation_ground|cemetery)$"]({b});
  node["place"~"^(city|town|village|suburb|quarter|neighbourhood)$"]["name"]({b});
  node["railway"="station"]["name"]({b});
  nwr["amenity"~"^(school|university|college|hospital|townhall|post_office|place_of_worship)$"]["name"]({b});
  nwr["tourism"~"^(attraction|museum|zoo|theme_park)$"]["name"]({b});
);
out geom;"""

# layers, drawn in this order
L_GREEN, L_WATER, L_STREET, L_RAIL, L_MID_EDGE, L_MID, L_MAJOR_EDGE, L_MAJOR, L_LABEL = range(9)

TEXT, HALO = 1, BACKGROUND
LABEL_MAX = 12               # characters
# what gets a name on the map, most important first; the icon is a character drawn before it
PLACE_RANK = {"city": 0, "town": 0, "village": 1, "suburb": 1, "quarter": 2, "neighbourhood": 4}
AMENITY = {"hospital": (3, ""), "university": (3, ""), "college": (3, ""), "townhall": (3, ""),
           "school": (6, "\u6587"), "place_of_worship": (7, ""), "post_office": (8, "\u3012")}


def px(lat: float, lon: float) -> tuple[float, float]:
    """Degrees -> world pixel (same maths as geo.to_pixel, without rounding)."""
    return lon * geo.UNITS_PER_DEGREE / 20, geo.Y_ORIGIN - lat * geo.UNITS_PER_DEGREE * 2 / 33


def degrees(x: float, y: float) -> tuple[float, float]:
    return (geo.Y_ORIGIN - y) * 33 / 2 / geo.UNITS_PER_DEGREE, x * 20 / geo.UNITS_PER_DEGREE


def cell_bbox(cx: int, cy: int) -> tuple[float, float, float, float]:
    """south, west, north, east of a data cell."""
    north, west = degrees(cx * CELL, cy * CELL)
    south, east = degrees((cx + 1) * CELL, (cy + 1) * CELL)
    return south, west, north, east


# -- rasteriser ----------------------------------------------------------------
def fill(buf: bytearray, ox: float, oy: float, rings, colour: int) -> None:
    """Even-odd scanline fill of rings (lists of world-pixel points) into a CHUNK x CHUNK buffer."""
    rows: dict[int, list[float]] = {}
    for ring in rings:
        x0, y0 = ring[-1]
        for x1, y1 in ring:
            if y0 != y1:
                ya, yb = (y0, y1) if y0 < y1 else (y1, y0)
                r0 = max(0, math.ceil(ya - oy - 0.5))
                r1 = min(CHUNK - 1, math.ceil(yb - oy - 0.5) - 1)
                if r0 <= r1:
                    slope = (x1 - x0) / (y1 - y0)
                    for r in range(r0, r1 + 1):
                        rows.setdefault(r, []).append(x0 + (r + 0.5 + oy - y0) * slope - ox)
            x0, y0 = x1, y1
    for r, xs in rows.items():
        xs.sort()
        base = r * CHUNK
        for i in range(0, len(xs) - 1, 2):
            a = max(0, math.ceil(xs[i] - 0.5))
            b = min(CHUNK, math.ceil(xs[i + 1] - 0.5))
            if a < b:
                buf[base + a:base + b] = bytes([colour]) * (b - a)


def stroke(buf: bytearray, ox: float, oy: float, pts, width: float, colour: int, dash: int = 0) -> None:
    """Thick polyline: one quad per segment, extended by half the width to cover joins."""
    hw = width / 2
    lo, hi = -hw - 1, CHUNK + hw + 1
    n = 0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        n += 1
        if dash and (n // dash) & 1:
            continue
        if (max(x0, x1) - ox < lo or min(x0, x1) - ox > hi
                or max(y0, y1) - oy < lo or min(y0, y1) - oy > hi):
            continue
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length == 0:
            continue
        dx, dy = dx / length * hw, dy / length * hw
        fill(buf, ox, oy, [[(x0 - dx - dy, y0 - dy + dx), (x1 + dx - dy, y1 + dy + dx),
                            (x1 + dx + dy, y1 + dy - dx), (x0 - dx + dy, y0 - dy - dx)]], colour)


# -- map source ----------------------------------------------------------------
class OsmMap:
    """Map source for the emulator (render / ready / prefetch)."""

    def __init__(self, cache_dir: str, allow_fetch: bool = False,
                 log=lambda s: print(s, flush=True), font=None) -> None:
        self.cache_dir, self.allow_fetch, self.log = cache_dir, allow_fetch, log
        self.font = font                                    # font.RomFont, or None for no names
        self._placed: dict[tuple[int, int], list] = {}      # chunk -> label boxes already taken
        self._named: dict[str, list] = {}                   # text -> where it already stands
        os.makedirs(cache_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._cells: dict[tuple[int, int], str] = {}        # "loaded" | "missing" | "queued"
        self._seen: set = set()
        self._index: dict[tuple[int, int], list] = {}       # chunk -> features
        self._chunks: dict[tuple[int, int], bytearray] = {}
        self._queue: list[tuple[int, int]] = []
        self._retry_at: dict[tuple[int, int], float] = {}
        self._worker: threading.Thread | None = None
        self.version = 0            # goes up whenever new map data arrives

    # data ---------------------------------------------------------------------
    def _path(self, cell) -> str:
        return os.path.join(self.cache_dir, f"osm{CELL}{DATA_VERSION}_{cell[0]}_{cell[1]}.json")

    def _ensure(self, cell, urgent: bool = False) -> str:
        """Load a cell from disk if it is there; queue a download if allowed.

        Urgent cells (around the car, along the route) jump the queue; cells only being
        looked at in the planner wait behind them and the oldest are dropped past QUEUE_MAX.
        """
        state = self._cells.get(cell)
        if state == "queued" and urgent and cell in self._queue:
            self._queue.remove(cell)
            self._queue.insert(0, cell)
        if state == "loaded" or state == "queued":
            return state
        if os.path.exists(self._path(cell)):
            try:
                with open(self._path(cell), encoding="utf-8") as fh:
                    self._add(prepare(json.load(fh)))
                self._cells[cell] = "loaded"
                return "loaded"
            except (OSError, ValueError) as exc:
                self.log(f"map cell {cell}: unreadable cache file ({exc})")
        if self.allow_fetch and time.monotonic() >= self._retry_at.get(cell, 0):
            self._cells[cell] = "queued"
            if urgent:
                self._queue.insert(0, cell)
            else:
                self._queue.append(cell)
            while len(self._queue) > QUEUE_MAX:
                self._cells.pop(self._queue.pop(), None)
            if not (self._worker and self._worker.is_alive()):
                self._worker = threading.Thread(target=self._fetch_loop, daemon=True)
                self._worker.start()
            return "queued"
        self._cells[cell] = "missing"
        return "missing"

    def _fetch_loop(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    return
                cell = self._queue.pop(0)
            try:
                data = download(cell)
                tmp = self._path(cell) + ".part"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
                os.replace(tmp, self._path(cell))
                ready = prepare(data)               # the slow part, done without the lock
                with self._lock:
                    self._add(ready)
                    self._cells[cell] = "loaded"
                    self.version += 1
                self.log(f"map cell {cell}: downloaded {len(data.get('elements', []))} features")
            except Exception as exc:                # network trouble must never stop the navi
                busy = getattr(exc, "code", None) in (429, 504)
                with self._lock:
                    if busy:                        # server asked us to slow down: same cell again
                        self._queue.insert(0, cell)
                    else:
                        self._cells[cell] = "missing"
                        self._retry_at[cell] = time.monotonic() + 60
                self.log(f"map cell {cell}: download failed ({exc})" + (", waiting" if busy else ""))
                if busy:
                    time.sleep(20)
            time.sleep(3)                           # be polite to the public server

    def _label(self, rank: int, x: float, y: float, text: str):
        """A label feature for `text` centred on a point, or None if it has no room."""
        made = self.font.text(text)
        if made is None:
            return None
        w, rows = made
        h = len(rows)
        x0, y0 = round(x - w / 2), round(y - h / 2)
        box = (x0 - 3, y0 - 3, x0 + w + 3, y0 + h + 3)
        if any(abs(px - x) < 400 and abs(py - y) < 400 for px, py in self._named.get(text, ())):
            return None                                     # the same name again close by
        chunks = [(cx, cy) for cy in range(box[1] // CHUNK, box[3] // CHUNK + 1)
                  for cx in range(box[0] // CHUNK, box[2] // CHUNK + 1)]
        for c in chunks:
            for b in self._placed.get(c, ()):
                if box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3]:
                    return None
        for c in chunks:
            self._placed.setdefault(c, []).append(box)
        self._named.setdefault(text, []).append((x, y))
        halo = [0] * (h + 2)                                # the text grown by a pixel all round
        for i, m in enumerate(rows):
            wide = m | m << 1 | m << 2
            for j in (i, i + 1, i + 2):
                halo[j] |= wide
        return (L_LABEL, "label", (x0, y0, w, rows, halo), TEXT, 0, (x0 - 1, y0 - 1, x0 + w + 1, y0 + h + 1))

    def _add(self, ready: list) -> None:
        touched = set()
        wanted = []
        for key, feats, label in ready:
            if key in self._seen:
                continue
            self._seen.add(key)
            if label and self.font:
                wanted.append(label)
            for feat in feats:
                x0, y0, x1, y1 = feat[-1]
                for cy in range(int(y0 // CHUNK), int(y1 // CHUNK) + 1):
                    for cx in range(int(x0 // CHUNK), int(x1 // CHUNK) + 1):
                        self._index.setdefault((cx, cy), []).append(feat)
                        touched.add((cx, cy))
        for rank, x, y, text in sorted(wanted):
            feat = self._label(rank, x, y, text)
            if feat:
                x0, y0, x1, y1 = feat[-1]
                for cy in range(int(y0 // CHUNK), int(y1 // CHUNK) + 1):
                    for cx in range(int(x0 // CHUNK), int(x1 // CHUNK) + 1):
                        self._index.setdefault((cx, cy), []).append(feat)
                        touched.add((cx, cy))
        for c in touched:
            self._chunks.pop(c, None)

    # emulator interface -------------------------------------------------------
    def prefetch(self, x: int, y: int, reach: int = 1200) -> None:
        """Make sure the data within `reach` pixels of a world pixel is loaded or on its way."""
        cx, cy = x // CELL, y // CELL
        cells = {((x + dx) // CELL, (y + dy) // CELL) for dx in (-reach, 0, reach) for dy in (-reach, 0, reach)}
        order = sorted(cells, key=lambda c: abs(c[0] - cx) + abs(c[1] - cy))
        with self._lock:
            for c in reversed(order):               # each jumps the queue: nearest ends up first
                self._ensure(c, urgent=True)

    def prefetch_route(self, points) -> None:
        """Queue the cells a planned route passes through, in driving order."""
        cells = []
        for (x0, y0), (x1, y1) in zip(points, points[1:] or points):
            n = int(max(abs(x1 - x0), abs(y1 - y0)) // (CELL // 2)) + 1
            for i in range(n + 1):
                c = (int(x0 + (x1 - x0) * i / n) // CELL, int(y0 + (y1 - y0) * i / n) // CELL)
                if c not in cells:
                    cells.append(c)
        with self._lock:
            for c in reversed(cells[:QUEUE_MAX]):
                self._ensure(c, urgent=True)

    def pending(self) -> int:
        with self._lock:
            return len(self._queue)

    def ready(self, x0: int, y0: int, x1: int, y1: int) -> bool:
        """False while a download for this area is still in flight."""
        with self._lock:
            return all(self._ensure((cx, cy)) != "queued"
                       for cx in range(x0 // CELL, (x1 - 1) // CELL + 1)
                       for cy in range(y0 // CELL, (y1 - 1) // CELL + 1))

    def _chunk(self, key) -> bytearray:
        buf = self._chunks.get(key)
        if buf is None:
            self._ensure((key[0] * CHUNK // CELL, key[1] * CHUNK // CELL))
            buf = bytearray([BACKGROUND]) * (CHUNK * CHUNK)
            ox, oy = key[0] * CHUNK, key[1] * CHUNK
            for layer, kind, geom, colour, width, _ in sorted(self._index.get(key, ()), key=lambda f: f[0]):
                if kind == "label":
                    x0, y0, w, rows, halo = geom
                    for mask, top, left, ink in ((halo, y0 - 1, x0 - 1, HALO), (rows, y0, x0, TEXT)):
                        for i, m in enumerate(mask):
                            r = top + i - oy
                            if 0 <= r < CHUNK and m:
                                c = left - ox
                                while m:
                                    if m & 1 and 0 <= c < CHUNK:
                                        buf[r * CHUNK + c] = ink
                                    m >>= 1
                                    c += 1
                elif kind == "area":
                    fill(buf, ox, oy, geom, colour)
                elif layer == L_RAIL:
                    stroke(buf, ox, oy, geom, width, RAIL_B, 0)
                    stroke(buf, ox, oy, geom, width, RAIL_A, 2)
                else:
                    stroke(buf, ox, oy, geom, width, colour)
            if len(self._chunks) >= MAX_CHUNKS:
                self._chunks.pop(next(iter(self._chunks)))
            self._chunks[key] = buf
        return buf

    def render(self, x0: int, y0: int, w: int, h: int) -> bytearray:
        out = bytearray(w * h)
        with self._lock:
            for r in range(h):
                y = y0 + r
                x = x0
                while x < x0 + w:
                    buf = self._chunk((x // CHUNK, y // CHUNK))
                    lx = x % CHUNK
                    n = min(CHUNK - lx, x0 + w - x)
                    src = (y % CHUNK) * CHUNK + lx
                    out[r * w + x - x0:r * w + x - x0 + n] = buf[src:src + n]
                    x += n
        return out


def prepare(data: dict) -> list:
    """Overpass reply -> [(element key, drawable features)]."""
    return [((el.get("type"), el.get("id")), list(features(el)), label_of(el))
            for el in data.get("elements", [])]


def label_of(el: dict):
    """(rank, x, y, text) if this element should have its name on the map."""
    tags = el.get("tags") or {}
    name = tags.get("name")
    if not name:
        return None
    icon = ""
    if tags.get("railway") == "station":
        rank = 0
        if not name.endswith("\u99c5") and any("\u3040" <= c <= "\u9fff" for c in name):
            name += "\u99c5"
    elif tags.get("place") in PLACE_RANK:
        rank = PLACE_RANK[tags["place"]]
    elif tags.get("amenity") in AMENITY:
        rank, icon = AMENITY[tags["amenity"]]
        if tags["amenity"] == "place_of_worship" and tags.get("religion") == "buddhist":
            icon = "\u534d"
    elif tags.get("tourism") in ("attraction", "museum", "zoo", "theme_park"):
        rank = 3
    elif tags.get("leisure") == "park":
        rank = 5
    else:
        return None
    if len(name) > LABEL_MAX:
        return None
    if "lat" in el:
        lat, lon = el["lat"], el["lon"]
    elif el.get("bounds"):
        b = el["bounds"]
        lat, lon = (b["minlat"] + b["maxlat"]) / 2, (b["minlon"] + b["maxlon"]) / 2
    else:
        return None
    x, y = px(lat, lon)
    return rank, x, y, icon + name


def features(el: dict):
    """Turn one Overpass element into drawable features: (layer, kind, geometry, colour, width, bbox)."""
    tags = el.get("tags") or {}
    if el.get("type") == "relation":
        lines = [[px(p["lat"], p["lon"]) for p in m["geometry"]]
                 for m in el.get("members", []) if m.get("type") == "way" and m.get("geometry")]
    else:
        lines = [[px(p["lat"], p["lon"]) for p in el.get("geometry") or []]]
    lines = [ln for ln in lines if len(ln) >= 2]
    if not lines:
        return
    xs = [p[0] for ln in lines for p in ln]
    ys = [p[1] for ln in lines for p in ln]

    def feat(layer, kind, geom, colour, width=0):
        m = width / 2 + 1
        return (layer, kind, geom, colour, width, (min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m))

    if tags.get("natural") == "water":
        yield feat(L_WATER, "area", lines, WATER)
    elif any((k, v) in GREEN_TAGS for k, v in tags.items()):
        yield feat(L_GREEN, "area", lines, GREEN)
    elif tags.get("waterway") in WATERWAYS and tags.get("tunnel") in (None, "no"):
        yield feat(L_WATER, "line", lines[0], WATER, WATERWAYS[tags["waterway"]])
    elif tags.get("railway") in RAILWAYS:
        if tags.get("tunnel") in (None, "no") and "service" not in tags:   # no sidings or yards
            yield feat(L_RAIL, "line", lines[0], RAIL_A, 2)
    elif "highway" in tags:
        style = ROADS.get(tags["highway"].removesuffix("_link"))
        if style:
            edge, edge_w, colour, width = style
            if edge is None:
                yield feat(L_STREET, "line", lines[0], colour, width)
            else:
                major = edge != STREET and tags["highway"].startswith(("motorway", "trunk"))
                yield feat(L_MAJOR_EDGE if major else L_MID_EDGE, "line", lines[0], edge, edge_w)
                yield feat(L_MAJOR if major else L_MID, "line", lines[0], colour, width)


def download(cell) -> dict:
    s, w, n, e = cell_bbox(*cell)
    query = QUERY.format(b=f"{s:.6f},{w:.6f},{n:.6f},{e:.6f}")
    req = urllib.request.Request(OVERPASS_URL, data=urllib.parse.urlencode({"data": query}).encode(),
                                 headers={"User-Agent": "kuruma-navi-bridge/0.1"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.load(resp)


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download map data around a point into the cache")
    f.add_argument("lat", type=float)
    f.add_argument("lon", type=float)
    f.add_argument("--radius-km", type=float, default=3.0)
    f.add_argument("--cache", default=os.path.join("data", "mapcache"))
    a = ap.parse_args()
    os.makedirs(a.cache, exist_ok=True)
    x, y = px(a.lat, a.lon)
    r = a.radius_km * 500                      # about 2 m per pixel
    cells = [(cx, cy) for cx in range(int((x - r) // CELL), int((x + r) // CELL) + 1)
             for cy in range(int((y - r) // CELL), int((y + r) // CELL) + 1)]
    for i, cell in enumerate(cells, 1):
        path = os.path.join(a.cache, f"osm{CELL}{DATA_VERSION}_{cell[0]}_{cell[1]}.json")
        if os.path.exists(path):
            print(f"[{i}/{len(cells)}] {cell} already cached")
            continue
        data = download(cell)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        print(f"[{i}/{len(cells)}] {cell}: {len(data.get('elements', []))} features")
        time.sleep(2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
