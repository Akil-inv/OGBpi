# OGBpi: Architecture Decisions

_Agreed with the owner on 8 Dec 2026. Where this file differs from older notes
(the 6 Dec design doc, `ARCHITECTURE-v2.md`, the v1 prototype), **this file wins**._

Status: decisions only. No v2 code has been written yet.

---

## 0. Names used in this file

| Name | What it is | Role |
|---|---|---|
| **Boot card** | The microSD in the Pi | OS + 16 GB data partition (index, check results, thumbnails, marks waiting to publish, run history) |
| **Vault** | The NVMe SSD in the GeIL enclosure | Swappable transit buffer for backups. Its contents eventually move to the NAS |
| **Camera card** | CFexpress / XQD / SD in the card reader | Read-only source. Never written to |
| **NAS** | Home server running PhotoVault | The permanent library |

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
| **L1 Core** | Anything that touches the camera card, writes to the vault, or decides green/red; health watcher; housekeeping | root | **Rust** |
| **L2 Gate** | `fo-ctl`: the only way upper layers can ask the system to act. Fixed commands only | root | **Rust** |
| **L3 Experience & analysis** | Screen, shot checks, review, geotag | user 1000, **no write access to the vault** | **Python** |
| **L4 Off-rig / later** | Web page, uploads, NAS sync, phone app | varies | Python (phone app: decide later) |

**Rule for anything new:**
- It touches the camera card, writes to the vault, or affects green/red → L1 Rust.
- It asks the system to act → a new `fo-ctl` command (L2 Rust).
- It shows, analyses or needs tuning → L3 Python.

### Two safety rules for the split
1. **Python only displays and analyses; it never decides safety.** Green/red is
   computed by Rust and written to `status.json`. A Python bug cannot produce a
   false "SAFE TO FORMAT".
2. **Python cannot write to the vault.** It writes to the boot card data partition.
   `fo-ctl` validates those outputs against their schema and copies them to the
   vault as new sidecar files, never touching a photo.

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
| `fo-ctl` (client) + `fo-core` socket: re-verify, flight on/off/restore, shutdown [force], publish outputs, answer, set owner, config schema/apply | L2 |
| Config page (web, SSH-only) | L4 |
| Flight mode restored at boot | L0 unit calling L2 |
| **Health and housekeeping** | |
| `fo-health`: contracts, restarts, `health.json`, `health.html`, `health.log` | L1 |
| Fallback screen when the screen app is dead | L1 |
| Boot card housekeeping | L1 |
| **Screen** | |
| 480×320 framebuffer drawing, all states, evidence panel | L3 |
| Thumbnails (from the vault copy, read-only) | L3 |
| Touch, double-tap confirm, backlight dim/wake | L3 (backlight access granted by L0) |
| Alert strip | L3 (shows warnings from L1 and from checks) |
| **Module 2: shot checks** | |
| Freezing the checks service while a card is copying | **L1** (cgroup freeze; full speed even if Python misbehaves) |
| Heat pause/resume (75 °C / 65 °C) | L3 |
| Job queue, results per frame, resume after shutdown | L3 (on the data partition) |
| Preview extraction (exiftool `-stay_open`), focus/shake/exposure/burst metrics | L3 |
| Camera-setting warnings, space forecast, frame-number gaps | L3 |
| Card health: shown | L3 |
| Review screen, KEEP/REJECT, `marks.json` | L3 writes to the data partition, L2 publishes to the vault |
| Upload rule (one shared function) | L3 |
| **Module 3: geotag** | |
| FIT/GPX import, per-camera clock offset, nearest point within ~2 min, sightings, place list | L3 |
| XMP sidecars (never written into the NEF) | L3 writes, L2 publishes to the vault |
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
| Source of truth | Plain, append-only files on the vault: per-card ledger (`verified.txt`, `recon.json`) and per-session `.xxh128` manifests, `owner.jsonl` and `review.jsonl` (marks and check results). Travel to the NAS with the photos. XMP sidecars, if wanted, are made from `review.jsonl` later (on the NAS), never written on the vault |
| Fast lookups | SQLite index on the boot card data partition. Always rebuildable from the vault files |
| How parts talk | `status.json` (versioned schema), heartbeat files, journals. Requests only through `fo-ctl`. No network sockets on the rig |
| Config | One TOML setup file (`ogbpi.toml`): users and settings, read-only to the core and L3. Shot-check thresholds live in config, so tuning doesn't need code changes |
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
4. **Valid output:** `fo-ctl` validates against the schema before publishing to the vault. Invalid output is rejected and reported.

During a card copy only the cheap liveness check runs; accounting waits.

**On failure:**
1. Record the systemd exit code, the last 50 log lines and the broken contract, on the vault.
2. Restart, at most 3 times in 10 minutes.
3. Then mark the component FAILED, stop restarting it, and keep showing why.

**Where it shows (no Python needed):**
- `status.json` `health` section: each component OK / DEGRADED / FAILED + reason. The screen shows it in the alert strip.
- If the screen app is dead, Rust draws a **fallback screen**: the backup result (green/red, file counts) and "Screen app failed: <reason>". The SAFE TO FORMAT signal is never lost.
- `_logs/health.html` on the vault: a static page that opens on a Mac or iPad at home without the rig. It shows component states, failures with timestamps and reasons, and unaccounted-for photos by name.
- `_logs/health.log`: append-only record of the same events.

**Firm rules:**
- A Python failure never changes the backup verdict. Green/red is about the backup only; Python problems show as **amber alerts** (for example "Shot checks stopped: exiftool crashed. 214 photos not checked").
- The watcher is watched: systemd's watchdog restarts `fo-health` if it hangs, and the Pi's hardware watchdog reboots the board if systemd hangs. A reboot mid-copy is recovered by the next run.

**Runtime cost (estimates):** under 0.1% CPU, 3–5 MB of memory, no boot card wear
from heartbeats, a few KB of vault writes only when something changes. The core
never waits on `fo-health`.

## 6. Storage, retention and housekeeping

### Deletion rules
| Storage | Rule |
|---|---|
| **Camera card** | Read-only. Locked at block level and mounted read-only. Nothing is ever written to it |
| **Vault (NVMe SSD)** | **The rig never deletes or moves anything on it.** Photos, logs, manifests and sidecars stay until the owner moves them to the NAS at home. (The only removal is an engine temp file `.<name>.fo-part` that failed verification: it is never a photo.) |
| **Boot card** | Housekeeping is required. Rebuildable and already-published data may be removed |

