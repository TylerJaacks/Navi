# Navi

A stand-in for the Toyota Smart Navi (NSZT-W62G) that the Nintendo DS game
*Kuruma de DS* (クルマでDS, 2008) talks to over Bluetooth. The game was sold to be
played in the car: the cartridge has its own Bluetooth chip, pairs with the car's
navigation unit, and shows your real position, speed and a live map on the DS.
Without that navi the game does nothing. This project plays the navi's part.

- `navi/` is the navi emulator, in plain Python with no dependencies. It speaks the
  game's serial protocol, serves map tiles in the game's format, and moves a virtual
  car along a route you draw in a browser.
- `melonDS/` is a fork of the melonDS emulator with the cartridge's Bluetooth chip added,
  so the game can be run and tested on a PC without the cartridge. It is a submodule.
- `PROTOCOL.md` is everything worked out about the link so far.
- `WIFI.md` is what the game does over Nintendo Wi-Fi Connection (travelling Miis,
  Nintendo Zone spots), as read from the ROM. None of it is implemented.

The goal is a real DS with the real cartridge pairing to a Raspberry Pi in a car, with
Android Auto or CarPlay as a later display. That part is not there yet; see Status.

**You need your own dump of the game.** No game code or data is in this repository,
and the `.gitignore` keeps ROMs and everything extracted from them out of it.

## Status

Works, in melonDS on a PC:

- Navi registration (pairing, service discovery, serial link) and the game's save.
- Driving mode: speedometer, the scrolling map, and the car following a planned route
  or the drive recorded on the cartridge.
- The place name on the top screen follows the car (with real maps), and the game reacts
  to it: a new guide greets you when you cross into another prefecture.
- Route guidance: a route drawn in the planner is given to the game as the navi's
  destination. The game shows its goal gauge and its guide announces sightseeing spots
  as you come up to them.
- The guide's voice: the sound the DS streams to the navi can be heard in the planner
  page, sent to a player program, or saved as a WAV file.
- Maps from the cartridge's built-in sample, or real ones from OpenStreetMap drawn in
  the game's palette and lettered with the cartridge's font.

Not done:

- Nothing has been run on a Raspberry Pi or against a real cartridge. `navi/pi_agent.py`
  and `navi.server --bt` were written before the real pairing flow was known (the DS
  connects to the navi, not the other way round) and need reworking.
- Music and sound effects. The game only names them (`S-MUSIC1.MAD` and so on); the
  files live on the real navi and are not on the cartridge.
- A destination chosen in the game (it asks the navi to route there), place search,
  favourites: answered with placeholders.
- Planner routes are straight lines between your waypoints, not along roads.
- The Android Auto / CarPlay display.

## Requirements

- Python 3.10 or newer. Nothing to install.
- Your own dump of *Kuruma de DS* (game code `UZCJ`). Put it in `rom/`, which git
  ignores; the examples below call it `rom/game.nds`.
- To run the game on a PC: a build of the melonDS fork in `melonDS/`.

## Quick check without the game running

    python navi/mcl.py                 # frame codec self-test
    python navi/ccrle.py               # map tile codec self-test
    python -m navi.server --tcp 5500 --once --rom rom/game.nds
    python -m navi.fake_ds 5500 --rom rom/game.nds --png view.png    # in a second terminal

`navi.fake_ds` is a simulated DS: it runs the same requests the game makes and writes
what the DS would draw to `view.png`. Leave out `--rom` for a test pattern.

## Build melonDS with the cartridge's Bluetooth chip

melonDS is a submodule in `melonDS/`: a fork with the Bluetooth changes on its
`Kuruma_de_DS` branch. Fetch it:

    git submodule update --init

Then build it as melonDS's own `BUILD.md` describes for your system, for example:

    cd melonDS
    cmake -B build -G Ninja
    cmake --build build

The fork adds `src/NDSCart/BTController.cpp`: the Bluetooth chip on the cartridge's
SPI bus, the 32 MiB save flash inside it, and a virtual navi that carries the game's
serial link to `navi.server` over TCP. `tools/kuruma-bt/bt_test.cpp` in the fork is a
small standalone test for it.

## Run the game against the navi emulator

The quick way, once melonDS is built and your ROM is in `rom/`:

    python start.py

It starts the navi emulator with real maps, opens the planner page and starts melonDS
with the game's save in `data/`. Closing the melonDS window stops both. On Windows
`start.bat` does the same with a double-click. `--sample-map` uses the cartridge's
built-in map instead, and `python start.py --help` lists the rest.

By hand, start the navi emulator first, then melonDS:

    python -m navi.server --tcp 5500 --rom rom/game.nds --gui 8600

    MELONDS_BT_FLASH=data/bt_flash.bin MELONDS_BT_LOG=data/bt_hci.log melonDS/build/melonDS rom/game.nds

That is a POSIX shell line; in PowerShell set the variables with `$env:NAME = "value"` first.

| Variable | Meaning |
|---|---|
| `MELONDS_BT_FLASH` | File that keeps the game's save. Without it the game formats its save on every start, which takes about four minutes. |
| `MELONDS_BT_LOG` | Optional log of every packet between game and chip. Grows quickly. |
| `MELONDS_BT_NAVI` | Where the navi emulator listens. Default `127.0.0.1:5500`. |

First run, in the game: let it format the save, then はじめに → カーナビとうろく to
register the navi (it finds `NSZT-W62G`), set up the car and home, and choose おでかけ
from the title menu to drive. If the navi emulator is restarted the game reconnects by
itself in under a minute.

