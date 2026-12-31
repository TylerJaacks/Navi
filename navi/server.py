"""Run the navi emulator over Bluetooth (on the Pi) or TCP (for testing).

    python -m navi.server --bt                 # find the paired DS and connect
    python -m navi.server --bt AA:BB:CC:DD:EE:FF --channel 1
    python -m navi.server --tcp 5500           # wait for navi.fake_ds
    python -m navi.server --bt --rom game.nds  # real-looking map from the cartridge dump

The Bluetooth path needs Linux with BlueZ and has not been run against a real
cartridge yet.
"""
from __future__ import annotations

import argparse
import os
import re
import select
import socket
import subprocess
import sys
import time

from . import areas, audio, font, geo, maps, nitrofs, osm, planner
from .emulator import NaviEmulator

DS_NAME = "NDSinCAR"


def serve(sock: socket.socket, logfile, source=None, drive=None, start=None, trip=None,
          area_code=None, lookup=None, sound=None) -> None:
    """Pump one connection until it closes."""
    def log(line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        print(f"{stamp} {line}", flush=True)
        if logfile:
            logfile.write(f"{stamp} {line}\n")
            logfile.flush()

    emu = NaviEmulator(sock.sendall, log, source=source, drive=drive, trip=trip, areas=lookup,
                       sound=sound)
    if start:
        emu.state.lat, emu.state.lon = start
    if area_code:
        emu.state.area_code = area_code
    if trip is not None:
        trip.link = True

    log("link up")
    try:
        while True:
            ready, _, _ = select.select([sock], [], [], 0.02)
            if ready:
                data = sock.recv(4096)
                if not data:
                    break
                emu.feed(data)
            emu.tick()
    except OSError as exc:
        log(f"link error: {exc}")
    finally:
        sock.close()
        if trip is not None:
            trip.link = False
        log("link down")


def find_paired_ds() -> str | None:
    """Address of the paired device called NDSinCAR, via bluetoothctl."""
    for args in (["bluetoothctl", "devices", "Paired"], ["bluetoothctl", "paired-devices"]):
        try:
            out = subprocess.run(args, capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        for m in re.finditer(r"Device ([0-9A-F:]{17}) (.+)", out):
            if m.group(2).strip() == DS_NAME:
                return m.group(1)
    return None


def connect_bt(addr: str, channel: int | None) -> socket.socket | None:
    """The DS is the SPP server; try its RFCOMM channel(s)."""
    for ch in ([channel] if channel else range(1, 31)):
        s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        s.settimeout(4)
        try:
            s.connect((addr, ch))
            s.settimeout(None)
            print(f"connected to {addr} on RFCOMM channel {ch}", flush=True)
            return s
        except OSError:
            s.close()
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--bt", nargs="?", const="auto", metavar="ADDR")
    mode.add_argument("--tcp", type=int, metavar="PORT")
    ap.add_argument("--channel", type=int)
    ap.add_argument("--data", metavar="DIR", default="data",
                    help="folder for everything the emulator writes: the capture log, saved routes\n"
                         "and downloaded maps (default: data)")
    ap.add_argument("--log", metavar="FILE", help="capture log (default: DIR/capture.log; '' for none)")
    ap.add_argument("--once", action="store_true", help="exit after one connection")
    ap.add_argument("--rom", metavar="NDS", help="your Kuruma de DS ROM dump: serve its built-in "
                    "sample map and replay its recorded drive instead of the test pattern")
    ap.add_argument("--osm", metavar="CACHE", nargs="?", const="",
                    help="draw real maps from OpenStreetMap data (cached in DIR/mapcache, or CACHE)")
    ap.add_argument("--osm-fetch", action="store_true",
                    help="with --osm: download missing areas while running (sends the area to the Overpass server)")
    ap.add_argument("--gui", type=int, metavar="PORT", nargs="?", const=8600,
                    help="serve the trip planner page on http://127.0.0.1:PORT/ (default 8600)")
    ap.add_argument("--sound-player", metavar="COMMAND",
                    help="play the game's sound by piping it to this program as raw 16-bit mono "
                         "samples at 11000 Hz, e.g. \"aplay -q -f S16_LE -r 11000 -c 1\"")
    ap.add_argument("--sound-file", metavar="WAV", help="also write the game's sound to this WAV file")
    ap.add_argument("--area-code", type=int, metavar="JIS",
                    help="municipality code reported to the game, fixed. Default: looked up from the\n"
                         "car's position with --osm --osm-fetch, else 26107 (Kyoto Minami-ku) with --rom")
    ap.add_argument("--lat", type=float, help="vehicle latitude in degrees (until GPS is wired in)")
    ap.add_argument("--lon", type=float, help="vehicle longitude in degrees")
    args = ap.parse_args()
    os.makedirs(args.data, exist_ok=True)
    if args.log is None:
        args.log = os.path.join(args.data, "capture.log")
    if args.osm == "":
        args.osm = os.path.join(args.data, "mapcache")
    source = drive = None
    start = (geo.deg(args.lat), geo.deg(args.lon)) if args.lat is not None and args.lon is not None else None
    if args.rom:
        try:
            nitrofs.check_rom(args.rom)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        source, drive = maps.RomMap.from_rom(args.rom), maps.load_drive(args.rom)
        print(f"using sample map and {len(drive)} drive samples from the ROM", flush=True)
        # put one copy of the map around the recorded drive, so the seam is out of the way
        px = [geo.to_pixel(lat, lon) for lat, lon, _, _ in drive]
        xs, ys = [p[0] for p in px], [p[1] for p in px]
        source.repeat = False
        source.ox = min(xs) - max(0, source.w - (max(xs) - min(xs))) // 2
        source.oy = min(ys) - max(0, source.h - (max(ys) - min(ys))) // 2
        if start:
            drive = None
    if args.osm:
        source = osm.OsmMap(args.osm, allow_fetch=args.osm_fetch,
                            font=font.RomFont(args.rom) if args.rom else None)
        if drive and not start:
            source.prefetch(*geo.to_pixel(*drive[0][:2]))
        elif start:
            source.prefetch(*geo.to_pixel(*start))
        print(f"using OpenStreetMap data in {args.osm}" + (" (downloading as needed)" if args.osm_fetch else " (offline)"), flush=True)
    logfile = open(args.log, "a", encoding="utf-8") if args.log else None
    area_code = args.area_code or (26107 if args.rom and not args.osm else None)

    lookup = None           # the place name follows the car when we may ask where it is
    if args.rom and args.osm and args.osm_fetch and not args.area_code:
        lookup = areas.AreaLookup(args.rom, os.path.join(args.data, "areas.json"))

    sound = audio.Sound()   # the planner page can always listen; the rest is optional
    if args.sound_player:
        sound.play_with(args.sound_player)
    if args.sound_file:
        sound.record(args.sound_file)

    trip = None
    if args.gui:
        trip = planner.Trip()
        palette = planner.default_palette()
        if args.rom:
            pal = nitrofs.read_file(args.rom, "/rommap/map_lostchara_01.5bg")[0x1C:0x21C]
            palette = [((v & 31) << 3, ((v >> 5) & 31) << 3, ((v >> 10) & 31) << 3)
                       for v in (int.from_bytes(pal[i:i + 2], "little") for i in range(0, 512, 2))]
        view = source or maps.TestPattern()
        first = start or (drive[0][:2] if drive else (geo.deg(35.1709), geo.deg(136.8815)))
        tile = (getattr(view, "w", 1024), getattr(view, "h", 1024))
        origin = ((view.ox, view.oy) if hasattr(view, "ox")
                  else planner.map_window(first[0], first[1], *tile))
        trip.pos = tuple(float(v) for v in geo.to_pixel(*first))
        trip.load(os.path.join(args.data, "trip-osm.json" if args.osm else "trip.json"))
        if trip.points and hasattr(view, "prefetch_route"):
            view.prefetch_route(trip.points)
        planner.start(trip, view, palette, origin, tile, args.gui, bounded=not args.osm, sound=sound)
        print(f"trip planner: http://127.0.0.1:{args.gui}/", flush=True)

    if args.tcp:
        srv = socket.create_server(("127.0.0.1", args.tcp))
        print(f"waiting for a simulated DS on 127.0.0.1:{args.tcp}", flush=True)
        while True:
            conn, _ = srv.accept()
            serve(conn, logfile, source, drive, start, trip, area_code, lookup, sound)
            if args.once:
                return 0

    if not hasattr(socket, "AF_BLUETOOTH"):
        print("this Python has no Bluetooth socket support (needs Linux/BlueZ)", file=sys.stderr)
        return 2
    while True:
        addr = args.bt if args.bt != "auto" else find_paired_ds()
        if not addr:
            print(f"no paired device named {DS_NAME} yet; register the navi on the DS first", flush=True)
        else:
            sock = connect_bt(addr, args.channel)
            if sock:
                serve(sock, logfile, source, drive, start, trip, area_code, lookup, sound)
                if args.once:
                    return 0
        time.sleep(3)  # the DS only listens while it is on a connecting screen


if __name__ == "__main__":
    sys.exit(main())
