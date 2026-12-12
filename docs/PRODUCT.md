# Product direction (10 Dec 2026)

The rig is a **prototype for a product**, not a one-off fix for a memory-card
problem. The parts are available to anyone; the value is in knowing how the system
behaves and designing around it. So the prototype's first job is to **measure and
learn**; the product (own board, enclosure, components) follows from the data.

## The four pillars

Every optimisation must improve at least one, in small affordable steps (no big
funding):

1. **Small form**
2. **Long battery life**
3. **Minimal heat, excellent heat management**
4. **Transfer speed**

The monitoring layer measures each: board power and input voltage (battery),
temperature and throttling (heat), copy speed per run (speed). Form is measured
with a ruler.

## Product hardware direction (not decided; to be informed by measurements)

- **Raspberry Pi Compute Module 5 (CM5)** on our **own carrier board**: the CM5
  brings PCIe straight out to the board.
- On the carrier board:
  - M.2 NVMe slot on PCIe (no USB enclosure, cable or USB power dips);
  - card slot(s) soldered on (SD through a USB 3 reader chip);
  - USB-C power input, battery charging and a **battery gauge chip** (real battery %);
  - RTC battery, power button, LED, screen connector, fan header.
- Starting point: Raspberry Pi's CM5 IO board (has an M.2 slot; Raspberry Pi
  publishes its IO board designs).
- Enclosure: the case is the heatsink; screen as the lid (see BUILD.md, Next iteration).

## What the prototype must answer (requirements for the board)

| Question | Decides |
|---|---|
| Peak and average power: copy, idle, NVMe bursts | Power circuit, battery size |
| Heat during long copies, inside the box | Heatsink, enclosure, fan or not |
| What limits copy speed: card, reader, USB or NVMe | PCIe NVMe and reader chip choice |
| Energy per card (Wh per GB copied) | Battery capacity for a field day |
| What fails first: cables, cards, power, heat | Where the design needs margin |

The monitoring layer (MONITORING.md) is the instrument that answers these.

## Product decisions raised (later)

- NVMe on the board means the vault is no longer unplugged and carried home:
  photos reach the NAS over the network at home, or the rig appears as a drive on
  the Mac. The prototype keeps the swappable vault.

## Software stance

Keep the software hardware-agnostic: hardware specifics stay behind the core's
disk and system-info layers, so moving from Pi 5 + USB parts to CM5 + carrier
board changes those layers, not the backup logic.

## Parked ideas

- Merge with the GPS logger: one device that backs up cards, logs the GPS track
  for geotagging, and reads outside temperature (the logger's sensor). Later.
- Outside temperature sensor on the rig: nice to have, not essential. Chip
  temperature minus outside temperature would measure the case's cooling.

- Every peripheral's power (screen, reader, NVMe) behind a switch that the
  board turns off at halt. The 3.5" GPIO screen stays lit on the 5 V pin after
  power-off today (docs/BUILD.md).
