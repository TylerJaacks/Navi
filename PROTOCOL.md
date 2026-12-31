# Kuruma de DS ⇄ navi link: protocol notes

Derived by static analysis of `Kuruma de DS (Japan).nds` (game code `UZCJ`).
Nothing here has been confirmed against real hardware yet. Items marked
**(unverified)** are inferences rather than things read directly from code.

## 1. Bluetooth layer

The cartridge carries a Bluetooth controller; the DS runs a Broadcom host stack
(overlay 0: GKI / USERIAL / RFCOMM / SDP) with a thin serial-port wrapper.
Over the air it is ordinary Bluetooth Classic.

| Item | Value | Where |
|---|---|---|
| DS device name | `NDSinCAR` | `0x02127F88`, set at stack start-up |
| Profile | Serial Port Profile (RFCOMM) | overlay 0 |
| SPP service name registered by the DS | `RX` | `0x02128110` |
| Legacy PIN | `0000`, answered automatically | `0x0214BA54` case 2 |
| Secure Simple Pairing | IO capability 3 (no input/no output), auth req 2 → "just works" | `0x0214B274` |
| Inquiry filter | class-of-device must have bits `0x200408` set (audio service, audio/video major, hands-free minor) | `0x02127F7B`, mask `0x02127F7E` |

Roles:

1. **Registration** (overlay 6 / 11): the DS runs an inquiry and lists only
   devices passing the class-of-device filter. The user picks one, the DS bonds
   with it and stores its address and name in the save file.
2. **Session**: the DS opens an SPP *server* channel and waits. The wrapper's
   client-connect path exists but its mode flag is never set, so **the navi
   connects to the DS**, not the other way round.
3. The DS checks that the saved navi is still in its bonded list before
   listening.

Consequence for a stand-in navi: it must (a) advertise a class of device with
`0x200408` set so the DS will list it, (b) be discoverable during
registration, (c) accept pairing, (d) open an RFCOMM connection to the DS's
SPP service (UUID `0x1101`).

## 2. Frame format ("MCL")

All integers are **big-endian**. Signed integers are **sign-magnitude**
(top bit = sign), not two's complement. Bodies use natural C alignment
(padding bytes are zero).

Header, 16 bytes, identical in both directions:

| Off | Type | Value |
|---|---|---|
| 0 | s8 | `0x01` start marker (receiver resyncs on it) |
| 1–2 | 2 × s8 | command code, two ASCII letters |
| 3–4 | 2 × s8 | `'n' 'n'` (`0x6E 0x6E`) |
| 5 | s8 | `4` |
| 6 | u16 | sequence number |
| 8 | u8 | `1` |
| 9 | u8 | `1` |
| 10 | u16 | body length in bytes |
| 12 | s16 | `0` |
| 14 | u16 | CRC-16/XMODEM (poly `0x1021`, init 0) over bytes 0–13 |

The body follows immediately and is not covered by the CRC. The receiver
rejects bodies over `0x100000` bytes.

A reply carries the **same command code and sequence number** as the request;
the DS looks up the pending request by that pair. Frames with no matching
request go to a separate unsolicited path (periodic status).

Values the DS puts in bytes 3–5, 8, 9 and 12 when sending are listed above;
whether it validates them on receive is **(unverified)** — echo them.

## 3. Command codes

| # | Code | Name | Request body (DS → navi) |
|---|---|---|---|
| 0 | `in` | SY_Initialize | s8, u8, 2 pad (4 bytes) |
| 1 | `fi` | SY_Finalize | none |
| 2 | `ps` | periodic status | navi → DS, unsolicited |
| 3 | `ns` | ST_GetNaviStatus | none **(unverified)** |
| 4 | `sm` | ? | |
| 5 | `gs` | MP_GetScaleList | none **(unverified)** |
| 6 | `pm` | MP_PrepareMap | s8 map index (0 or 1), s8 (always 0), 2 pad, Location of the centre (12) |
| 7 | `fm` | MP_FetchMap | s8 map index, 3 pad, Position x,y, s16 width, s16 height (12) |
| 8 | `mm` | MP_FetchMapMulti | s8 count, 3 pad, then *count* × the 12-byte `fm` body |
| 9 | `ol` | MP_GetOverlay | s8, 3 pad, Position, s16, s16 (12) |
| 10 | `ar` | MP_GetAreaInformation | Location (8) |
| 11 | `cs` | SD_ChangeSoundSetting | 4 × s8 |
| 12 | `ca` | SD_ChangeAmpSetting | 3 × s8, pad |
| 13 | `ls` | SD_LoadSound / LoadSoundLongName | 24 / variable |
| 14 | `os` | SD_OperationSound | s8, s8, 2 pad, s32 (8) |
| 15 | `py` | SD_PlaySound | 3 × s8, pad, s32 (8) |
| 16 | `ts` | SD_TxStream | s8, 3 pad, s32, then stream data |
| 17 | `tp` | SD_SetTrackProp | 9 × s8, 3 pad, s32, s32 (20) |
| 18 | `rt` | RM_Route | s8, u8, 2 pad, Location (12) |
| 19 | `rp` | RM_GetTourPoint | none; reply is the route, see "Route guidance" under Findings |
| 20 | `dc` | ? | |
| 21 | `pi` | PS_PoiSearch | s32 + variable |
| 22 | `pl` | PS_PoiGetList | s16, s16 (4) |
| 23 | `pd` | PS_PoiGetDetail | s32, s32, s8 + variable |
| 24 | `as` | PS_ArdSrch | s8, s8, 2 pad, s32, s32 (12) |
| 25 | `ad` | PS_ArdGetDtl | s32, s32 + variable |
| 26 | `ai` | PS_ArdGetIcon | u16, u16 + variable |
| 27 | `sv` | MP_SaveMap | s8, s8, 2 pad, Location (12) |
| 28 | `dl` | MP_DownLoadMap | s32, s32 (8) |
| 29 | `pp` | POI progress | navi → DS |
| 30 | `pc` | PS_PoiCancel | none |
| 31 | `mh` | MP_GetHomeInfo | none |