## Where things are kept

Everything written while running goes in `data/`, which git ignores: the capture log
(`capture.log`), saved routes (`trip.json`, `trip-osm.json`), downloaded maps
(`mapcache/`), looked-up place codes (`areas.json`) and, if you point melonDS there as above, the game's save
(`bt_flash.bin`). Delete the folder to start clean; `--data DIR` puts it elsewhere.

## Trip planner

`--gui PORT` serves a page at `http://127.0.0.1:PORT/`. Click the map to drop
waypoints, set a speed and press Start: the emulator reports the car moving along that
line and the game follows it. "Demo drive" replays the drive recorded on the cartridge.
The route is remembered between runs.

While a route is set, the game is told the navi is guiding to its last point: the top
screen shows the goal gauge, and the guide talks about the game's sightseeing spots near
the route as the car approaches them. Tick "Play the game's sound here" to hear the
guide in the browser.

## Sound

The DS sends its guide's speech to the navi as it goes. Besides the planner page:

    python -m navi.server ... --sound-player "aplay -q -f S16_LE -r 11000 -c 1"
    python -m navi.server ... --sound-file data/sound.wav

`--sound-player` pipes raw samples (16-bit, mono, 11000 Hz) into any program that plays
them, which is how a Raspberry Pi would feed the car's speakers. The player has not been
tried on a Pi; the WAV file and the browser stream have been checked for format and
length, not by ear.

## Real maps

    python -m navi.server --tcp 5500 --rom rom/game.nds --osm --osm-fetch --gui 8600

`--osm` draws the map from OpenStreetMap data instead of the cartridge's sample,
anywhere in the world. With `--osm-fetch`, missing areas (about 4 km squares) are
downloaded from the public Overpass server as the car or the planner view reaches
them, and kept in `data/mapcache`; without it only cached areas are drawn. Drawing a route
downloads the areas along it in advance.

The planner then scrolls freely. Its "Go to" box takes `lat, lon` or a place name
(names are looked up with OpenStreetMap's Nominatim service), and "Put the car at the
map centre" moves the car there.

With `--rom`, names are lettered on the map in the cartridge's own font: districts,
stations, parks, schools, temples and the like.

With `--osm-fetch` the emulator also asks the Overpass server which prefecture, city and
ward the car is in (once per ~250 m square, remembered in `data/areas.json`) and reports
the matching code from the game's own list, so the top screen names the right place.
`--area-code` fixes it instead.

Both services are free and shared: the emulator spaces its requests out, so a large new
area fills in slowly. Map data (c) OpenStreetMap contributors, ODbL.

## Reverse engineering

    python tools/extract_rom.py rom/game.nds

unpacks the game into `rom/extracted/` (ignored by git): its programs and overlays in
`bin/`, the image to load in a disassembler (`kuruma_arm9_ovl0.bin`, ARM little-endian at
`0x02000000`; the addresses in `PROTOCOL.md` refer to it) and the list of the
cartridge's files. Add `--files /rommap` (or `/` for everything) to copy files out too.
The script prints the dump's CRC32; everything here was worked out from `70E0BE36`.

| Tool | Use |
|---|---|
| `tools/extract_rom.py` | Unpack code and files from the ROM |
| `tools/hci_log.py` | Read a melonDS Bluetooth packet log without the save traffic |
| `tools/game_memory.py` | Read the running game's memory in melonDS (Windows only) |
| `tools/view_font.py` | Print glyphs from the cartridge's fonts |
| `tools/render_rom_map.py` | Draw the cartridge's sample map to a PNG; checks the tile codec |
| `tools/melonds_window.py` | Screenshot the melonDS window, tap its touch screen, press buttons (Windows only) |

## Layout

| Path | What |
|---|---|
| `start.py`, `start.bat` | Start the navi emulator and the game together |
| `PROTOCOL.md` | The link, message by message, with addresses in the game's code |
| `WIFI.md` | The game's Wi-Fi Connection side: servers, calls, Nintendo Zone data |
| `navi/server.py` | Entry point: runs the emulator over TCP (or Bluetooth, untested) |
| `navi/emulator.py` | Navi behaviour: request in, reply out, periodic status |
| `navi/mcl.py` | Frame encoder and decoder |
| `navi/ccrle.py` | The game's map tile codec |
| `navi/maps.py`, `navi/geo.py` | Built-in map sources and the game's coordinate maths |
| `navi/osm.py` | OpenStreetMap map source |
| `navi/font.py` | Reads the cartridge's kanji fonts |
| `navi/areas.py` | Which municipality the car is in, as the game's place-name code |
| `navi/audio.py` | Decodes the sound the DS streams to the navi |
| `navi/planner.py` | Trip planner page and the virtual car |
| `navi/nitrofs.py` | Reads files out of a ROM dump |
| `navi/fake_ds.py` | Simulated DS for testing |
| `navi/pi_agent.py` | Makes a Pi discoverable as a car navi (untested) |
| `melonDS/` | The melonDS fork with the cartridge's Bluetooth chip, as a submodule |
| `tools/` | Reverse-engineering helpers, listed above |
| `rom/` | Your ROM dump goes here; `rom/extracted/` is what `extract_rom.py` writes |
| `data/` | Everything written while running |

## Licence

GPL-3.0, see `LICENSE`. melonDS is GPL-3.0 as well. *Kuruma de DS* is the property of
its owners; this project is not affiliated with Nintendo or Toyota.