### Boot card layout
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
| System journal | RAM, capped at 32 MB; failures copied to the vault by `fo-health` | 0 on the boot card |
| Check results + photo index | Data partition | ~30–60 MB per trip |
| Outputs waiting to publish | Data partition | Near 0 (removed after a confirmed vault copy) |
| Thumbnail cache | Data partition | Generous cap (several GB of the 16 GB), oldest removed first; regenerable from the vault |
| Crash dumps | none | Off |
| Package caches | none | Cleared at install; automatic updates off in the field |
| Run logs, history, health log | Vault | ~20–50 MB per trip; travel to the NAS with the photos |
| `.xxh128` manifests | Vault | ~3 MB per trip; travel to the NAS (proof for the home check) |

### Housekeeping (`fo-health`, at boot and daily)
1. Per-cache caps on the data partition; oldest-first removal for caches.
2. Outputs waiting to publish are removed only after the vault copy is confirmed.
3. Free-space alarm: amber alert under 20% free on the data partition. Under
   10%, shot checks pause. The backup is never affected: the core writes only
   to RAM and the vault.
4. The vault is never cleaned.
5. Sizes and the last housekeeping run are shown in `health.html`.

## 7. Vault attach and identity (core, L1, Rust)

How the core decides whether a plugged-in disk is the vault or a camera card,
and how it keeps the vault's identity and state intact. Guided by the user the
first time; automatic after that.

### Classification when a disk appears

**Rule 1: a vault is active → every new disk is a camera card. No question.**
- One exception, decided by the core: a disk that carries a vault marker is
  never backed up as a card ("Second vault ignored"), so a whole vault is never
  copied into the active one.

**Rule 2: no vault active →**

| # | Check | Result |
|---|---|---|
| 1 | Known vault (marker + matching filesystem UUID)? | **Adopted automatically** (boot, loose cable, UAS drop-out, no screen needed) |
| 2 | Known camera card (card ID in the registry)? | **Camera card.** Waits for a vault ("Insert the vault"), then backs up |
| 3 | Anything else | **Ask the user**: Vault or Camera card |

This covers the two real situations: a card arrives before any vault, and the
vault is being replaced (including by a smaller disk).

**Size is the suggestion, not the decision.** The question pre-highlights the
likely answer; the user decides.

| Situation | Suggested | Indicator shown with the question |
|---|---|---|
| Size ≤ 512 GB (`VAULT_MIN_SIZE`) | Camera card | "512 GB or smaller: usually a camera card" |
| Size > 512 GB, empty | Vault | "Empty disk" |
| Size > 512 GB, other files | Vault | "Disk has 120 GB of files" |
| Has camera files (`DCIM`) totalling > 512 GB | Vault | Info: "Has 740 GB of camera files, more than any card holds. Probably copied files" |
| Has camera files totalling ≤ 512 GB | Camera card | **Amber warning**: "This looks like a camera card. Choosing Vault will write to it" |

- Indicators are warnings, not blocks.
- Choosing **Vault** writes to the disk, so it needs a **double-tap**.
  **Camera card** is one tap (read-only, harmless).
- Both arrive together with no vault active (e.g. power-on with a new vault and a
  card): two questions, shown one after the other.

### Camera card identity

Camera-agnostic: the code never depends on a camera make or model.

**Card ID = filesystem type + volume serial number + partition size in bytes.**
- The volume serial is part of the exFAT/FAT standard and is written anew by
  every format, on any camera or computer. Linux reports it as the filesystem UUID.
- Type and size make an accidental match between two cards' serials harmless.
- The volume label is **not** part of the ID (it can be renamed without
  formatting); it is shown on screen only.
- Same ID = same card format: the process continues (only new files copied).
  Formatted card = new ID = new card, new folder.

**Card registry** (boot card): card ID, label, size, first seen, last backup,
and which vaults hold its folder.

| Vault active? | Card ID known? | What happens |
|---|---|---|
| Yes | Yes | Continue: only new files are copied and verified |
| Yes | No | **Camera card.** Registered, full backup. No question |
| No | Yes | Camera card. Waits: "Insert the vault" |
| No | No | **Ask the user**: Vault or Camera card |

### Asking the user (core ↔ screen)
1. The core posts a **question** in `status.json`: question ID, disk name, label,
   size, camera-file total, options, indicator. The disk name flashes on screen.
2. The screen (L3) shows it and relays the tap: `fo-ctl answer <question-id> <option>`.
3. The core checks the answer (same disk still present, question still open,
   option was offered), then acts.
4. **No answer never means a default.** The disk waits, untouched. Several
   questions are shown one after another.
5. **Disk pulled before an answer:** the question is cancelled; a late tap is
   rejected (ID no longer open).
6. **Answers are remembered**, so each disk is asked about once:
   Vault → marker written on the disk; Camera card → its card ID stored in the
   registry on the boot card (nothing is ever written to a card).
7. **Every answer is logged** (when, which disk, which option, which indicator was shown).

- `VAULT_MIN_SIZE` (default 512 GB) only sets the suggestion.
- **Enrolling** writes the marker atomically (temp file, fsync, rename): vault ID,
  enrollment date, filesystem UUID. The **vault holds its own identity**; the boot
  card only mirrors it, so a reflashed boot card loses nothing.
- **Identity = marker ID + filesystem UUID.** A reformatted vault always gets a new
  UUID, so it is always a new vault.
- **No screen:** a known vault is adopted automatically and backups run. A
  question needs the screen; until it is answered nothing is written to the disk.

### Vault removed and re-attached
- Vault removed: the vault slot is empty. Any backup in progress goes red.
- **The same vault coming back** (loose cable, UAS drop-out) is re-adopted silently.
  An interrupted backup retries.
- Until a vault is active again, any new disk goes through Rule 2.

### Known vault: what the core checks on every attach
- **Quick check (seconds):** marker + UUID, then the file list (path, size,
  modification time) against the boot card index.
- **Full hash check:** only on RE-VERIFY, or when the quick check finds a verified
  file whose size or time changed.

