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

## Phases

- Phase 1 (before the trip): collector, events, copy to the vault.
- Phase 2 (after): NAS import, yearly cleanup, analysis report.

## Open

- SMART through the USB enclosure depends on its bridge chip: check with
  `smartctl` when the NVMe arrives.
- The 5-minute temperature peak in `temps.tsv` (core) moves into this layer.
