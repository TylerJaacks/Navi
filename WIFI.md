# Kuruma de DS: the Wi-Fi side

Notes on what the game does over Nintendo Wi-Fi Connection, read out of the ROM
(game code `UZCJ`, CRC32 `70E0BE36`). Nothing here has been run: the game has not been
taken online, no request has been captured and no reply format is known. Everything
below comes from names and text left in the code, mostly in overlay 1
(`rom/extracted/bin/ovl9_001_0214af20.bin`), plus the file list.

Nothing in the repository implements any of this yet.

## What the feature is

From the game's description: you set a Mii as a "travelling Mii", meet other people's
travelling Miis at Wi-Fi spots, take quizzes with them about places you have not been,
and listen to folk songs from their home towns, with the sound played through the car's
speakers.

In the code the travelling Miis are called hitchhikers (`hitchhi`, `Hitchhike`) and the
Wi-Fi spots are Nintendo Zone hotspots (`nzone`, `NZone`).

## Going online

Two steps, in this order.

### 1. Nintendo Wi-Fi Connection login

The standard DS library does this (`DWC-DL 5.6`, `WiFi 3.4`, strings in the ARM9).

| What | Value |
|---|---|
| Login server | `https://nas.nintendowifi.net/ac` (also `nas.test.` and `nas.dev.` variants) |
| Connection test | `http://conntest.nintendowifi.net/` |
| Login actions | `acctcreate`, `login`, `SVCLOC`, `message`, `parse` |
| Request fields | `sdkver`, `userid`, `passwd`, `bssid`, `apinfo`, `gamecd`, `makercd`, `unitcd`, `macadr`, `lang`, `birth`, `devtime`, `devname`, `ssid`, `gsbrcd`, `iswfc`, `ingamesn` |
| Reply fields | `returncd`, `token`, `locator`, `challenge`, `datetime`, `svchost`, `servicetoken`, `statusdata` |
| User agent | `Nitro WiFi SDK/%d.%d` |
| Name filter | `NGWordCheck`, using `prwords`, `wregion`, `wenc` (`UTF-16LE`), `wtype`, `words` |

The login is HTTPS against a fixed list of root certificates built into the overlay
(Baltimore CyberTrust, GlobalSign, GTE CyberTrust, Thawte, VeriSign, and Nintendo's own
CA). Nintendo closed this service in May 2014.

Known hotspot network names in the code: `NINTENDOWFC`, `FREESPOT`, `Wayport`, and the
Nintendo USB adapter's `NWCUSBAP`.

### 2. The game's own server

Plain HTTP, not HTTPS.

| Use | Address |
|---|---|
| Live | `http://van.g1.app.nintendowifi.net/` |
| Test | `http://van-test.g1.app.nintendowifi.net/` |
| Development | `http://van-road-test2.appspot.com/`, `http://van-integration-test.appspot.com/`, `http://dev.ybrcfywazkelrhbsagk.appspot.com/`, `http://mock.latest.ybrcfywazkelrhbsagk.appspot.com/` |

The development addresses are on Google App Engine, so the live service very likely was
too. "VAN" appears to be the project's code name (it is also in the SDK build string,
`TWLDWC-DL_5_6_FOR_VAN2`).

How requests are built, as far as the text shows:

- `POST /<path> HTTP/1.0` or `GET /<path> HTTP/1.0`, with `Host`.
- Bodies are `application/x-www-form-urlencoded`, or `multipart/form-data` with an
  `application/octet-stream` part (boundary `--t9Sf4yfjf1RtvDu3AA`) for binary data.
- A signature header `X-VAN-SIGNATURE`. `nsig` and `signature` appear beside it; the
  key and the method have not been read out of the code.
- Headers `X-Nintendo` and `X-VAN` are read from replies, along with
  `WWW-Authenticate`.

## Calls to the game's server

Each call is a class in the code (`wifi::...Msg`). The call names and the field names
next to them are below; which fields are sent and which come back has not been worked
out, and neither have the reply formats.

| Call | Class | Field names near it | Probable purpose |
|---|---|---|---|
| `system.token` | `GetChallangeTokenMsg` | | Challenge token before other calls |
| `register.register_user` | `RegisterUserMsg` | `device_key`, `name`, `home`, `handle`, `color` | Create your profile |
| `register.update_user` | `UpdateUserMsg` | `user_id`, `go_out_count`, `distance`, `prefectures` | Update profile and driving totals |
| `register.register_mii` | `RegisterMiiMsg` | `user_id`, `mii_data`, `mii_home`, `relationship` | Upload a Mii |
| `register.update_mii` | `UpdateMiiMsg` | `mii_id` | Change an uploaded Mii |
| `hitchhike.go_out` | `GoOutMiiMsg` | `mii_ids` | Send Miis travelling |
| `hitchhike.gohome` | `GoHomeHitchhiMiiMsg` | `mii_id` | Call a Mii back |
| `hitchhike.get_waiting_list` | `GetHitchhiMiiListMsg` | `user_id`, `nz_id`, `ex_mii_id_list`, `count`, `area_code`, `latitude`, `longitude` | Miis waiting at the spot you are at |
| `hitchhike.get_hitchhike_mii` | `GetHitchhikeLogMsg` | `mii_ids` | Travel log of your Miis |
| `hitchhike.get_mii_location` | `GetHitchhiMiiLocationMsg` | `offset`, `limit` | Where your Miis are now |
| `data.get_quiz_updates` | `GetQuizUpdateHttpMsg` | `offset`, `limit` | New quizzes |
| `data.get_spot_updates` | `GetSpotUpdateHttpMsg` | `offset`, `limit` | New sightseeing spots |
| `data.get_product_updates` | `GetProdUpdateHttpMsg` | `offset`, `limit` | New local products |
| `data.get_nz_updates` | `GetNZUpdateHttpMsg` | `offset`, `limit` | Updated Nintendo Zone list |
| `data.get_extra_quiz_closes` | `GetAQuizCloseListHttpMsg` | | Quizzes withdrawn |
| `data.get_extra_spot_closes` | `GetASpotCloseListHttpMsg` | | Spots withdrawn |