| Change found | Core's response |
|---|---|
| Files removed (moved to the NAS) | Drop their records and thumbnails. No alarm |
| Files added that the rig never verified | Marked "not verified by rig". Never counted as backups |
| Files a Mac writes on exFAT (`._*`, `.DS_Store`, `.Spotlight-V100`, `.fseventsd`, `.Trashes`) | Ignored. No alert |
| A verified file whose size or time changed | **Integrity alert.** No longer "verified" until re-verified |

### Registry and thumbnails
- The **registry** (vault identity, a few KB per vault) on the boot card is never purged.
- **Thumbnails** are purged oldest-first, file by file, by housekeeping.
- On attach, only missing thumbnails are rebuilt. A vault returning after 3 months
  keeps its identity and history whether housekeeping removed none, some or all
  of its thumbnails.
- A known vault with no boot card record (reflashed boot card) is re-registered
  from its marker, then thumbnails are built.
- The core owns identity, registry, integrity and thumbnail validity. Drawing the
  thumbnail images is a job the core schedules and checks; it is paused during a
  camera-card backup.

### Faults
- **exFAT dirty flag alone** (normal after unplugging without shutdown): mount
  normally, run the quick check, amber "Vault was unplugged without shutdown".
- **Real errors** (read errors, unreadable folders): no automatic repair (a repair
  can delete file entries). Red "Vault needs repair on a computer"; mounted
  read-only so review still works.
- **Unplugged during setup or rebuild:** the marker write is atomic; thumbnail
  builds resume where they stopped.

## 8. Backup run, settings and users (core, L1)

### Setup file: users and settings
- **One setup file** (`ogbpi.toml`, on the boot card data partition), written at
  install or edited by the owner over SSH. It holds **user profiles** and the
  **settings** (folder naming tokens, policies, `VAULT_MIN_SIZE`, ...).
- **The core and L3 only read it.** Nothing on the screen edits it.
- **Config page (web, edits `ogbpi.toml`):**
  - Reached **only through SSH**: it listens on the Pi's localhost, never on
    Wi-Fi or the hotspot. From a Mac: `ssh -L 8080:localhost:8080 <user>@<pi>`,
    then open `http://localhost:8080`. The SSH key is the login; no password or
    HTTPS needed. A phone SSH app with port forwarding works the same way.
  - Started on demand (systemd socket activation): no idle battery cost.
  - L4 Python. It **never writes the file**: it submits the edited config with
    `fo-ctl config apply`. The core validates it, replaces `ogbpi.toml`
    atomically, keeps previous versions (boot card, housekept) and logs the change.
  - The core owns the list of settings and allowed values and serves it with
    `fo-ctl config schema`; the page renders forms and dropdowns from it, so new
    settings appear without page changes. Validation errors are shown on the page.
  - Changes take effect at the next run, never in the middle of a backup.
- The core validates it at load: only known keys and allowed values. An invalid
  file keeps the last good one and raises a health alert. User names are cleaned
  to safe characters; no free text ever becomes a path.
- Out of the box: one user, "Owner", and the defaults below.

### Users and card owners
- Each **photo** has an owner, stored as data in `.offload/owner.jsonl` in the session
  folder (append-only).
- **Folders on the vault stay neutral** (no user in the path), so correcting a
  wrong owner is a new record, never a file move.
- How photos get their owner: chosen on screen at each insert (below).

### Sessions and photo owner
- **Every insert with new files creates a session folder** on the vault holding
  only those new files, with the card's folder structure kept. No new files → no
  folder, just green.
- **The session folder is the user's unit: it is what moves to the NAS.** It is
  self-contained: photos, `.xxh128` manifest, owner (`owner.jsonl`), and (later) the tags, marks
  and location sidecars for those photos. Nothing a session needs lives outside it.
- **Import by session at home:** plug the vault into the Mac or NAS, open
  `DUMPS/`, import each session folder as a unit.
- **`SESSION.txt` (visible)** in every session folder: owner, card label and ID,
  insert time, file count and size, verified status, and the manifest check
  command. `.offload/` is hidden on a Mac and folders are never renamed (that
  would be a move), so this is how the owner is visible at import. Rewritten
  atomically when the owner is set; it is metadata, never a photo.
- **`.ogbpi/` is the core's internal index** (vault identity, per-card ledgers,
  recon lists). How the core organises it is the core's business. It stays on the
  vault and is never moved.
- **Owner is per session:** on insert the screen shows the session's photos (from
  the verified vault copies, never from the card) with the profile buttons; one tap
  sets the owner, recorded append-only in the session's `.offload/owner.jsonl`.
  The backup never waits; an unanswered session is "Unassigned" with a reminder.
- Mixed photos within one session are sorted on the NAS, not on the rig.
- **A session moved off the vault while its card is still unformatted:** if that
  card is inserted again, the photos whose vault copies are gone are copied again
  into a new session. The rig can't see the NAS, so it never assumes they are safe
  there. Duplicates are resolved on the NAS.

