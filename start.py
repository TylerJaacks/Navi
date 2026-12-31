"""Start the navi emulator and the game together.

    python start.py                  # real maps, planner page opened in your browser
    python start.py --sample-map     # the cartridge's built-in Kyoto map, no downloads
    python start.py --rom other.nds

Uses the ROM in rom/ and the melonDS built in melonDS/build.  Close the melonDS window
(or press Ctrl+C here) to stop both.  The emulator's output goes to data/server.log.
"""
from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
import time
import webbrowser

print = __import__("functools").partial(print, flush=True)   # show progress even when piped

HERE = os.path.dirname(os.path.abspath(__file__))
MSYS_BIN = r"C:\msys64\ucrt64\bin"      # where an MSYS2 build of melonDS finds its libraries


def find_rom() -> str | None:
    roms = sorted(glob.glob(os.path.join(HERE, "rom", "*.nds")))
    return roms[0] if roms else None


def find_melonds() -> str | None:
    for name in ("melonDS.exe", "melonDS", os.path.join("melonDS.app", "Contents", "MacOS", "melonDS")):
        path = os.path.join(HERE, "melonDS", "build", name)
        if os.path.isfile(path):
            return path
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rom", help="ROM dump to use (default: the .nds file in rom/)")
    ap.add_argument("--sample-map", action="store_true",
                    help="use the cartridge's built-in map instead of OpenStreetMap")
    ap.add_argument("--port", type=int, default=8600, help="planner page port (default 8600)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the planner page")
    args = ap.parse_args()

    rom = os.path.abspath(args.rom) if args.rom else find_rom()
    if not rom or not os.path.isfile(rom):
        print("No ROM found. Put your Kuruma de DS dump in rom/ or pass --rom.")
        return 1
    melonds = find_melonds()
    if not melonds:
        print("melonDS is not built. Run:\n"
              "    git submodule update --init\n"
              "    cd melonDS && cmake -B build -G Ninja && cmake --build build")
        return 1

    data = os.path.join(HERE, "data")
    os.makedirs(data, exist_ok=True)
    command = [sys.executable, "-m", "navi.server", "--tcp", "5500", "--rom", rom, "--gui", str(args.port)]
    if not args.sample_map:
        command += ["--osm", "--osm-fetch"]
    log = open(os.path.join(data, "server.log"), "w", encoding="utf-8")
    server = subprocess.Popen(command, cwd=HERE, stdout=log, stderr=subprocess.STDOUT)
    game = None
    try:
        time.sleep(1.5)
        if server.poll() is not None:
            print("The navi emulator stopped at once; see data/server.log "
                  "(is another one already running on port 5500?).")
            return 1
        page = f"http://127.0.0.1:{args.port}/"
        print(f"navi emulator running; planner at {page}")
        if not args.no_browser:
            webbrowser.open(page)

        env = dict(os.environ, MELONDS_BT_FLASH=os.path.join(data, "bt_flash.bin"))
        if os.name == "nt" and os.path.isdir(MSYS_BIN):
            env["PATH"] = MSYS_BIN + os.pathsep + env.get("PATH", "")
        game = subprocess.Popen([melonds, rom], cwd=HERE, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("melonDS started. Close its window, or press Ctrl+C here, to stop.")
        while game.poll() is None and server.poll() is None:
            time.sleep(0.5)
        if server.poll() is not None and game.poll() is None:
            print("The navi emulator stopped; see data/server.log.")
    except KeyboardInterrupt:
        pass
    finally:
        for proc in (game, server):
            if proc is not None and proc.poll() is None:
                proc.terminate()
        log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
