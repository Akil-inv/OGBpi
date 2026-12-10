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
| 6 | Air in and out for the Active Cooler and the 5V5A module fan | The rig slows down when hot (alert at 75 °C) |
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
