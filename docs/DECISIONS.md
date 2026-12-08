# OGBpi: Architecture Decisions

_Agreed with the owner on 8 Dec 2026. Where this file differs from older notes
(the 6 Dec design doc, `ARCHITECTURE-v2.md`, the v1 prototype), **this file wins**._

Status: decisions only. No v2 code has been written yet.

---

## 1. Language split

Speed comes from the design (single read of the card, large I/O, copy and
read-back pipelined, UAS working), not from the language. Copy speed is
limited by USB and the drives, so it is the same in any language (an estimate,
to be confirmed by a benchmark on the Pi).

The split is by role:

- **Rust** for the core: the parts that must not fail, change rarely, and
  can't be tested on the device during development. The compiler catches whole
  classes of bugs before the code runs. It does **not** catch logic mistakes:
  only tests do.
- **Python** for everything that needs experimenting, tuning or a quick fix in
  the field over SSH.

## 2. Layers

| Layer | What it is | Runs as | Language |
|---|---|---|---|
| **L0 System** | udev, systemd units, `config.txt`, NetworkManager, partitions, install | n/a | Config files + bash (install only) |
| **L1 Core** | Anything that touches the card, writes to the SSD, or decides green/red; health watcher; housekeeping | root | **Rust** |
| **L2 Gate** | `fo-ctl`: the only way upper layers can ask the system to act. Fixed commands only | root | **Rust** |
| **L3 Experience & analysis** | Screen, shot checks, review, geotag | user 1000, **no write access to the SSD** | **Python** |
| **L4 Off-rig / later** | Web page, uploads, NAS sync, phone app | varies | Python (phone app: decide later) |

**Rule for anything new:**
- It touches the card, writes to the SSD, or affects green/red → L1 Rust.
- It asks the system to act → a new `fo-ctl` command (L2 Rust).
- It shows, analyses or needs tuning → L3 Python.

### Two safety rules for the split
1. **Python only displays and analyses; it never decides safety.** Green/red is
   computed by Rust and written to `status.json`. A Python bug cannot produce a
   false "SAFE TO FORMAT".
2. **Python cannot write to the SSD.** It writes to the microSD data partition.
   `fo-ctl` validates those outputs against their schema and copies them to the
   SSD as new sidecar files, never touching a photo.

## 3. Section → layer map

| Section | Layer |
|---|---|
| **Module 1: backup and verify** | |
| Card detection (udev), one service per slot | L0 |
| Queue, "waiting", one card at a time | L1 |
| Block-level lock (`blockdev --setro`) + read-only mount | L1 |
| Folder per card format (filesystem UUID) | L1 |
| Deciding what needs copying (verified list, missing, size/time differs) | L1 |
| Single-read copy + xxh128, fsync, uncached read-back, compare, atomic rename | L1 |
| Copy/read-back pipeline (two threads), retry once on mismatch | L1 |
| CARD DONE / green / red decision | L1 |
| `status.json` writer (atomic, ~1/s, progress by bytes) | L1 |
| History, per-run logs, `.xxh128` manifests | L1 |
| LED, power (`get_throttled`), CPU temperature logging | L1 |
| Card health (slow card, read errors): measured | L1 |
| Folder test mode (`--card-dir/--vault-dir`) | L1 |
| Re-verify (full independent second read) | L1, triggered via L2 |
| **Control** | |
| `fo-ctl`: re-verify, flight on/off/restore, shutdown [force], publish outputs | L2 |
| Flight mode restored at boot | L0 unit calling L2 |
| **Health and housekeeping** | |
| `fo-health`: contracts, restarts, `health.json`, `health.html`, `health.log` | L1 |
| Fallback screen when the screen app is dead | L1 |
| microSD housekeeping | L1 |
| **Screen** | |
| 480×320 framebuffer drawing, all states, evidence panel | L3 |
| Thumbnails (from the SSD copy, read-only) | L3 |
| Touch, double-tap confirm, backlight dim/wake | L3 (backlight access granted by L0) |
| Alert strip | L3 (shows warnings from L1 and from checks) |
| **Module 2: shot checks** | |
| Freezing the checks service while a card is copying | **L1** (cgroup freeze; full speed even if Python misbehaves) |
| Heat pause/resume (75 °C / 65 °C) | L3 |
| Job queue, results per frame, resume after shutdown | L3 (on the data partition) |
| Preview extraction (exiftool `-stay_open`), focus/shake/exposure/burst metrics | L3 |
| Camera-setting warnings, space forecast, frame-number gaps | L3 |
| Card health: shown | L3 |
| Review screen, KEEP/REJECT, `marks.json` | L3 writes to the data partition, L2 publishes to the SSD |
| Upload rule (one shared function) | L3 |
| **Module 3: geotag** | |
| FIT/GPX import, per-camera clock offset, nearest point within ~2 min, sightings, place list | L3 |
| XMP sidecars (never written into the NEF) | L3 writes, L2 publishes to the SSD |
| Privacy strip on export (on by default for wildlife) | L4 |
| ESP32 GPS logger | Separate product. Only contract: **GPX 1.1 in** |
| **P1 / P2** | |
| HTTPS status page (reads `status.json`) | L4 |
| Network priorities, fallback hotspot, Tailscale | L0 |
| Lodge upload, NAS sync, picks gallery, modes | L4 |
| Read-only OS (overlayfs) + data partition | L0, **now P0** (see §6) |
| **Install and tests** | |
| `install.sh` (SCREEN=1, `usb_max_current_enable=1`, RTC charging off, partitions) | L0 bash |
| Core tests (folder mode, simulated power cuts, corruption) | L1 `cargo test` |
| Real-device tests (loop devices, real readers) | bash |
| Screen PNG snapshots, check tests | L3 `pytest` |

