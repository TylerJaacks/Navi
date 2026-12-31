"""Navi-side protocol logic: turns DS requests into replies. Transport-agnostic.

Replies marked PLACEHOLDER are structurally valid but their contents are
guesses; see PROTOCOL.md section 5.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from . import geo, maps
from .mcl import (Decoder, Frame, rd_s8, rd_s16, rd_s32, reply, result_body,
                  s8, s16, s32, u16, u32)

PS_TEXT_MAX = 48  # the DS copies these into 48-byte buffers without a bounds check


@dataclass
class NaviState:
    lat: int = geo.deg(35.1709)     # 1/256 arc-second; default Nagoya station
    lon: int = geo.deg(136.8815)
    area_code: int = 23105          # JIS municipality code (prefecture*1000 + city); the DS
                                    # will not finish connecting while this is 0. Nagoya, Nakamura-ku.
    heading: int = 0                # degrees, 0..359
    speed: int = 0                  # as in the cartridge's recorded drive (km/h)
    prepared: dict = field(default_factory=dict)   # map index -> world pixel of its top-left
    probe: dict = field(default_factory=dict)      # status fields forced for experiments
    map_gen: int = 0        # route and map revision: the DS loads both again when this changes
    guiding: bool = False   # route guidance is on: the DS then asks for the route (rp)
    goal: tuple | None = None   # (lat, lon) of the route's end while guiding
    remaining: int = 0          # metres left to the goal; the DS draws its goal gauge from this
    fix: tuple | None = None    # (lat, lon) last reported to the DS; see NaviEmulator._report
    text1: bytes = b""      # two free-text fields carried by periodic status
    text2: bytes = b""
    initialized: bool = False
    counts: dict = field(default_factory=dict)


def location(a: int, b: int) -> bytes:
    return s32(a) + s32(b)


def periodic_status(st: NaviState) -> bytes:
    """MCLF_BODY_PERIODICSTATUS_NV (48 bytes) followed by two byte strings."""
    t1, t2 = st.text1[:PS_TEXT_MAX], st.text2[:PS_TEXT_MAX]
    lat, lon = st.fix if st.fix else (st.lat, st.lon)
    p = lambda name, default=0: int(st.probe.get(name, default))
    glat, glon = st.goal or (0, 0)          # no destination: zeros
    return (
        location(lat, lon)
        + u16(p("u16")) + u16(st.area_code) + s32(p("s32")) + u32(p("left", st.remaining))
        + s16(st.heading % 360) + s16(st.speed)   # the DS reads heading here; speed > 12 means "moving"
        + s8(p("b0")) + s8(p("b1")) + s8(p("b2", st.guiding)) + s8(p("b3"))
        + s16(p("s16")) + s16(st.map_gen)
        + location(p("lat2", glat), p("lon2", glon))
        + s32(len(t1)) + s32(len(t2))
        + t1 + t2
    )


class NaviEmulator:
    """Feed it bytes from the DS; it calls `send` with bytes for the DS."""

    # The cartridge's recorded drive is sampled 10 times a second, with the position
    # stepping about once a second.  The DS measures speed itself, in whole metres between
    # position changes, so a position that creeps a pixel at a time reads as half speed:
    # report it in steps of FIX_STEP pixels (at least FIX_MIN, at most FIX_MAX seconds apart;
    # the DS takes the car as stopped after 5 s without a change).
    PS_INTERVAL = 0.1
    FIX_STEP, FIX_MIN, FIX_MAX = 8, 0.9, 2.5
    DRIVE_RATE, DRIVE_SPEED = 10.0, 40      # recorded drive: samples a second, and its km/h
    PREPARE_HOLD = 3.0  # longest a prepare-map reply is held back for a map download

    def __init__(self, send: Callable[[bytes], None], log: Callable[[str], None] = print,
                 state: NaviState | None = None, source=None, drive=None, trip=None,
                 areas=None, sound=None) -> None:
        self._send, self._log = send, log
        self.state = state or NaviState()
        self.source = source or maps.TestPattern()
        self.drive, self._drive_pos = drive or [], 0     # optional recorded positions
        self.trip = trip                # optional planner.Trip: a route drawn in the web page
        self.sound = sound              # optional audio.Sound: plays what the DS streams
        self.areas = areas              # optional areas.AreaLookup: municipality under the car
        self._last_tick = time.monotonic()
        self._dec = Decoder()
        self._ps_seq = 0
        self._last_ps = 0.0
        self._last_fix = 0.0
        self._drive_frac = 0.0
        self._reloads = 0               # times the DS was asked to load its map again
        self._stale: list[tuple] = []   # areas sent to the DS before their map data arrived
        self._held: list[tuple[Frame, tuple, float]] = []   # prepare replies waiting for map data

    # -- wire ---------------------------------------------------------------
    def _tx(self, frame: Frame) -> None:
        raw = frame.encode()
        if frame.command == "ps" and frame.seq % 10:    # log one status in ten
            self._send(raw)
            return
        shown = frame.body[:64].hex() + ("..." if len(frame.body) > 64 else "")
        self._log(f"TX {frame.command} seq={frame.seq} len={len(frame.body)} {shown}")
        self._send(raw)

    def feed(self, data: bytes) -> None:
        for frame in self._dec.feed(data):
            self._log(f"RX {frame.command} seq={frame.seq} len={len(frame.body)} {frame.body.hex()}")
            self.state.counts[frame.command] = self.state.counts.get(frame.command, 0) + 1
            if self.trip is not None:
                self.trip.requests += 1
            body = self._handle(frame)
            if body is not None:
                self._tx(reply(frame, body))

    def tick(self, now: float | None = None) -> None:
        """Call regularly; sends the periodic status the DS watchdog needs."""
        now = time.monotonic() if now is None else now
        planned = None
        if self.trip is not None:           # the planned route moves the car in real time
            planned = self.trip.advance(now - self._last_tick)
            if planned:
                x, y, heading, speed = planned
                st = self.state
                st.lat, st.lon = geo.to_location(round(x), round(y))
                st.heading, st.speed = heading, speed
        self._last_tick = now
        for item in self._held[:]:          # answer a held prepare once its map data is in
            frame, area, deadline = item
            if now >= deadline or self.source.ready(*area):
                self._held.remove(item)
                self._tx(reply(frame, result_body(0)))
        if self._stale and all(self.source.ready(*area) for area in self._stale):
            self._stale.clear()             # what the DS drew blank can now be drawn properly
            self._reloads += 1
            self._log("map data arrived: asking the DS to load its map again")
        route = self.trip.guidance() if self.trip is not None else None
        st = self.state
        st.guiding = route is not None
        st.goal = geo.to_location(*map(round, route[1][-1])) if route else None
        st.remaining = round(route[2]) if route else 0
        st.map_gen = (self._reloads + (self.trip.revision if self.trip is not None else 0)) % 0x8000
        if self.state.initialized and now - self._last_ps >= self.PS_INTERVAL:
            self._last_ps = now
            if self.drive and not planned:   # replay the recorded drive at the planner's speed
                st = self.state
                rate = self.trip.speed / self.DRIVE_SPEED if self.trip is not None else 1.0
                self._drive_frac += self.DRIVE_RATE * self.PS_INTERVAL * rate
                step, self._drive_frac = int(self._drive_frac), self._drive_frac % 1
                self._drive_pos = (self._drive_pos + step) % len(self.drive)
                st.lat, st.lon, st.heading, speed = self.drive[self._drive_pos]
                st.speed = round(speed * rate)
            self._report(now)
            if self.trip is not None and getattr(self.trip, "probe", None) is not None:
                self.state.probe = self.trip.probe
            if self.areas is not None:
                code = self.areas.update(*geo.to_pixel(self.state.lat, self.state.lon))
                if code:
                    self.state.area_code = code
            if hasattr(self.source, "prefetch"):
                self.source.prefetch(*geo.to_pixel(self.state.lat, self.state.lon))
            if self.trip is not None and not planned:
                self.trip.report(*geo.to_pixel(self.state.lat, self.state.lon),
                                 self.state.heading, self.state.speed)
            self._ps_seq = (self._ps_seq + 1) & 0xFFFF
            self._tx(Frame("ps", self._ps_seq, periodic_status(self.state)))

    def _report(self, now: float) -> None:
        """Move the position the DS is told in steps it can measure speed from."""
        st = self.state
        if st.fix is None:
            st.fix, self._last_fix = (st.lat, st.lon), now
            return
        if (st.lat, st.lon) == st.fix:
            self._last_fix = max(self._last_fix, now - self.FIX_MIN)    # parked: step off promptly
            return
        (x0, y0), (x1, y1) = geo.to_pixel(*st.fix), geo.to_pixel(st.lat, st.lon)
        moved, waited = max(abs(x1 - x0), abs(y1 - y0)), now - self._last_fix
        if waited >= self.FIX_MIN and (moved >= self.FIX_STEP or waited >= self.FIX_MAX) \
                or moved > 100:                                         # a jump: follow at once
            st.fix, self._last_fix = (st.lat, st.lon), now

    # -- handlers -----------------------------------------------------------
    def _handle(self, f: Frame) -> bytes | None:
        c = f.command
        if c == "in":                       # DS only checks that a reply arrives
            self.state.initialized = True
            return result_body(0)
        if c == "fi":
            self.state.initialized = False
            return result_body(0)
        if c == "tp" and self.sound is not None and f.body[:1] == b"\x01":
            self.sound.start_stream()       # track 1 is the DS's own sound; each line starts afresh
        if c == "ts" and self.sound is not None and len(f.body) >= 8:
            self.sound.feed(f.body[8:8 + rd_s32(f.body, 4)])
            return result_body(0)
        if c == "ns":                       # PLACEHOLDER: result, value, data length, data
            return s8(0) + b"\0\0\0" + s32(0) + s32(0)
        if c == "gs":                       # PLACEHOLDER: entry count, data length, data
            return s8(0) + b"\0\0\0" + s32(0)
        if c == "rt" and len(f.body) >= 12:  # the game asking the navi to route somewhere
            lat, lon = rd_s32(f.body, 4), rd_s32(f.body, 8)
            self._log(f"the game asked for a route (kind {rd_s8(f.body, 0)}, {f.body[1]}) to "
                      f"{lat / geo.UNITS_PER_DEGREE:.5f}, {lon / geo.UNITS_PER_DEGREE:.5f}; not acted on")
            return result_body(0)           # PLACEHOLDER: the game takes only 1 as "route set"
        if c == "rp":                       # tour points: where the car is, then the route ahead
            route = self.trip.guidance() if self.trip is not None else None
            start, ahead = route[:2] if route else (geo.to_pixel(self.state.lat, self.state.lon), [])
            return (location(*geo.to_location(round(start[0]), round(start[1])))
                    + s16(0) + s16(len(ahead))
                    + b"".join(location(*geo.to_location(round(x), round(y))) + s32(0) for x, y in ahead))
        if c == "pm":                       # prepare map: index, kind, 2 pad, lat, lon
            idx, lat, lon = rd_s8(f.body, 0), rd_s32(f.body, 4), rd_s32(f.body, 8)
            x, y = geo.to_pixel(lat, lon)
            x0, y0 = x - geo.PREPARED_HALF, y - geo.PREPARED_HALF
            self.state.prepared[idx] = (x0, y0)
            if hasattr(self.source, "prefetch"):
                self.source.prefetch(x, y)
                area = (x0, y0, x0 + 2 * geo.PREPARED_HALF, y0 + 2 * geo.PREPARED_HALF)
                if not self.source.ready(*area):        # the DS waits ~4 s for this reply
                    self._held.append((f, area, time.monotonic() + self.PREPARE_HOLD))
                    return None
            return result_body(0)
        if c == "fm":                       # one strip
            return self._map_tile(f.body, 0)
        if c == "mm":                       # several strips: count, 3 pad, then 12 bytes each
            n = rd_s8(f.body, 0)
            return s8(n) + b"\0\0\0" + b"".join(self._map_tile(f.body, 4 + 12 * i) for i in range(n))
        if c == "ol":                       # PLACEHOLDER: overlay, header with no data
            return self._map_header(0, 0, 0, 0, 0, 0, 0)
        if c in ("ps", "pp"):               # navi-to-DS only; never answer
            return None
        return result_body(0)               # PLACEHOLDER for everything else

    # -- maps ---------------------------------------------------------------
    @staticmethod
    def _map_header(idx: int, wx: int, wy: int, x: int, y: int, w: int, h: int, length: int = 0) -> bytes:
        """MAP_NV: the DS only uses the length; the rest is filled in sensibly."""
        return (s8(0) + s8(idx) + b"\0\0"
                + location(*geo.to_location(wx, wy)) + location(*geo.to_location(wx + w, wy + h))
                + s16(x) + s16(y) + s16(w) + s16(h) + s32(length))

    def _map_tile(self, body: bytes, o: int) -> bytes:
        """Request entry: index, 3 pad, x, y, width, height (pixels inside the prepared map)."""
        idx = rd_s8(body, o)
        x, y, w, h = (rd_s16(body, o + 4 + 2 * i) for i in range(4))
        ox, oy = self.state.prepared.get(idx) or geo.to_pixel(self.state.lat, self.state.lon)
        if not (0 < w <= 1024 and 0 < h <= 1024 and w * h <= 0x4000):
            self._log(f"odd tile request {idx} {x},{y} {w}x{h}; sending nothing")
            return self._map_header(idx, ox + x, oy + y, x, y, 0, 0)
        area = (ox + x, oy + y, ox + x + w, oy + y + h)
        if hasattr(self.source, "ready") and not self.source.ready(*area) and len(self._stale) < 64:
            self._stale.append(area)
        data = maps.encode_tile(self.source.render(ox + x, oy + y, w, h), w, h)
        return self._map_header(idx, ox + x, oy + y, x, y, w, h, len(data)) + data