Shared types: `Location` = s32 latitude, s32 longitude, in 1/256 arc-second
(degrees × 921600). `Position` = s16 x, s16 y in pixels.

## 4. Replies (navi → DS)

What the receive dispatcher at `0x020A7050` does per command:

| Code | Reply handling |
|---|---|
| `in` | Body ignored. Arrival sets the "initialized" flag. |
| `fi` | Body ignored. Clears the flag. |
| `ns` | s8, 3 pad, s32, s32 *length*, then *length* bytes copied to the caller's buffer |
| `gs` | s8 *count*, 3 pad, s32 *length*, then *length* bytes; dropped if *count* exceeds what the request allowed |
| `pm` | RESULT: s8 result, 3 pad |
| `fm` | MAP (32 bytes): s8, s8, 2 pad, Location, Location, Position, Position, s32 *length*; then *length* bytes of CCRLE image, copied unchecked into an **8192-byte buffer**. Only *length* is used. |
| `mm` | s8 *count*, 3 pad, then *count* × (MAP + image) in request order. *count* must not exceed the request's. |
| `ps` | unsolicited, see below |
| `pp` | unsolicited: u32, u32 (search progress) |

The other commands have their own cases in the same function and are not
decoded yet. The common shape is fixed fields, an s32 length, then raw data.

### Periodic status (`ps`)

Sent by the navi without a request. Any sequence number is accepted. 48 bytes
of fixed fields, then two byte strings:

| Field | Meaning |
|---|---|
| Location | Vehicle position |
| u16 | Unknown |
| u16 | Municipality code (JIS, prefecture × 1000 + city). Must be non-zero or the DS abandons the connection after 10 s. The game names the place from `/message/Japanese/AreaName.bin` and reacts to a change of prefecture |
| s32 | Unknown |
| u32 | Metres left to the destination. The goal gauge shows this against its value when the destination was first seen |
| s16 | Heading, degrees clockwise from north |
| s16 | Speed; the game only tests `> 12` for "moving" and measures speed itself |
| s8 | Non-zero: the DS ends the session (`fi`) and reports the link lost |
| s8 | Non-zero: the DS stops streaming its sound (`sub_20C6380`) |
| s8 | Non-zero: route guidance is on. The DS then fetches the route with `rp` |
| s8 | Unknown (script variable 0x2F0F) |
| s16 | Script variable 0x2F0E. Setting it to 1 was followed by a quiz, seen once |
| s16 | Route and map revision. A change makes the DS load its map again and fetch the route again |
| Location | Destination; zeros for none |
| s32, s32 | *len1*, *len2*, then that many bytes each |

The DS copies each string into a **48-byte buffer with no bounds check**; never
send more than 48 bytes in either.

### Link watchdog

While initialized, the DS counts receive polls since the last `ps` or `pp` and
treats the link as dead above 1800 (about 30 s if polled once per frame), or
when 100 requests are pending. Send `ps` regularly.

## 5. Maps

### Coordinates

One fixed scale, about 2 m per pixel (`0x020BD5F4`–`0x020BD660`):

    x = longitude / 20
    y = 0x4000000 - (2 * latitude) / 33        (y grows south)

### Flow

1. The DS rounds its centre down to a multiple of 16 px, converts it back to
   a Location and sends `pm` for map index 0 or 1. Any reply that arrives
   counts as success. That map now covers centre ± 512 px (1024 × 1024).
2. It fetches rectangles of that map, x/y relative to its top-left corner.
   When scrolling these are 512 × 16 or 16 × 512 strips. Pending fetches are
   batched two at a time into `mm`; `fm` is the single-strip retry path.