The jobs that string these calls together (`wifi::...NetTask`): `UploadMii`,
`CloseUploadedMii`, `DownloadMii`, `GoHomeHitchHiMii`, `GetHitchhikeLog`,
`GetHitchHiMiiState`, `StationSeq`, `DataManage`, `AppendDataCloseList`, `NintendoZone`,
`UpdateUser`, `CommonSeq`. Underneath are `NASLoginCmd`, `HttpQueryCmd` and
`NGWordCheckCmd`.

## Nintendo Zone data on the cartridge

| File | Size | Starts with | Contents |
|---|---|---|---|
| `/nzone/nz_key.bin` | 245,760 | `NZKP` | Index of zones |
| `/nzone/nz_cont.bin` | 880,640 | `NZCP` | Shop names and street addresses, Shift-JIS |
| `/nzone/nz_head.bin` | 12,288 | `NZKT` | Lookup table, not decoded |

`nz_key.bin` holds about 5,000 zone records of 24 bytes, stored in runs with gaps
between them (the file is 60 blocks of 4,096 bytes, so probably one run per block; the
16-byte header's third word reads 426 big-endian and is not understood). The ids start
with a group prefix: `0MCJP` (about 3,060 records), `0DSJP` (1,270), `0KZJP` (280),
`0NMJP` (180), `0JCJP`, `0TTJP`, `0YNJP`. The groups are presumably the chains hosting
the hotspots; which is which has not been checked. A record:

| Bytes | Meaning |
|---|---|
| 10 | Zone id as text, for example `0DSJPHK081` |
| 2 | Little-endian number, 1207, 1208, 1205 in the first records; likely the municipality code (those are Hokkaido codes) |
| 4 + 4 | Latitude and longitude, little-endian, in the game's 1/256 arc-second units (the first record is 42.88 N, 143.20 E, in Hokkaido, matching `HK` in its id) |
| 4 | Record number and flags |

The game reads these through `NZoneRomFile`, keeps an updated copy in its save
(`NZoneFlashFile`, refreshed by `data.get_nz_updates`), and has `NZoneInitImpl`,
`NZoneUpdateImpl` and `NZoneSearchImpl` for setting up, updating and searching the
list. `nz_cont.bin` and `nz_head.bin` have not been decoded beyond the above.

## Folk songs

The ARM9 names 35 files `SONG01A.MAD` to `SONG47.MAD` (not every number is present;
`SONG01A`, `SONG01B`, `SONG02B`, `SONG03B` and `SONG07B` are variants). The numbers run
to 47, the number of prefectures, so these are very likely the home-town folk songs.

They are `.MAD` files like the music and effects in `PROTOCOL.md`: the game only sends
the name to the navi, which plays its own copy. They are not on the cartridge and are
not downloaded, so they cannot be played without the files from a real navi.

## In the game

- Screens (sequence names): `SeqWiFiSetting`, `SeqNetHitchHi`, `SeqNetHitchhikeMain`,
  `SeqHitchhike`, `SeqHitchhikeLog` (with `Main`, `Data`, `Record`), `SeqMiiExchange`.
  There is also a `TestWiFi` / `WiFi Utility` debug entry.
- Save sections: `USERMIIDATA`, `MIIDIARYDATA`, `TOURFRIENDDATA`, `HITCHHIKELOGDATA`.
- Messages shown (`MES_hikemenu_POP_...`): `wireless`, `connecting`,
  `connecting_success`, `disconnect`, `disconnect_success`, `init_nzone`,
  `update_nzone`, `nzone_broken`, `upload_mii`, `download_mii`, `exchange_mii`,
  `new_hitchhi_mii`, `new_postcard`, `hicthhike`, `saving`.
- Errors (`WIFI_ERR_...`): the library's `DWC_20101`, `DWC_20108`, `DWC_20110`,
  `DWC_20XXX`, `DWC_31XXX`, `DWC_500XX`, `DWC_510XX`, `DWC_512XX`, `DWC_52XXX`,
  `DWC_80430`, `DWC_80431`, `DWC_FATAL`, `DWC_OTHER`; then `NHTTP`, `HTTPST`,
  `APP_NET`, `APP_OTHER`, `APP_IMPLEMENT`, `APP_INVALID_USER_NAME`,
  `APP_INVALID_FELLOW_MII_NAME`.

## Not known

- Reply formats for every call, and which fields go in which direction.
- How `X-VAN-SIGNATURE` is computed and with what key.
- How Mii data is packed (`mii_data`) and what a downloaded Mii carries with it.
- How a visiting Mii is tied to quizzes about its home area.
- Whether a "postcard" (`new_postcard`) is a separate feature.
- Whether the game checks which hotspot it is on before offering Miis, or only sends
  the zone id and position and lets the server decide.
- Whether melonDS's Wi-Fi access point emulation works with this game.

## What bringing it back would need

- A stand-in for the login server. Community replacements for Nintendo Wi-Fi
  Connection exist; the game's fixed certificate list may be an obstacle for the HTTPS
  login and has not been looked at.
- A new server for `van.g1.app.nintendowifi.net`. None is known to exist. Plain HTTP
  makes it possible, but the signature and every reply format have to be read out of
  the game's code, since there are no captures of the real service.
- Other players' Miis would have to be seeded into that server, or shared between
  people running it.

The cheapest next step is to let the game try to go online in melonDS with its name
lookups pointed at a local logger, and record exactly what it sends.