## 4. Shared conventions

| Area | Decision |
|---|---|
| Code layout | One Cargo workspace: shared core crate (status schema, config, journals, upload-rule types) + programs `fo-engine`, `fo-ctl`, `fo-health`. Python package for screen, checks, geotag |
| Source of truth | Plain, append-only files on the SSD per card folder: `verified.txt`, `.xxh128` manifests, check results, `marks.json`, XMP sidecars. Readable at home without the rig |
| Fast lookups | SQLite index on the microSD data partition. Always rebuildable from the SSD files |
| How parts talk | `status.json` (versioned schema), heartbeat files, journals. Requests only through `fo-ctl`. No network sockets on the rig |
| Config | TOML. Shot-check thresholds live in config, so tuning doesn't need code changes |
| Location input | GPX 1.1 for every source (fenix FIT is converted on import) |
| Photo metadata | XMP sidecars. Never modify a NEF |
| External tools | libjpeg-turbo (scaled preview decode), exiftool (Nikon maker notes) |
| Build | Cross-compiled for aarch64 here or by GitHub Actions; `install.sh` copies the programs |

## 5. Health: Python is held to account by Rust

No silent failures: every outcome expected from Python is accounted for by
Rust, and every failure is reported where it can be checked.

**Contracts.** Each Python component declares:
- a heartbeat (alive, current activity, counters, last error) every N seconds,
  written to `/run` (RAM);
- the outcomes it must produce;
- a schema version for everything it writes.

| Component | Contract |
|---|---|
| Shot checks | Every photo verified more than 10 min ago (while checks are allowed to run) has a record: `ok`, `flags`, `skipped(reason)` or `error(reason)`. Non-photos are `skipped(not a photo)`, never just missing. Backlog must shrink while running |
| Geotag | Every photo inside an imported track's time span is `matched` or `unmatched(reason)` |
| Review | `marks.json` parses, and every mark points to an existing file |
| Screen | Heartbeat includes the `status.json` update it last drew; more than ~3 s behind counts as stuck |

**`fo-health` (Rust, L1)** wakes about every 15 s and checks:
1. **Alive:** systemd state, heartbeat age.
2. **Progress:** backlog not stuck.
3. **Accounting:** inputs without a result record. Incremental: only new photos since the last pass, never a full rescan.
4. **Valid output:** `fo-ctl` validates against the schema before publishing to the SSD. Invalid output is rejected and reported.

During a card copy only the cheap liveness check runs; accounting waits.