3. Decoded pixels go into a 512 × 512 wrap-around 8-bit bitmap background.
4. When the view gets within reach of the edge it prepares the other map
   index around the new centre and switches.

A fetch times out after 60 polls and is retried twice; `pm` after 240.

### Image format ("CCRLEncoding", decoder at `0x020C45A0`)

8-bit palette indices, MSB-first bitstream, width × height from the request.
The output starts as all 0xFF ("unset"), so index 255 is not usable.

    stream := length(must be 1)  run*
    run    := colour:8  flag:1  [marks if flag]  length
    length := (n-1 one bits) 0  value:n     = value + 2^n - 1,  n >= 1
    marks  := steps, each one row further down from the run's first pixel:
              10 same column, 11 column+1, 01 column-1,
              0011 column+2, 0010 column-2, 000 end;
              each step paints one pixel in the run's colour

A run paints *length* pixels left to right, continuing over row ends. A pixel
already painted by marks is kept and becomes the current colour for the rest
of the run. Decoding ends at width × height pixels. `navi/ccrle.py` implements
both directions (the encoder uses plain runs, no marks).

The palette is fixed on the cartridge: the 256-colour PALT block of
`/rommap/map_lostchara_01.5bg` (file offset 0x1C, BGR555; background 4, streets 6, roads 5, parks 17, water 21, text 1). Entries 236–239 are
animated by the game.

### Test vectors on the cartridge

| File | What |
|---|---|
| `/rommap/rommap_kyoto.bin`, `defaultmap_01.bin` | Built-in maps, little-endian: u16 width, height, tile size (16) at 0x14; u32 offset table at 0x40, one CCRLE tile each |
| `/rommap/downloadmap_test_00.bin` | Same idea, big-endian (downloaded-map format, not decoded further) |
| `/rommap/RouteGuide_NaviStatus.bin` | Recorded drive in Nagoya: 44-byte little-endian records starting lat, lon, u16, u16, s32, u32 heading, s16 speed |
| `/rommap/RomRouteGuide.bin` | Route polyline: pairs of s32 longitude, latitude |

Decoding `rommap_kyoto.bin` with `navi/ccrle.py` gives a clean street map
(`tools/render_rom_map.py`), which is the proof the decoder is right.

## 5a. Still to do

- `ns` and `gs` data blobs, `ol` overlays, place-search replies.
- `rt`: the game asking the navi to route to a place. Its reply is a RESULT and the game
  takes only 1 as success; what the two leading bytes of the request mean is not known.
- The three unknown `ps` fields.
- Which requests the game sends after connecting and in what order — easiest
  to get from a capture with a real cartridge (`data/capture.log`).
- Confirm everything against a real cartridge.

## 5b. Cartridge Bluetooth chip (for emulation)

The game runs a full Broadcom host stack; the chip on the cartridge is a plain
HCI controller on the slot-1 auxiliary SPI port (`0x040001A0`/`A2`, control
value `0xA040`, `0xA000` on the last byte). Code: `0x0214F418` (read thread),
`0x0214F8D4` (write), `0x0214FC4C`–`0x0214FE00` (SPI primitives).

- Host write: `01 00 lenHi lenLo`, then *len* bytes = H4 type (1 command,
  2 ACL, 3 SCO) + HCI packet.
- Host read: `02 00`, then the chip returns `lenHi lenLo` and *len* bytes =
  H4 type (4 event, 2 ACL) + packet. Length 0 or ≥ 0x400 means nothing.
- The chip signals "packet waiting" on the card IRQ line (IF bit 20).
- Before a transfer the host may clock out a single `FF` wake-up byte.

The chip also holds the save data. Vendor commands: `FCED` read (address u32
LE, length u8 ≤ 251 → status, data), `FCEE` erase 4 KiB sector (address),
`FCEC` write (address, data). Addresses seen up to ~0x1B80000. `0xB000` and
`0xC000` hold paired-device tables, `0xF000` the `NTRUZCJ` header, game save
from `0x10000`. `FC79` must return chip id `0x2D`; `FC6E` returns 8 bytes.

`melonDS/` (branch `kuruma-bt`) has a virtual controller for this in
`src/NDSCart/BTController.cpp`.

## 6. Where things are in the image

Load address `0x02000000` (ARM9), overlay 0 at `0x0214AF20`.

| Address | What |
|---|---|
| `0x0214B3FC`–`0x0214B900` | serial-port wrapper API (init, listen, connect, inquiry, bond) |
| `0x020A5400`–`0x020A6850` | game-side Bluetooth device class (state machine) |
| `0x020A5688` | CRC-16 |
| `0x020A9444` | build and queue a request frame |
| `0x020A7050` | receive parser and dispatcher |
| `0x020C45A0` | CCRLE tile decoder (`ExtractionImage_CI8`) |
| `0x020B0EE8` | prepared-map geometry; `0x020B9F30` scroll logic that requests strips |
| `0x020B5FB8` / `0x020B1760` | send `mm` / `fm` |
| `0x02129BB4` | table of 32 command-code string pointers |
| `0x02128400`–`0x02129A00` | message class vtables and type names |

