# OGBpi: User Stories and Screen Map

_Draft for owner review, 8 Dec 2026. Screens follow the agreed layout: a
**status** pane (left), an **action** pane (right, with the nav), and **progress**
bars in the status pane. Phase: **T** = needed for the 18 Dec trip, **L** = later._

## Who

| Who | Context |
|---|---|
| **Owner** (photographer) | Main user: field (jeep, lulls between drives), lodge (evening), home |
| **Second shooter** (son, brother) | Shares the rig and sometimes the cards |
| **Owner at home** | Moves sessions to the NAS, reformats the vault |

## Stories

### A. Setup (home, once)
| # | Story | Phase |
|---|---|---|
| A1 | As the owner, I plug in a new vault and confirm it once on screen, so the rig knows its vault from then on | T |
| A2 | As the owner, I set up profiles (me, son) and settings on the config page over SSH, so the rig knows who can own photos | T |
| A3 | As the owner, before a trip I see the rig's state at a glance (vault, last vault check, clock and zone, flight mode), so I know it's ready | T |
| A4 | As the owner, I add, rename or remove a user on the config page. A removed user disappears from the "Whose photos?" picker, but sessions they own keep their name ("former user"); no file is touched | T |

### B. Dump in the field
| # | Story | Phase |
|---|---|---|
| B1 | As the owner, I insert a card and the backup starts with no input, and I can see within seconds that it started | T |
| B2 | As the owner, I see how far along it is and how long is left (GB, MB/s, time left), so I can plan around the drive | T |
| B3 | As the owner, I know the moment I can take the card back for the camera (Card done) | T |
| B4 | As the owner, I know without any doubt whether the card is safe to format (green) or not (red, with file names) | T |
| B5 | As the owner or second shooter, I tap whose photos these are, without delaying the backup | T |
| B6 | As the owner, if I insert a second card while one is running, I see it is queued | T |
| B7 | As the owner, if I insert a card before the vault, I'm told to connect the vault, and the backup starts by itself once I do | T |
| B8 | As the owner, if the vault can't take the card, I'm told before anything is written, and how much space is needed | T |
| B9 | As the owner, if something goes wrong (card pulled, read errors, vault pulled) I'm told plainly what happened and what to do | T |
| B10 | As the owner, when I re-insert a failed card, the failed files are retried first | T |
| B11 | As the owner, I see warnings (power dipped, rig hot, odd duplicate file) without them being confused with the verdict | T |
| B12 | As the owner, when an unknown disk appears and no vault is connected, I'm asked whether it is a vault or a camera card, with a suggestion and a warning if it looks like a camera card | T |

### C. Review (field and lodge)
| # | Story | Phase |
|---|---|---|
| C1 | As the owner, I browse the sessions on the vault (newest first, owner, count, time) | T |
| C2 | As the owner, I see thumbnails of a session and flip through photos full screen | T |
| C3 | As the owner, I re-verify a card on demand before formatting it if I'm in doubt | T |
| C4 | As the owner, I correct the owner of a session | T |
| C5 | As the owner, I see photos flagged soft or shaky and the best of each burst | T (built 12 Dec) |
| C6 | As the owner, I mark KEEP / REJECT, and reject the flagged frames of a burst in one tap (never the best frame) | T (built 12 Dec; marks on the boot card) |
| C7 | As the owner, I zoom to 100% around the focus point | T (built 12 Dec) |
| C8 | As the owner, I see camera-setting warnings (manual focus left on, wrong image quality) after a dump | T (built: first pass, light checks) |

### D. Rig control
| # | Story | Phase |
|---|---|---|
| D1 | As the owner, I turn flight mode on with a double-tap before a core zone, and I can always see that it is on | T |
| D2 | As the owner, I shut down cleanly and know when it is safe to unplug | T |
| D3 | As the owner, the rig shuts itself down after 15 minutes idle, so the bank isn't drained | T |
| D4 | As the owner, I see alerts (shot checks stopped, vault unplugged without shutdown, clock not set) and what to do about each | T |
| D5 | As the owner, I see the history of dumps (today and the trip) | T |
| D6 | As the owner, I always see vault free space, and am warned before it runs out | T |
| D7 | As the owner, I see the time zone and where it came from | T |
| D8 | As the owner, I see the rig's health: CPU temperature and whether it is slowing down to cool, power dips, fan, and current speed vs expected (card read, vault write). I'm alerted when it is hot or a backup is unusually slow, with the likely cause (heat, slow card, USB link dropped to a slower mode) | T |

