# Physical build checklist

Check every row against the enclosure **before printing or cutting**.

## Openings and access

| # | Opening / access | Why |
|---|---|---|
| 1 | Screen window and touch access | Main interface |
| 2 | Power button, 12 mm momentary, normally open, flush or recessed; wired to the Pi 5 J2 header | Start in the field; one press when on = clean shutdown |
| 3 | Power bank charging port (or panel-mount USB-C extension) | Charge nightly without opening |
| 4 | Bank % display and its button (same edge as its port) | Battery level |
| 5 | Card reader slot reachable from outside | Insert cards |
| 6 | Air in and out for the Active Cooler and the 5V5A module fan | The rig slows down when hot (alert at 70 °C) |
| 7 | Pi LED visible (light pipe or small hole) | Off/on without the screen |
| 8 | Access to the boot card and the RTC battery (removable panel) | Spare card swap, battery change |
| 9 | Room for the NVMe enclosure, 5V5A module and short cables | Fit |

## Parts

| Part | Status |
|---|---|
| Pi 5, boot card, power bank (10,000 mAh, 38.5 Wh, 35 W PD), 5V5A PD module | Have / ordered |
| Cytron DS-TFT-3.5 screen, BO-RPI15-3.5 case, Active Cooler, M2.5 standoffs | Ordered |
| NVMe SSD + GeIL USB enclosure (vault) | |
| RTC battery: CR2032 in a holder with 2-pin JST-SH plug (charging off) | To get |
| Cables: module→Pi USB-C rated 5 A; NVMe→Pi USB 3, 10–15 cm | To get |
| USB-C to USB-A adapter for the card reader (if needed) | To get |
| 12 mm momentary push button + 2 wires to J2 | To get |
| Spare boot card (copy of the working one) | To make |
| Card reader for every card type used on the trip | Check |

Optional: panel-mount USB-C for charging, powered USB hub (only if the NVMe power test fails), dry bag.

## Cooling (this build)

- The rig's load is light: it waits on the card and the vault; checksums use a
  fraction of one core at USB speeds. A hot Pi 5 slows down (80 °C, 85 °C), it does
  not fail; the rig warns at 70 °C and records any slow-down in the run result.
- A passive heatsink is likely enough **if the box lets the heat out** (vents, or a
  case that is itself the heatsink). Decide by measuring, worst case first (no
  cooler), then in the closed case:
  `while :; do vcgencmd measure_temp; vcgencmd get_throttled; sleep 10; done`
  during `sudo ogbpi-simcard`. Under ~70 °C: passive is fine. 75–80 °C or
  throttled ≠ 0x0: fan or metal case.
- History: the monitoring layer (MONITORING.md) records temperature min/avg/max
  every 5 minutes and every throttle event, in `/var/lib/ogbpi/metrics/`.
  Measured 10 Dec 2026, bare board, open air, simcard run: peak 56.5 °C, 0x0.
- Whether the Active Cooler fits under the screen depends on the header height:
  check when the parts arrive; otherwise a 5–8 mm passive heatsink.

## Next iteration (ideas, not decided)

- One enclosure instead of a Pi box inside a box.
- The case is the heatsink: aluminium shell on the SoC through a thermal pad,
  fanless (as commercial fanless Pi cases do).
- Screen as the lid; card slot, charging port and power button on one edge.
- Power bank as a slide-in or strap-on module: the core unit still works alone
  with any bank.
- NVMe under the Pi (bottom board) or in a dedicated slot: smaller, no USB cable.
  Changes the swappable-vault decision (8 Dec): decide deliberately.

## Screen stays lit after power-off (found 12 Dec)

After a shutdown the Pi is off (red LED), but the 3.5" GPIO screen shows white:
its backlight is fed from the header's 5 V, which on a Pi 5 comes straight from
the USB-C input and stays live while the bank is connected. It drains the bank
and keeps the bank from switching itself off.

- Now: unplug the bank after the shutdown. Measure the draw first (USB meter).
- Prototype fix: feed the screen's 5 V through a small load switch (or P-MOSFET)
  driven by the Pi's 3.3 V rail, which is off after a halt with
  POWER_OFF_ON_HALT=1. About a dollar of parts.
- Carrier board: screen power behind a load switch on a PMIC-controlled rail.
