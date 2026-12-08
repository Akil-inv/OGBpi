# GPS Logger ↔ OGBpi Interface Spec

_Draft v0.1, 8 Dec 2026. The contract between the ESP32-S3 GPS logger (separate
project) and the OGBpi rig. Both sides build against this file. Not needed for
the 18 Dec trip (the trip uses the fenix track import over USB)._

Status: **draft for owner review.** Values marked _(tbd)_ are decided with the
logger project. Nothing here has been tested on hardware.

---

## 1. Goals

- **Zero setup for the user:** no IP addresses, no router settings.
- **Works anywhere:** jeep, tent, hotel, with or without Wi-Fi.
- **Nothing is lost or accepted unchecked:** every line and every finished file is checksummed.
- **The rig never deletes anything on the logger.** The logger manages its own storage.
- **Low power on both sides:** no permanent connection.

## 2. Roles

| Device | Role |
|---|---|
| **Logger** (ESP32-S3) | Logs GPS (and weather) continuously to append-only files. Advertises over Bluetooth LE. Serves its data on request. Bluetooth LE **peripheral** |
| **OGBpi** | Scans for its paired logger, connects, pulls only new data, disconnects. Converts to GPX and geotags photos. Bluetooth LE **central** |

## 3. Pairing (once per logger): USB cable only

The logger has no pairing button. **Pairing is done over a USB cable, once.**
There is no over-the-air pairing and no fallback: the key exchange never goes
over the air.

**Cable:** USB-C on the logger to **USB-A on the Pi** (the Pi 5's data ports are
USB-A; its USB-C port is power input only). A C-to-C cable works with a C-to-A
adapter on the Pi end. One of the Pi's free USB 2 ports is enough.

1. User plugs the logger into the Pi.
2. The logger enumerates as a USB serial device (ESP32-S3 native USB) with a fixed
   USB product string, e.g. `OGB GPS Logger` _(tbd)_.
3. The Pi sends `PAIR <pi-id> <pi-public-key>`; the logger replies
   `PAIRED <logger-id> <logger-public-key> <fw-version>`. Both store the peer, and
   the bond used for Bluetooth LE is derived from these keys _(details tbd with the
   logger project)_.
4. Screen: "Logger <name> paired". User unplugs.