**On failure:**
1. Record the systemd exit code, the last 50 log lines and the broken contract, on the SSD.
2. Restart, at most 3 times in 10 minutes.
3. Then mark the component FAILED, stop restarting it, and keep showing why.

**Where it shows (no Python needed):**
- `status.json` `health` section: each component OK / DEGRADED / FAILED + reason. The screen shows it in the alert strip.
- If the screen app is dead, Rust draws a **fallback screen**: the backup result (green/red, file counts) and "Screen app failed: <reason>". The SAFE TO FORMAT signal is never lost.
- `_logs/health.html` on the SSD: a static page that opens on a Mac or iPad at home without the rig. It shows component states, failures with timestamps and reasons, and unaccounted-for photos by name.
- `_logs/health.log`: append-only record of the same events.

**Firm rules:**
- A Python failure never changes the backup verdict. Green/red is about the backup only; Python problems show as **amber alerts** (for example "Shot checks stopped: exiftool crashed. 214 photos not checked").
- The watcher is watched: systemd's watchdog restarts `fo-health` if it hangs, and the Pi's hardware watchdog reboots the board if systemd hangs. A reboot mid-copy is recovered by the next run.

**Runtime cost (estimates):** under 0.1% CPU, 3–5 MB of memory, no microSD wear
from heartbeats, a few KB of SSD writes only when something changes. The core
never waits on `fo-health`.

## 6. Storage, retention and housekeeping

### Deletion rules
| Storage | Rule |
|---|---|
| **Camera card** | Read-only. Locked at block level and mounted read-only. Nothing is ever written to it |
| **NVMe SSD (VAULT)** | **Nothing is ever deleted or moved.** Photos, logs, manifests and sidecars stay forever. (The only removal is an engine temp file `.<name>.fo-part` that failed verification: it is never a photo.) |
| **Boot microSD** | Housekeeping is required. Rebuildable and already-published data may be removed |

### microSD layout
- **OS partition:** read-only (overlayfs) in field mode.
- **Data partition: 16 GB ext4** (power-cut safe), created by `install.sh` on the
  64 GB card. It holds everything that must survive a restart: check results
  and job queue, photo index, review marks, geotag state, thumbnails, screen
  state, flight-mode setting, outputs waiting to be published.
- The system never starts blank after a restart. User experience is not traded
  for space.
- On a smaller spare card used for early testing, the data partition is sized to fit.

### Expected sizes (estimates, ~2,000 photos/day for 14 days)
| Item | Where | Size |
|---|---|---|
| System journal | RAM, capped at 32 MB; failures copied to the SSD by `fo-health` | 0 on microSD |
| Check results + photo index | Data partition | ~30–60 MB per trip |
| Outputs waiting to publish | Data partition | Near 0 (removed after a confirmed SSD copy) |
| Thumbnail cache | Data partition | Generous cap (several GB of the 16 GB), oldest removed first; regenerable from the SSD |
| Crash dumps | none | Off |
| Package caches | none | Cleared at install; automatic updates off in the field |
| Run logs, history, health log | SSD | ~20–50 MB per trip, kept forever |
| `.xxh128` manifests | SSD | ~3 MB per trip, kept forever |

### Housekeeping (`fo-health`, at boot and daily)
1. Per-cache caps on the data partition; oldest-first removal for caches.
2. Outputs waiting to publish are removed only after the SSD copy is confirmed.
3. Free-space alarm: amber alert under 20% free on the data partition. Under
   10%, shot checks pause. The backup is never affected: the core writes only
   to RAM and the SSD.
4. The SSD is never cleaned.
5. Sizes and the last housekeeping run are shown in `health.html`.

## 7. Still open
See the handover's open questions (NAS, PhotoVault ingest and XMP, final tag
list, sample NEFs, fenix variant, itinerary, screen overlay, GeIL bridge chip,
ESP32 handover), plus:
- Benchmark on the Pi: copy speed, start times, screen redraw (confirms §1's estimates).
- The bash prototype in `prototype/` (built from the 6 Dec doc before the
  handover): discard, or keep as reference.
- `docs/ARCHITECTURE-v2.md` and `legacy/field-offload/` are not yet in this repo.