### E. Lodge, evening
| # | Story | Phase |
|---|---|---|
| E1 | As the owner, I leave the rig on overnight and the vault is checked between 02:00 and 04:00; next morning I see the result | T |
| E2 | As the owner, I import my watch track and photos get locations and sightings | L |
| E2b | As the owner, I tap **Sync logger** in the Menu; the rig turns Bluetooth on, pulls new data from my paired GPS logger, turns Bluetooth off, and locates my photos. I see the sync status next to the card status | L |
| E2c | As the owner, I pair a new GPS logger once by plugging it into the rig with a USB cable | L |
| E3 | As the owner, I see the rig's status on my phone, and get a push notification on problems | L (P1) |
| E4 | As the owner, I correct a location: pick a place from the list for a session or a sighting, or fix a camera's clock offset and re-match. A new XMP sidecar version is written (published to the vault); the NEF is never touched | L (with geotag) |
| E5 | As the owner, I browse PhotoVault on my NAS over Tailscale and show it on the lodge TV through the Pi's HDMI, so my phone stays free | L (P2) |

### F. Home
| # | Story | Phase |
|---|---|---|
| F1 | As the owner at home, I plug the vault into the Mac or NAS and import session by session, with the owner visible in `SESSION.txt` | T |
| F2 | As the owner at home, I prove the NAS copy is complete before I format the vault | L (P1) |
| F3 | As the owner, a reformatted vault is enrolled as new, and the rig forgets the old vault's previews | T |

### G. When things break
| # | Story | Phase |
|---|---|---|
| G1 | As the owner, if the screen app crashes I still see green/red and that the screen failed | T |
| G2 | As the owner, with no screen at all, backups still run and the LED tells the truth | T |

## Screens

| ID | Screen | Status pane | Action pane | Progress |
|---|---|---|---|---|
| S1 | **Home / Ready** | "Insert a card", today's totals, vault bar, last vault check, last card, zone | Quiet hint, or alerts; nav | Vault space bar |
| S2 | **Insert the vault** (state of S1) | Card waiting, "Connect the vault" | Nav | none |
| S3 | **Disk question** | Disk: size, used, camera files, warning | Camera card (tap) / Vault (double-tap) | none |
| S4 | **Run: Copying** | Card, Copy and Proof bars, files, errors, waiting, vault after this card | Owner picker (thumbnails + profiles); nav | Copy, Proof |
| S5 | **Run: Card done** | Copy 100%, Proof finishing, "don't format yet" | "Remove the card now"; nav | Copy, Proof |
| S6 | **Run: Re-verifying** | Card + vault read, compare | Nav (cancel by shutdown only) | Card read, Vault read |
| S7 | **Verdict: Verified** (full green) | Verified, SAFE TO FORMAT, evidence (card vs vault, shots, errors, owner) | Thumbnails from the vault copy; nav | Vault space bar |
| S8 | **Verdict: Failed** (full red) | DO NOT FORMAT, failed files, recon count | What to do (re-insert to retry); nav | none |
| S9 | **Verdict: Vault full** (red) | Needs vs has, reserve, nothing written | What to do (swap vault); nav | Vault space bar |
| S10 | **Photos: sessions** | Session list (date, owner, count) | Selected session: owner, fix owner; nav | none |
| S11 | **Photos: grid** | Thumbnail grid of a session | Prev/next page, open; back | none |
| S12 | **Photos: viewer** | Full-screen photo (status pane hidden) | Tap left/right for prev/next, back | none |
| S13 | **History** | Runs (time, card, owner, files, verdict) | Filter today/trip; nav | none |
| S14 | **Alerts** | Alert list with what to do | Dismiss where allowed; nav | none |
| S15 | **Shutdown** | "Safe to unplug when the screen goes dark" | none | none |
| S16 | **Fallback** (Rust, screen app dead) | Verdict colour + counts, "Screen app failed: reason" | none | none |
| S17 | **Review** (later) | Burst, flags, best frame | KEEP / REJECT, reject flagged in burst | none |
| S18 | **System** | CPU temperature and trend, slowing-down-to-cool flag, power dips, fan, card read and vault write MB/s vs expected, USB link mode, uptime | Nav | Temperature, speed gauges |
| S19 | **Location** (later, with geotag) | Session/sighting location and source (camera GPS, track, place list) | Pick place, fix clock offset, re-match | none |
| S20 | **Menu** | List of every screen | Open any | none |
| S21 | **Settings (view only)** | Part of System (S18): current settings on its right side | none (editing is on the config page) | none |
| — | **Config page** (web, SSH only, not the screen) | Users (add, rename, remove), settings | Save through `fo-ctl` checks | none |
| — | **PhotoVault on TV** (later, P2) | Full-screen browser on HDMI over Tailscale | TV remote / phone | none |