### Backup run
**Before writing anything**
1. Queue: one card at a time; others show "waiting".
2. Lock the card: `blockdev --setro`, then a read-only mount. Failure → red "Can't read card".
3. Freeze background work (shot checks, thumbnail jobs).
4. Pre-flight: vault mounted read-write, marker OK; log `get_throttled` and CPU temperature.
5. Scan the card: every file and folder, nothing filtered, with size and
   modification time. An unreadable folder → red (everything can't be guaranteed).
6. Plan: a file is skipped only if it is in the card ledger (`verified.txt`), its
   vault copy exists, and size and time match (2 s tolerance for FAT). Everything else is copied.
7. **Space check:** if the plan needs more than (vault free − `VAULT_RESERVE_GB`),
   refuse before writing anything: red "Vault full: needs 84 GB, has 40 GB".

**Copy (two stages at the same time)**

8. Stage A, read once: card → `.<name>.fo-part` on the vault, xxh128 in the same
   pass, fsync. The card's modification time is kept.
9. Stage B, prove it: read the `.fo-part` back bypassing the page cache, hash,
   compare. Match → atomic rename, then append to `verified.txt` and the manifest
   (each fsynced). Mismatch → remove the `.fo-part`, copy once more from the card.
   Stage A works on file N+1 while stage B checks file N.
10. **CARD DONE:** when stage A has read the last byte, the card is unmounted and
    the screen goes amber "CARD DONE – you can remove it".

**Verdict**

11. Green only if every file found in step 5 is in `verified.txt`, with zero errors.
12. Wrap-up: power flags (a dip is a warning, not red), run log, history line,
    manifest, LED, `status.json`, unfreeze background work.

### Backup run policies
| Situation | Policy |
|---|---|
| **Same file name, different content** (card file differs from its verified copy) | Copied into the new session folder, so it can't clash. **Amber alert**, since it is unusual |
| **Some files fail** | **Finish all the other files**, then red with the failed names. Failed files go on the card's **recon list** (`.ogbpi/cards/<card ID>/recon.json`, also shown on screen and in `health.html`). The next time that card is inserted, recon files are retried first and land in that insert's session folder. The card stays "DO NOT FORMAT" until its recon list is empty |
| **Vault space** | `VAULT_RESERVE_GB` (default 10 GB, a setting) is never written into, so the vault is never filled to the brim. The vault-space indicator is always on screen: **red** when the card has more to write than the vault can take above the reserve; amber when the space forecast says it will soon. The core also checks during the run and stops red if free space falls to the reserve |

**Interruptions**
| Event | Result |
|---|---|
| Card pulled during stage A | Red "Card removed". Files already verified stay verified; reinserting continues. Pulling after CARD DONE is expected: no alert |
| Card pulled after the verdict | Green and Vault full go back to Home (the "Last card" line keeps the result); their alerts go with the card. Red stays until Home is tapped; then a red alert "Card X: DO NOT FORMAT …" stays (it can't be dismissed) until that card backs up green |
| **Swap the vault** (full, or backing up someone else to their own disk) | **Eject vault** (Menu, and on the Vault full screen; double tap; not while copying) stops the vault check and shot checks, flushes and unmounts, then the screen says "Vault closed · SAFE TO UNPLUG". Cards still in wait for the next vault; one that didn't finish (vault full, failed) is tried again there, a green one isn't copied again. The next disk is handled as always: a known vault is taken back, a new one is asked about. The ejected vault isn't taken back until it is unplugged and plugged in again. Over SSH: `sudo fo-ctl vault eject` |
| Read-back fails after the card was removed | That file goes on the recon list: "Re-insert card to finish" |
| Vault pulled | Red. When the vault returns it is re-adopted and the card retried |
| Power cut | Next run: leftover `.fo-part` files are removed (the only removal on the vault), a torn last line in `verified.txt` is ignored, and those files are copied again |

### Re-verify
Two kinds, both read-only comparisons with the hashes recorded at backup.
Nothing is copied unless a vault copy turns out to be damaged.

**1. Re-verify card (manual: RE-VERIFY button, card inserted, via `fo-ctl reverify`)**
- Runs like a backup: same queue, card locked read-only, background work frozen,
  amber **RE-VERIFYING** with progress by bytes.
- Card and vault are read at the same time (separate USB buses; vault read
  bypasses the cache). Each file is compared three ways: card, vault, recorded hash.

| Card vs record | Vault vs record | Meaning | Result |
|---|---|---|---|
| match | match | All good | Green **RE-VERIFIED** |
| differs | match | Card degrading; vault copy good | Amber card-health alert; still safe to format |
| match | differs | Vault copy damaged | Red. Good version copied from the card into a **new session**; bad copy recorded in `.offload/damaged.jsonl` (one line per finding), never deleted |
| differs | differs | Both differ | Red; on the card's recon list |

- New files on the card are not part of re-verify: "New files on card: run backup".
- Files deleted in the camera: info only.
- Pulled mid-way: stops, nothing changes, logged as "incomplete".
- A failed re-verify revokes "safe to format" for that card.

**2. Vault health check (automatic, overnight)**
- **Trigger (option A):** runs when the rig is left on inside the overnight window
  (`VAULT_CHECK_WINDOW`, default **02:00–04:00**, a setting): a time the rig is
  normally unused. Charging the bank overnight is the owner's choice; the rig does
  not detect it. (A later option: run only when a wall supply is detected, if
  that proves reliable.)
- **Runs alongside browsing:** pinned to **one CPU core** (systemd `CPUAffinity`),
  lowest CPU priority, idle disk priority on the vault. The screen app always
  wins; browsing mostly reads the boot card's preview cache, a different device.
  Estimate: 10–20% of one core, ~2–3 W extra (to be measured).
- Reads the vault only, low priority, comparing every copy with its session's manifest.
- **Resumable:** last-checked time kept per file; least recently checked first,
  so a full vault can be covered over several nights.
- **Stops** at the end of the window or on an undervoltage flag. **Pauses** when
  a card is inserted (the backup takes the vault at full speed) or when the CPU
  is hot; resumes afterwards if still inside the window.
- **Powers off when done** (saves the bank).
- Results: amber/red alert on screen at the next start, `health.html`, and each
  session's `.offload/`. A damaged copy goes on its card's recon list
  ("Re-insert card X"); the good copy then goes into a new session, the bad one is
  recorded, never deleted.
- Estimate: about 45–60 min and ~6 Wh per 1 TB, so a full vault usually fits in
  one window (to be measured).

### Flight mode (`fo-ctl flight on|off|restore`)
- **On:** `rfkill block all` (Wi-Fi and Bluetooth). Ethernet and USB unaffected.
- **Confirmed:** the core reads the radio state back. ✈ is always shown on screen
  while on. If the radios are not confirmed off: red alert "Flight mode NOT confirmed".
- **Persists across reboots:** stored on the boot card data partition and restored
  at boot by a unit that runs **before** NetworkManager and Bluetooth start, so the
  radios never flash on. systemd's own rfkill restore is disabled.
- **Fail-safe:** if the saved state can't be read, flight mode comes up **ON** (a missing
  file too, e.g. before the data partition is mounted; `install.sh` saves OFF once
  so a fresh rig has its radios on for setup). A radio whose driver loads late is
  caught by a udev rule that applies the saved setting at once.
- In flight mode the phone page and SSH over Wi-Fi are unavailable.
- **Not from the mirror:** the mirror cannot turn flight mode ON (it would cut
  itself and Wi-Fi SSH); only the rig's own screen or `fo-ctl` can.
- **Way back in without a cable:** an empty file named `flight-off` on the boot
  card's FAT partition (put the card in a Mac) saves flight mode OFF at the next
  start; the file is then removed.

### Shutdown
**One clean sequence for every route** (screen button, Pi power button,
`sudo poweroff`, overnight check finishing, idle shutdown). It runs as a step
before the system shuts down, so no route can skip it:
1. Stop accepting new cards.
2. Stop background jobs (shot-check results saved per frame).
3. Publish waiting marks and tags to the vault (up to ~10 s).
4. Write logs and health.
5. Unmount the card; sync and unmount the vault.
6. LED off; screen: "Safe to unplug when the screen goes dark".
7. Power off. `POWER_OFF_ON_HALT=1`: near-zero draw, screen dark.

- **During a backup or re-verify:** double-tap "Backup running. Stop it and shut
  down?". Forced: the run stops cleanly, the verified list is saved, the card is
  marked interrupted (not safe to format); the next insert continues.
- **Bank dies or cable pulled:** the power-cut path (recoverable).

**Safe shutdown is independent of the screen.** It is run by `fo-core` and
systemd; the Pi's power button, idle shutdown, the overnight check finishing and
`sudo poweroff` all use the same sequence, with or without a working screen app.

| Disk | Protection at shutdown |
|---|---|
| Camera card | Read-only at block level and mounted read-only: shutdown can't harm it |
| Vault | Run stopped cleanly, files fsynced, `sync`, unmounted **before** power is cut |
| Boot card: OS | Read-only (overlayfs) |
| Boot card: data | ext4 with journal, unmounted cleanly by systemd |

- **Vault won't unmount** (stuck USB link): wait up to 60 s, then remount it
  read-only (flushes everything) and power off. The quick check runs next attach.
- **Headless signal:** the green LED shows a distinct shutdown pattern, then goes
  dark. **Screen dark and LED off = safe to unplug.** `POWER_OFF_ON_HALT=1` then
  cuts the board's power.
- **LED patterns** (green ACT LED, set by the core):

| Pattern | Means |
|---|---|
| Slow blink (0.5 s on / 0.5 s off) | Backup or re-verify running |
| Short blip every 2 s | Card done: remove it (vault still finishing) |
| Solid | Last result verified: safe to format |
| Fast blink (0.1 s) | Failed: do not format |
| Double flash, then off | Shutting down; off = safe to unplug |

- **Limit:** a cable pulled during a write can never be zero-risk on exFAT (no
  journal). Per-file fsync, atomic renames, append-only lists and the next run's
  checks mean nothing is lost, but the run must be redone.

### Power profiles: when the rig sleeps and when it stays awake
The rig has no "sleep": it is on or powered off, and a powered-off Pi can only be
started by someone at it (power button or replugging). So the rules are about
when it may power itself off. **Field unless you switch it to test bed, and the
switch only exists while the mirror is on.**

| | **Field** (default; always with the mirror off) | **Test bed** (mirror on and "In field" switched off) |
|---|---|---|
| Idle shutdown | After `idle_shutdown_min` (15) with nothing going on | **Never** |
| After the overnight vault check | Powers off | Stays on |
| Switch | "In field" chip next to the flight icon, shown only while the mirror is on; double tap. To Test bed: from the mirror too. **Back to In field: only on the rig's own screen** (or `fo-ctl infield on` over SSH) | Same chip reads "Test bed" (amber) |
| Back to field | — | Chip back to "In field", mirror off (`sudo ogbpi-maint mirror off`), a reboot, or flight mode on (which also sets "In field" on) |
| Shown | — | Amber "Test bed" chip in the top bar (no alert: it could not be dismissed); Settings shows it |

The switch is saved (`infield.json`, missing = in field). It only takes effect
with the mirror on, so turning the mirror off is always "back to natural
behaviour". Closing the laptop does not turn the mirror off. No screen lock: the
mirror is reachable only from Tailscale devices and paired home devices, and theft
is an accepted risk.

**Field: what keeps it awake** (the idle timer restarts while any is true): a
backup, re-verify or queued card; the vault check running; a background program
reporting busy; an open SSH session (OpenSSH or Tailscale SSH); the config page
open (it closes itself after 10 idle minutes); a touch on the screen. Just
looking at the screen does not.

**Who can power it off:** the rig's own Power button (double tap) and `sudo
fo-ctl shutdown` over SSH, always; the idle timer and the end of the vault check
in field only. **The mirror never can**, and it can't turn flight mode on: either
would leave nobody able to reach the rig.

**Guard rails:** the mirror is off after every reboot (`/run` is in RAM) and while
flight mode is on, so the field rules return by themselves; flight mode on also
sets "In field" on, so the test bed can't come back on a trip.

**The screen app stays alive** on its own: systemd restarts it if it stops;
fo-health restarts it if its heartbeat stops (3 times in 10 minutes, then the Rust
fallback screen shows the backup result).

Every power-off the core decides is written with its reason to
`/var/lib/ogbpi/core.log`, which survives reboots (the journal is in RAM). Every
5 minutes the core also writes a sign of life (`alive.json`); at the next start it
logs `previous_boot` with how long that boot ran and whether it ended cleanly or
lost power (battery runtime, after the fact):
`grep previous_boot /var/lib/ogbpi/core.log | tail -3`.
`idle_shutdown_min = 0` from older setup files is read as 15 (with an alert).

### Vault layout
```
VAULT/
  .ogbpi/vault.json
  .ogbpi/...                                          core's internal index (identity, card ledgers, recon): stays on the vault
  DUMPS/<YYYY-MM-DD_HHMM>_<label>_<short card ID>/   one folder per insert (session): moves to the NAS
    DCIM/...                                         only the new files, card structure kept
    SESSION.txt                                      visible summary: owner, card, time, counts, verified
    .offload/manifest.xxh128, owner.jsonl
  _logs/history.tsv, runs/<run log>, health.html, health.log
```

## 9. fo-ctl: the gate (L2, Rust)

The only way the Python layer can ask the core to act.

### How it is called
- **`fo-core`** is one long-running Rust program (root) that holds all core state
  (vault, queue, questions, sessions). udev only tells it "a disk appeared".
- **`fo-ctl`** is a small client that sends a command to `fo-core` over a **local
  Unix socket** (not reachable from any network).
- `fo-core` checks **who is calling** (the OS reports the caller's user ID) and
  allows only the commands that caller may use.
- **No `sudo`**: nothing in the Python layer ever runs as root; it can only ask
  from a fixed list, and the core decides. (Replaces the handover's "sudo with
  fixed verbs". Purpose: limit what a bug or an attacker in the Python layer can do.)
- `fo-health` stays a separate program, so the watcher doesn't depend on what it watches.

### Commands
| Command | Used by | The core checks | Effect |
|---|---|---|---|
| `status` | anyone | none | Read-only status |
| `answer <question> <option> [--confirm]` | screen | Question open, disk present, option offered. **Vault needs `--confirm`** (the double-tap is enforced by the core too, so a screen bug or a bump can't write to a camera card) | Classifies the disk |
| `set-owner <session> <user>` | screen | Session exists, user in profiles | Appends to `owner.jsonl`, rewrites `SESSION.txt` |
| `reverify` | screen | Card inserted, nothing else running | Queues a card re-verify |
| `flight on\|off` | screen | none | Radios off/on, confirmed by read-back |
| `flight restore` | boot unit (root only) | none | Applies the saved state |
| `shutdown [--force]` | screen, power button | `--force` needed while a run is active | Clean shutdown sequence |
| `publish` | shot checks, review, geotag | Schema valid; only sidecar/JSON files; only inside the matching session folder; **never replaces a photo**; respects the vault reserve | Copies Python outputs from the boot card to the vault |
| `config schema` | config page | none | Settings list and allowed values |
| `config apply <file>` | config page | Only known settings and allowed values | Replaces `ogbpi.toml` atomically, keeps the old version |

- No manual "check vault" command: the overnight check, logs and alerts cover it.

### Rules for every command
- **There is no delete, move or format command, and no way to build one.** The only
  removal on the vault is the core's own `.fo-part` cleanup, which no command can trigger.
- **Every call is logged:** caller, command, arguments, result.
- **JSON output, clear exit codes, versioned protocol.**
- **`fo-core` down:** `fo-ctl` fails loudly and `fo-health` reports it.

### Alerts and push notifications
- On screen and in `health.html`: P0 (the main alert channels).
- **Push notifications to the phone: P1.** The rig has no SIM, so alerts queue and
  are sent when it is online (Opal router, home Wi-Fi) and flight mode is off.
  Service to decide (for example ntfy or Pushover).

## 10. L0 System (Pi setup)

Items marked **(device)** can only be confirmed on the owner's Pi.

### OS and boot card
- **Raspberry Pi OS 64-bit Lite, Trixie (Debian 13)**, no desktop (changed from Bookworm on 9 Dec 2026: Trixie is the current release with full security support; the code runs on Python 3.13 as tested). The screen app draws
  straight to the display. Deployment and fixes over SSH.
- Partitions on the 64 GB boot card:

| Partition | Size | Mode |
|---|---|---|
| boot (FAT) | 512 MB | read-only in field mode |
| root (OS) | ~47 GB | **read-only** (overlayfs) in field mode |
| **data** (ext4) | **16 GB** | read-write, power-cut safe, `noatime` |

- The installer stops Pi OS from growing root over the whole card and creates the
  data partition. One prep step on the Mac before first boot. **(device)**: exact
  Trixie first-boot behaviour.
- **Maintenance mode** for updates: SSH-only script `ogbpi-maint on|off` (turns the
  read-only OS off/on; reboot each way).

### Firmware and power
| Setting | Why |
|---|---|
| `usb_max_current_enable=1` | Enough USB current for reader + SSD on the bank. Verified with the FNB58: `get_throttled` = `0x0` under a full dump |
| `dtparam=rtc_bbat_vchg` **absent** | The CR2032 is not rechargeable. The installer checks it is absent |
| EEPROM `POWER_OFF_ON_HALT=1` | Near-zero draw after shutdown |
| Screen overlay (Cytron DS-TFT-3.5) | **(device)** |
| Active Cooler | Nothing to set; firmware controlled |
| CPU governor | Performance during a dump (set by the core), power-saving otherwise |
| UAS quirk for the GeIL | Empty; filled in only if the GeIL drops out under load. VID:PID **(device)** |

### Services (systemd)
| Service | Runs as | Notes |
|---|---|---|
| `fo-flight-restore` | root | Applies flight mode before networking starts |
| `fo-core` | root | Always restarted; systemd watchdog (120 s: a slow USB drive can hold a write for tens of seconds); runs the clean shutdown sequence when stopped. If it was killed instead, the next start first releases the mounts it left, then takes the disks back. A disk that is still mounted is never locked read-only. Vault log writes happen outside the core's state lock |
| `fo-health` | root | Separate; systemd watchdog |
| `fo-screen` | user `ogbpi-ui` | Restarted on failure |
| `fo-checks` | user `ogbpi-ui` | Lowest CPU and disk priority; frozen by the core during dumps |
| `fo-config-web` | user `ogbpi-ui` | Socket-activated, localhost only |

- udev only notifies `fo-core` that a disk appeared or left. Nothing automounts.
- Overnight vault check and idle shutdown are scheduled inside `fo-core`.

### Reliability and housekeeping
- Hardware watchdog: the Pi reboots if systemd itself hangs.
- Journal in RAM only (32 MB cap). Crash dumps off. Automatic updates and other
  background timers off.

### Network and security
- SSH key-only; password login off.
- Firewall: all inbound blocked except SSH (the P1 web page adds its port later).
  It replaces only its own nftables table, so Tailscale's rules survive; UDP 41641
  is open for Tailscale direct connections.
- **Screen mirror** opens its own port only while it is on (see §12):
  `sudo ogbpi-maint mirror on [port]` (default 8090) writes `/run/ogbpi/mirror.json`
  with a 6-digit one-time code, adds the port to the firewall set `mirror_ports` and
  prints the link. **Devices on the owner's Tailscale network need no code**
  (Tailscale already authenticated them). Any other device (home Wi-Fi) enters the
  code once; it becomes a long-lived cookie and the device is **remembered** across
  mirror off/on and reboots (hashes in `/var/lib/ogbpi/screen/mirror-paired.json`;
  `ogbpi-maint mirror forget` clears them). `mirror off` or a reboot closes the
  port. Never while flight mode is on.
- **Config page**: localhost:8080 only, reached through an SSH tunnel; the SSH key is
  the login. It sends the edited file to the core (`config-apply`), which checks it.
- **Bluetooth off** (service disabled). Turned on only if a later feature needs it.
- Network priorities (P1): Opal > phone hotspot > home Wi-Fi > fallback hotspot
  "FieldBackup" after ~30 s.

### Users
- System user `ogbpi-ui` (no fixed uid), in `video` and `input` only (screen and touch).

### Time and time zone
- **Time:** the system runs on **UTC**. RTC (CR2032) through power-offs; network
  time corrects it when online.
- **Time zone: set automatically**, from the first available source:
  1. **GPS position** (fenix track import now; ESP32 logger or built-in GPS later),
     looked up in an offline time-zone boundary map.
  2. **Camera time-zone offset** from the EXIF of the first new photo of a dump
     (standard field; as good as the camera's own zone setting).
  3. **Public IP lookup** when online. Sends the rig's public IP to an outside
     service, so **off unless the owner enables it**.
  4. Last known zone.
- The screen always shows the zone and its source ("IST · from watch track").
- **The zone never affects backup logic.** The core works in UTC; the zone only
  changes what is shown and how new session folders are named. Existing folders
  are never renamed.
- **Clock clearly wrong** (RTC battery missing or flat, the Pi was unplugged, and
  no network time yet): amber "Clock not set", shown while the RTC reads before
  2026 and network time has not synced; it clears by itself once Wi-Fi sets the
  clock. (Not built yet: folder names falling back to the photos' own times.)
- **RTC battery:** a CR2032 in a holder with the 2-pin JST-SH plug (charging off,
  as the installer checks). The official ML-2020 is rechargeable and would need
  `dtparam=rtc_bbat_vchg=3000000` instead. Either lasts years: the clock draws
  from it only while the Pi is unplugged.

### Later (P2)
- **PhotoVault on a TV:** a full-screen browser on HDMI (no desktop needed) over
  Tailscale, so the phone stays free. To be decided.

## 11. Lifecycle: vault, boot card and NAS

The vault is not a permanent library. It is a working buffer that lets camera
cards be rotated in the field and lets the Pi be used for review. Photos end up
on the NAS; the vault is then reformatted and reused.

1. **Vault identity and attach:** see §7.
2. **The boot card is a cache of the current vault, nothing more.** Every record
   (check results, index, thumbnails, marks waiting to publish) is tagged with
   the vault ID. It is valid only while that vault is mounted **and** the file
   exists on it.
3. **Reconcile on every mount.** When an enrolled vault is plugged in, `fo-health`
   compares the boot card index with the vault. Records for missing files are
   dropped and their thumbnails cleared (boot card housekeeping). Files that left
   the vault are not failures and raise no "unaccounted for" alarm.
4. **Never display what isn't there.**
   - No vault mounted: the screen shows "No SSD" and no library view.
   - Before drawing any photo or thumbnail, the screen checks the file exists on the vault.
   - Thumbnails are keyed by vault ID, path, size and modification time.
5. **Swapping vaults.** Plugging a vault back in rebuilds its boot card state from
   the sidecars on that vault. A wiped vault is simply a new vault.
6. **Marks and tags are published to the vault within ~10 s** by `fo-ctl`, as
   sidecars, so they travel to the NAS with the photos.
7. **Backup run history stays on the boot card** (dates, cards, counts, verdicts)
   and survives vault swaps. It holds no images or file references, so it can't
   show anything that no longer exists. The vault also keeps its own history.
8. **A camera card already backed up to an earlier vault** is copied again in
   full to a new vault. This is correct: the new vault doesn't hold it.
9. **Formatting the vault at home is the point where the rig's protection ends.**
   The `.xxh128` manifests travel with the photos so the NAS copy can be proven
   complete before the vault is formatted (see the home check in §13).

## 12. L3: screen shell and apps (Python)

The screen is a **shell** that hosts **apps**. New features arrive as apps; the
core never changes for an app.

### The shell (`fo-screen`)
Owns everything that must always work:
- the display, touch, backlight, top bar, status pane, nav and the lock while busy;
- the safety screens: Home, disk question, owner picker, run progress, verdicts,
  alerts strip, shutdown;
- reading `status.json` and sending actions through `fo-ctl`.

### Apps
- Each app is a folder with an **`app.toml`** manifest:
  - name, version, title, icon, Menu entry
  - its screens (entry points)
  - status lines it adds to the status pane (e.g. `Logger · synced 14:05`)
  - an optional background service (its own systemd unit, user `ogbpi-ui`, with a
    health contract as in §5)
  - the `fo-ctl` commands it needs, and the kit version it was built for
- Built as apps on the same kit: Photos, History, Alerts, System, Settings (view),
  GPS logger, later Review and Location.
- **Apps run inside the shell process, guarded:**
  - an app is loaded only when opened; if it fails to load, its Menu entry is greyed
    with the reason, and the shell carries on;
  - an error in an app closes its screen, returns to Home, raises an amber alert
    ("Photos app failed: reason") and is logged; 3 failures in 10 minutes disables
    the app until restart (health FAILED);
  - an app that **hangs** freezes the shell's heartbeat, so `fo-health` restarts
    `fo-screen` (a few seconds) and marks that app suspect. Backups are never
    affected: the screen is not in the backup path, and the Rust fallback screen
    still shows the verdict.
- **Widget kit:** apps draw only through the kit (bar rows, stat grid, lists,
  thumbnail grid, buttons, double-tap confirm) and only in the status and action
  panes. They cannot draw the top bar or nav, or bypass the lock.

### Screen mirror (a permanent part of the shell)
The shell has **three outputs for the same screen**: the real 480×320 screen,
HDMI (enlarged) and the **mirror**: the live screen in a tablet or phone browser
over Wi-Fi, taking taps. It is built into the shell, not a separate test tool, so
**every app and every new feature appears in the mirror with no extra work**.
Main use: developing and testing new features from the tablet.
- Same rendering for all three outputs; a tap from the mirror is handled exactly
  like a touch. The same rendering also gives PNG snapshots for automated screen tests.
- **Off by default.** Turned on over SSH (`ogbpi-maint mirror on`), which prints a
  one-time code to open the page. **Off again at every reboot**, and off while
  flight mode is on.
- Local network only, never over the internet.

### App rules
- An app never writes to the vault. It writes to its own folder on the boot card
  data partition; anything for the vault goes through `fo-ctl publish` with a schema.
- An app that needs the system to act gets a **new `fo-ctl` command** (L2); the
  core is not changed for it.
- Install over SSH: `ogbpi-app install <folder>` (in maintenance mode, as the OS is
  read-only) checks the manifest, kit version and required `fo-ctl` commands, and
  refuses if any is missing. Also `ogbpi-app list | disable | remove`. Removing an
  app keeps its data folder until housekeeping or `--purge`.

## 13. Still open
See the handover's open questions (NAS, PhotoVault ingest and XMP, final tag
list, sample NEFs, fenix variant, itinerary, screen overlay, GeIL bridge chip,
ESP32 handover), plus:
- **NAS reads exFAT?** Depends on the NAS make and model (open question 1). If not, import from the Mac.
- **Push notifications (P1):** which service.
- **Home check (proposed P1):** a small script, run on the Mac or NAS, that checks the NAS copy against the `.xxh128` manifests and answers "all N files present and identical: safe to format the vault".
- **Questions when the screen app is dead:** should the Rust fallback screen also show the question (left half Vault, right half Camera card)? Proposed, not yet agreed.
- **Desk test:** format a card in each camera and confirm the card ID changes (expected by the filesystem standard; verified, not assumed).
- Benchmark on the Pi: copy speed, start times, screen redraw (confirms §1's estimates).
- The bash prototype in `prototype/` (built from the 6 Dec doc before the
  handover): discard, or keep as reference.
- `docs/ARCHITECTURE-v2.md` and `legacy/field-offload/` are not yet in this repo.

## Shot checks, first pass (light)

Built before the 18 Dec trip: the checks that read only the camera's data
(exiftool) and the run history, never decoding a photo. `screen/ogbpi_screen/checks.py`.

| Check | Shown as |
|---|---|
| Manual focus | Amber alert per card; "MF" badge on the grid |
| Camera set to JPEG only (from the camera's Quality setting, never from missing files; a JPEG with its RAW beside it, or shot before that camera's newest RAW, doesn't count) | Amber alert per card |
| Camera clock ahead of the rig (only when the rig's clock is trusted) | Amber alert per card |
| Bursts (3+ frames under a second apart) | "×N" badge on the first frame; count on the grid |
| Frames missing between two cards of one camera (numbers compared within one DCIM folder; files outside DCIM/<nnn> or with no camera model are left out) | Amber alert ("on a card not backed up yet, or deleted in the camera") |
| Card health: read speed down 40% on the same USB speed, or re-reads | Amber alert |
| Space forecast from the last 10 real backups | "~N cards" on the vault bar |

Runs as its own process at the lowest CPU and disk priority, started by the
screen only when nothing is copying, no question is open, no vault check is
running and the rig is under 70 °C; stopped as soon as any of that changes.
Reads the vault only; results on the boot card (`<data>/screen/checks/<vault>/`).
Each finding is raised once.

## Shot checks, second pass (image checks, review, geotag)

Built 12 Dec, same process and same limits as the first pass (lowest priority, only
when the rig is idle and under 70 °C, stopped at once otherwise; saved every 20
photos, so it carries on where it stopped). `imagecheck.py`, `geotag.py`, `marks.py`.

| Check | How | Shown as |
|---|---|---|
| Exposure | The embedded preview, decoded at ~1000 px: share clipped white in the frame (10%) or around the focus point (5%); very dark frame (mean < 30 with a quarter crushed black) | BLOWN / DARK badge |
| Sharpness | Variance of the Laplacian around the AF point (Nikon AF data), else the sharpest area | "Soft" only *relative*: under 40% of the best frame of its burst, or, outside bursts, under 25% of the backup's median (8+ photos). Never an absolute number |
| Shake | Within a burst only: detail kept per direction against the best frame; one direction lost much more than the others (×1.6) | SHAKE? badge (a hint) |
| Best frame | Sharpest frame of each burst that isn't blown | ★ BEST badge |
| Review | Grid "Flagged" filter; viewer Keep / Reject; on the best frame "Reject N soft" (never the best, which is marked Keep) | Marks on the boot card only: `<data>/screen/apps/photos/marks/<vault>/<session>.json`. Nothing on the vault changes, nothing is deleted |
| Zoom | 100% of the embedded full-size preview around the AF point (else the sharpest area) | "100%" in the viewer |
| Geotag | Every `.gpx` in any backup (put it on any card); nearest point within 2 min of the photo's UTC time (camera's OffsetTimeOriginal, else the rig's zone) | Lat/lon in the viewer; count in the grid line |

**Review notes on the vault (item 13, as metadata; no XMP, not using Bridge):** every
finding travels with the photos in `<session>/.offload/review.jsonl`, appended by the
core, one JSON line per note, never rewritten (the last line about a file is the
current one). Never written into the photo files: that would change what was proven.
- `mark`: keep / reject / cleared, at once.
- `checks`, per photo: its files (RAW+JPEG), camera, time taken (UTC), manual focus,
  JPEG only, burst (first frame, size), flags (best, soft, shake, blown, dark), the
  measures (sharpness, per-direction detail, clipping, AF point used) and the place.
- `session`: cameras, camera clock ahead, burst count, and the findings in words
  (manual focus, JPEG only, clock, frames missing before this card).
Check results go once a session is fully measured, then only what changes.

**Zoom.** The rig's touchscreen (ADS7846, resistive) reports one point: no pinch. On the
rig: 100% / 50% of the embedded full-size preview, starting at the AF point, moved with
a one-finger drag (applied when the finger lifts; a touch that moves 20 px or more is
a drag, not a tap). On a phone: the mirror's web server also serves `/photos/` (same
access as the mirror: Tailscale devices or a paired device; needs the mirror on and
Wi-Fi, so not in Flight mode): backups, grid with the badges, Flagged filter, the
full-size preview with the phone's own pinch-zoom, findings and Keep / Reject (kept
like the rig's marks). Only files in a session's manifest are served; read-only.

**Focus at full size.** "Best of a burst" compared frames on a 1000 px copy, where a
miss of a few pixels doesn't show: a burst soft throughout still got a BEST. Now each
photo is also measured on the full-size preview around the focus point: the median
width of its strongest edges (in focus about 2-3 px). Wider than 4.5 px is SOFT, and
the sharpest frame of a burst is BEST only if it passes. 4.5 px is set from synthetic
tests, not yet from real photos. No clear edges at the focus point (sky, bokeh): not judged.

Needs `python3-numpy` (installed by install.sh); without it the light checks still run
and an amber alert says the image checks can't.