## Findings from running the real game (melonDS, 2026-12-30)

- **Registration**: the DS inquires, pairs (PIN `0000`), queries SDP for the Serial Port
  service (UUID 0x1101) and then opens RFCOMM to the navi itself. The navi must therefore
  publish an SPP record and accept the incoming channel.
- **Session start** as sent by the game: `in`, `mh`, `ls` (load sound, e.g. `E-KET01.MAD`),
  `tp`, `py`, then a continuous `ts` audio stream (240-byte blocks, sometimes two per
  message). Home registration sends `pm`, 16 x `mm`, then `ar` (position) and `sv`, `fi`.
- **Timeouts**: the game re-sends an `mm` request after about 1 s without a full reply
  (three tries seen), and abandons the connection 10 s after `in` if `ps` has no
  municipality code.
- **Pacing**: the navi must not flood the DS. While the chip has data waiting the game's
  write thread yields to reads, its 16-slot send queue fills, and further requests are
  dropped silently (see "Send queue" below). In the melonDS chip, two RFCOMM frames per
  1/60 s with at most three packets queued for the host works; one frame every ~1/8 s is
  too slow and the game re-requests each strip.
- **Map requests seen in driving mode**: 512x32 strips to fill the area, 16x512 columns
  and 512x16 rows while scrolling, and a two-entry `mm` (body 28 bytes) with map index 2.
- **Periodic status, corrected** (game side: `sub_20A95CC` unpacks, `sub_20AF5F4` consumes):
  the field table in section 4 is the current reading.
- **The speedometer is computed by the DS**, every frame, from the last ten position
  changes: `3600 x sum(metres) / sum(ms)`, where each step is
  `floor(isqrt(dx^2+dy^2) x 2000/1024)` in map pixels. Whole-metre truncation means a
  position that moves a pixel at a time reads as about half speed, so report the position
  in steps of 8+ pixels roughly once a second (the recorded drive steps 4 px per 0.9 s at
  40 km/h, with the status itself sent 10 times a second). No change for 300 frames
  resets the speed to 0. The car's map position is the mean of the last 128 frames.
- Status fields the game's scripts can test: wire speed (variable 0x2F0D), the first s16
  after the four s8 (0x2F0E) and the fourth s8 (0x2F0F).
- `tools/game_memory.py` reads the running melonDS's main RAM (`game_memory.live()`); the navi object is
  at `[[0x20AE18C]+20]`, its status copy at +3600, speed at +27392, target at +27396.
- **Send queue**: the game queues outgoing messages 16 deep (`sub_20A687C`) and drops a
  message when the queue is full, then waits on its reply. Anything that stops the DS
  transmitting (no RFCOMM credits, late Number-Of-Completed-Packets) shows up as lost
  requests and a stalled game.
- **Route guidance** (found 2026-12-31 by setting status fields one at a time):
  with the guidance flag set the game sends `rp` (RM_GetTourPoint, `sub_20B3094`). Reply:
  Location (start), s16 (unused), s16 *count* (at most 16), then *count* x (Location,
  s32 unused). The game joins start and points into a polyline (`sub_2069480`), finds its
  own sightseeing spots within their radius of it (`sub_2069028`) and announces each when
  the car is within 500 m of it along the route (`sub_20692D4`). It asks again every
  1 to 180 s depending on route length, and at once when the revision changes.
- **Goal gauge**: the trip record at `0x0213199C + 9280` keeps the destination (+12),
  the metres left when it was first seen (+4), the metres left now (+8) and a percentage
  (+28). A new destination resets it (`sub_203C5BC`).
- **Sound**: `tp` for track 1 starts a stream and `ts` carries it: s8 track, 3 pad, s32
  length, then IMA ADPCM, mono, high nibble first, 11000 Hz, no block headers, predictor
  reset at each `tp` (encoder `sub_20D1534`; rate from `sub_20D1A0C`, 11 samples per
  ms). About 33 blocks of 240 bytes arrive before the `py` that starts playback. Tracks 0
  and 2 play files named in `ls` (`S-MUSIC6.MAD`, `E-KET01.MAD`; 100 names in the ARM9)
  that are stored on the navi.
- `tools/melonds_window.py` takes screenshots of melonDS and taps its touch screen, and
  the planner's `/control` action `probe` forces status fields
  (`{"action": "probe", "fields": {"b1": 1}}`; names in `emulator.periodic_status`), which
  is how the fields above were found.