Top bar on every screen (except S12 and S15): vault free, flight ✈, alerts count,
zone and time, and a **temperature chip** that appears only when the rig is warm
(amber) or slowing down to cool (red). Tapping it opens S18.

## Navigation model

**While the core is working, the screen stays on its progress. Otherwise every
screen is open to browse.** Expected: about 15 + 15 minutes a day of locked time.

- **Locked (fixed on progress):** copying and proof, re-verify, photo scanning
  (shot checks and thumbnails).
- **Still available while locked:**
  - **Flight mode** (✈ chip, double-tap): core-zone rules can't wait.
  - **Shut down** (double-tap; stops the run cleanly).
  - **The run's own actions:** owner picker, disk question, "Remove the card".
- **Not locked: the overnight vault check** (02:00–04:00). It runs alongside
  browsing on one CPU core at the lowest priority, so the screen stays free (for
  example on a night flight).
- **Free (not working):** every screen is reachable through the nav and the Menu.
  When a card is inserted or a question appears, the screen switches to it.
- When a run finishes, the screen shows the verdict; from there everything is
  open again.

Nav (2×2, agreed):

| Button | Opens |
|---|---|
| **Home** | The live screen |
| **Photos** | Sessions → grid → viewer; History as a tab |
| **Menu** | Everything: Photos, History, Alerts, System, Settings (view), Re-verify, Flight, Shut down, About |
| **Power** | Shut down (double-tap) |

- **Flight** is in the Menu; the ✈ chip in the top bar always shows its state and
  toggles it (double-tap).
- **Re-verify** is in the Menu, and also an action on the verdict screens when the
  card is still in.

## Story → screen map

| Story | Screen(s) |
|---|---|
| A1 | S3 |
| A2 | Config page (SSH, not the screen) |
| A4 | Config page; S4/S10 picker reflects it |
| A3 | S1, top bar |
| B1, B2 | S4 |
| B3 | S5 |
| B4 | S7, S8 |
| B5 | S4 (action pane), S7 if still unassigned |
| B6 | S4 (waiting count) |
| B7 | S2 |
| B8 | S9 |
| B9 | S8, S14 |
| B10 | S8, S4 |
| B11 | Top bar alerts, S14 |
| B12 | S3 |
| C1 | S10 |
| C2 | S11, S12 |
| C3 | S6 (started from the nav on S7/S8 with the card in) |
| C4 | S10 |
| C5–C8 | S17 (later) |
| D1 | Nav (double-tap), top bar ✈ |
| D2 | Nav (double-tap), S15 |
| D3 | S15 (same sequence) |
| D4 | Top bar alerts, S14 |
| D5 | S13 |
| D6 | Top bar, vault bar on S1/S4/S7/S9 |
| D7 | Top bar, S1 |
| D8 | Top bar temperature chip, S18, S14 alerts |
| E1 | S1 (last vault check), S14 if problems |
| E2 | Later (geotag screen) |
| E2b | Menu action; status line in the status pane (S1/S4); alerts S14 |
| E2c | Screen message on plug-in ("Logger paired") |
| E3 | Phone page (P1) |
| E4 | S19 (later) |
| E5 | PhotoVault on TV (P2) |
| F1 | `SESSION.txt` on the vault (not the screen) |
| F2 | Home check (P1) |
| F3 | S3 |
| G1 | S16 |
| G2 | LED (no screen) |

## Open for the owner
1. Missing stories?
2. Phase: is anything marked T not needed for the trip, or anything marked L needed?