- The Pi does **not** treat the logger as a camera card: it is a serial device, not
  a disk. (If a logger firmware ever exposes a disk, the core's disk rules apply; see §10.)
- A logger can be paired with up to N rigs _(tbd, e.g. 2)_; a rig with up to M loggers _(tbd)_.
- Unpairing: on the rig, Settings (config page); on the logger, by plugging into a
  rig and choosing "Unpair" on the screen _(tbd)_.
- Paired peers are stored on the rig's boot card data partition (GPS Logger app folder).
- The logger must have a **USB-C data port** (not charge-only) reachable from outside the case.

## 4. Discovery (after pairing)

- **Logger:** advertises every **1–2 s** _(tbd for power)_ with:
  - service UUID `OGB-GPS` _(128-bit UUID tbd)_
  - logger ID (short form)
  - **data counter**: a number that increases whenever new data is logged (lets the
    rig skip connecting when nothing is new)
  - flags: `low battery`, `storage nearly full`
- **Rig: manual sync only.** The user taps **Menu → Sync logger**. The rig turns
  Bluetooth on, scans for its paired logger(s), syncs, then **turns Bluetooth off
  again**. No background scanning.
- If flight mode is on, the action is refused: "Flight mode on: turn it off to sync".
- The rig connects only to **paired** loggers, and skips the transfer if the data
  counter hasn't changed since its last successful sync.

## 5. Data on the logger

### Files
- One append-only file per UTC day: `YYYYMMDD.ogt` _(extension tbd)_.
- A file is **open** (today, still growing) or **closed** (an earlier day).
- When closed, the logger computes a **file checksum** (CRC-32C of the whole file)
  and keeps it with the file listing.

### Line format (one fix per line, UTF-8, `\n` terminated)
```
<utc>,<src>,<lat>,<lon>,<alt_m>,<sats>,<hdop>,<temp_c>,<rh_pct>,<pressure_hpa>*<crc>
2026-12-20T05:42:17Z,G,20.2253,79.3602,214.5,11,0.9,23.4,61,987.2*9F3A61C2
2026-12-20T09:10:00Z,H,20.2310,79.3655,216.0,,,24.1,58,986.9*1B07C3D4
```
- `utc`: ISO 8601, always UTC, second resolution.
- `src`: `G` = live GPS fix; `H` = **held**: the GPS is asleep because the logger
  is stopped, and this is the last live position repeated (see §5a); empty = no fix.
- `lat`, `lon`: decimal degrees, 6 decimals _(tbd)_. Empty if no fix.
- Weather fields may be empty if the sensor is absent.
- `*<crc>`: **CRC-32C** of everything before the `*`, 8 hex digits.
- Logging rate: 1 line per second when moving; 1 held line per minute when stopped (§5a).
- A line with a bad CRC on the rig is **re-fetched**, never accepted.

## 5a. Smart tracking (logger side)

Goal: the GPS, the biggest power draw, runs only while the logger is moving.
Assumes a **u-blox M10** GPS module and a **motion sensor (accelerometer)** in
the logger (parts list in the logger project).

| State | Entered when | GPS | Logging |
|---|---|---|---|
| **Moving** | Motion sensor wakes the logger, or GPS shows movement | On, 1 fix/s | `G` line every second |
| **Stopped** | Moved less than ~20 m in ~3 min _(tbd)_ and motion sensor quiet | Off (keeps time and satellite data for a fast restart) | `H` line every minute, last live position |
| **Waking** | Motion sensor triggers | On; fix in seconds if it slept under a few hours, longer after a long sleep | `H` lines until the first live fix, then `G` |
| **Vibration, no movement** (jeep idling) | Motion while stopped but GPS shows no movement | Back off, wait longer before each recheck _(tbd)_ | `H` lines |

- Weather fields are logged in every line in every state.
- Without a motion sensor (fallback): while stopped, the GPS checks at growing
  gaps (5, 15, 30 min _(tbd)_); the start of a drive may be missed.
- Estimated battery life with M10 + motion sensor: about a week on the 2000 mAh
  cell (6 h moving a day). **Estimate only:** to be measured with the FNB58.

## 6. Sync protocol (Bluetooth LE GATT)

Service `OGB-GPS` _(UUIDs tbd)_. All traffic encrypted with the keys exchanged at USB pairing.

| Characteristic | Direction | Content |
|---|---|---|
| `info` | read | logger ID, firmware version, protocol version, battery %, storage used/free, data counter |
| `manifest` | read | list of files: name, size, open/closed, file CRC (closed files) |
| `request` | write | `{file, offset, length}` |
| `data` | notify | chunks of the requested range: `{file, offset, bytes}` |
| `ack` | write | `{file, offset}`: "rig has safely stored this file up to here" |

Flow:
1. Rig reads `info`; checks protocol version (refuses incompatible major versions, with an alert).
2. Rig reads `manifest` and compares with its **ledger** (per logger: file → bytes received, CRC verified).
3. For each file with new bytes: `request` from the ledger offset; receive `data`
   notifications; write to the rig's storage; verify line CRCs; for closed files,
   verify the file CRC once complete.
4. Rig fsyncs, updates its ledger, then writes `ack`.
5. Rig disconnects.

- **Resumable:** an interrupted sync continues from the ledger offset next time.
- **Only whole lines are accepted.** A partial last line is kept until the rest arrives.
- **The rig never deletes anything on the logger.** The logger may free a closed
  file only after it has been acked by **every** paired rig _(policy tbd in the logger project)_.
- Expected volume: ~5 MB/day at 1 line/s; at 50–100 KB/s a day syncs in about
  1–2 minutes (estimate).

## 7. Optional Wi-Fi speed-up (later)

If both are on the same Wi-Fi, the logger can report its current IP in `info`;
the rig may then fetch ranges over HTTP (`GET /files`, `GET /files/<name>` with
a byte range), authenticated with the paired key. Same ledger, checks and acks.
The user never sees an IP address.

## 8. On the rig after a sync (GPS Logger app, L3)

1. Convert new lines to **GPX 1.1** (the agreed location contract): one track per
   logger per UTC day; weather in GPX extensions.
2. Store GPX on the vault under `TRACKS/<logger-id>/` via `fo-ctl publish`
   (needs `publish` to allow the `TRACKS/` folder).
3. Geotag: for each photo, photo time corrected by that camera's clock offset →
   nearest track point within 2 minutes (no interpolation; `H` lines count as
   track points, so photos taken while stopped are located) → sightings → XMP
   sidecar in the photo's session. Photos never modified.
4. Order independent: photos dumped before the track get located when it arrives.
5. Health contract: once a sync starts, everything in the logger's manifest is
   pulled and converted within a few minutes, or an alert is raised ("Logger seen,
   2 files not pulled: connection dropped"; "Logger not found: is it switched on?").

### On the screen
No screens of its own. A status line under the card status in the status pane:
- `Logger · syncing 40%`
- `Logger · synced 14:05 · 3,600 points · 212 photos located`
- alerts as above.

The screen is **not** locked during a sync (it takes about 1–2 minutes); location
matching runs afterwards in the background like photo scanning.

## 9. Flight mode and power

- Flight mode turns Bluetooth off on the rig; Sync logger is refused until it is off.
  Whether Bluetooth LE is permitted in tiger-reserve core zones is **unknown**; do
  not assume it is.
- The logger keeps logging and advertising regardless of the rig.

## 10. Rules carried over from the rig

- The logger is never treated as a camera card or a vault.
- The rig never deletes, formats or moves anything on the logger.
- Every sync is logged (when, logger, bytes, files, result).

## 11. Open questions

1. Confirm the logger case exposes a USB-C **data** port.
2. Smart tracking thresholds (§5a) and advertising interval; confirm battery life with the FNB58.
3. Storage size on the logger and its free-space policy.
4. Number of rigs per logger and loggers per rig.
5. Whether the logger has an LED (to confirm pairing to the user).
