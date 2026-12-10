# Monitoring layer (design, 10 Dec 2026)

Goal: see drift before failure, and keep the record. Not "is it working today"
but "is anything getting worse".

## Signals

| Area | Signals | Early sign it catches |
|---|---|---|
| Power | Input voltage (min per 5 min), board power (avg/max), undervoltage events | Tired bank, bad cable, NVMe pulling too hard |
| Heat | Temperature peak/avg, throttle events, fan speed (if fitted) | Blocked vents, hot weather, failing fan |
| Vault (NVMe) | SMART: wear %, media errors, unsafe shutdowns, temperature | SSD wearing out before data loss |
| Boot card | Bytes written per day, file-system errors, free space | Card wear |
| USB | Link speed per device, resets, disconnects | Loose or bad cables and connectors |
| Copies | Per run: read/write/proof speed, re-copies, read errors | Card or reader going bad; speed trend |
| Per camera card | Errors and speed history by card ID | One card starting to fail |
| Battery | Runtime per charge (`previous_boot`), power during copies | Bank losing capacity |
| Software | Service restarts, watchdog kills, clock lost, boots clean/power lost | Instability |

## Flow

1. Collected by `fo-health` (separate from the core: monitoring can't disturb a
   backup). A 5-minute summary line; an event line at once for anything abnormal.
2. Boot card: `/var/lib/ogbpi/metrics/YYYY-MM-DD.jsonl` and `events.jsonl`;
   30 days kept (~100 KB/day).
3. Copied to the vault `_logs/metrics/` at each vault attach (append-only; the
   vault travels to the NAS, so no network is needed in the field).
4. NAS importer copies them to `telemetry/<rig>/`; a NAS job deletes data older
   than a year. The rig never deletes anything on the vault.
5. Analysis on the NAS: a report first (trends, events per day and per card),
   a dashboard later if wanted.

## Phase 1: built (10 Dec 2026)

- `fo-health` samples every pass (~15 s): temperature, input voltage (EXT5V) and
  board power (PMIC rails), throttle flags, fan rpm, CPU MHz, load, free memory,
  boot-card KB written, boot-card ext4 error count, USB devices and their speed,
  kernel messages matching I/O, USB reset/disconnect, under-voltage, file-system,
  NVMe, watchdog and out-of-memory patterns.
- `{"kind":"summary"}` every 5 min (min/avg/max per reading);
  `{"kind":"event"}` at once: `throttle` (bit changes), `usb_added/removed/changed`,
  `usb_present` (at start), `bootcard_fs_errors`, `kernel` (20 per window, the rest
  counted as `kernel_more`).
- `{"kind":"run"}` from the core after each backup: seconds, MB copied, overall
  MB/s, card read time and MB/s, re-copies, failures, card and vault USB speed,
  vault file system.
- Files: `/var/lib/ogbpi/metrics/YYYY-MM-DD.jsonl`, 30 days kept; copied to
  `<vault>/_logs/metrics/<rig>/` every 15 min when no backup or vault check runs.
- Look: `tail -3 /var/lib/ogbpi/metrics/$(date +%F).jsonl`;
  events only: `grep '"event"' /var/lib/ogbpi/metrics/*.jsonl | tail`.
- Not yet: SMART (with the NVMe), energy per run (from the summaries at analysis).

## Phases

- Phase 1 (before the trip): collector, events, copy to the vault. **Built.**
- Phase 2 (after): NAS import, yearly cleanup, analysis report.

## Open

- SMART through the USB enclosure depends on its bridge chip: check with
  `smartctl` when the NVMe arrives.
- The short-lived `temps.tsv` (core) is replaced by this layer.

## Findings (alerts on the screen)

fo-health turns readings into advice and sends it with its report; the core shows
each finding as an alert with a "what to do" line.

| Finding | Alert | What to do |
|---|---|---|
| Card reader or drive on USB 2 | "<device> is on USB 2 (slow)" | Reseat the cable, or use a blue USB 3 port |
| USB reset in the kernel log | "A USB device reset itself" | Usually a loose cable or weak power |
| I/O errors in the kernel log | "Read/write errors on a drive" | Check its cable; if it repeats, the card or drive may be failing |
| Undervoltage, or input under 4.75 V | "Power dipped" | Charge the bank, or use a shorter, thicker cable |
| 70 °C or more, or slowing down to cool | "Running warm" | Let air reach the vents; keep it out of the sun |
| Boot card file-system errors (red) | "Boot card has errors" | Swap in the spare boot card soon |

A finding clears an hour after its last sign. An amber one can be dismissed; it
stays away until it clears or the cause changes (another device or port), or until
a reboot. This replaces the old 75 °C alert.
