# GPS Logger (hardware notes, parked here)

> **Temporary home.** This folder belongs to the separate **GPS Logger** project
> (ESP32-S3 logger), not to the OGBpi rig software. It is kept here only until
> that project gets its own repo. Nothing in the rig software reads these files.
>
> The contract between the logger and the rig stays in
> [`docs/GPS-LOGGER-INTERFACE.md`](../docs/GPS-LOGGER-INTERFACE.md).

Draft, 8 Dec 2026. Nothing here is tested on hardware. Sizes of the GPS,
sensor, switch and socket are not yet measured; heights are estimates.

![Wiring and housing plan](gps-logger-wiring.png)

Regenerate the image: `python3 gps-logger/make_wiring_diagram.py`.

## 1. Parts

| Part | Status | Notes |
|---|---|---|
| Adafruit ESP32-S3 Feather (4 MB flash, 2 MB PSRAM, MAX17048 battery monitor) | Have (no headers or wires soldered yet) | Battery % over I2C 0x36 |
| LP803860 LiPo 2000 mAh | Have | JST-PH into the Feather |
| PC817 4-channel optocoupler module | Have | Camera outputs; has a tall screw-terminal block |
| BME280 weather sensor | Have | Behind the louvres |
| Rocker switch, camera socket | Have | |
| NEO-6M GPS | **Replaced** | Too power-hungry (~40 mA) |
| **SparkFun SAM-M10Q GPS breakout (GPS-21834)** | To buy | u-blox M10, chip antenna, backup cell, 41 × 41 mm, I2C 0x42 |
| **Adafruit LIS3DH STEMMA QT (2809)** | To buy | Motion sensor for smart tracking, I2C 0x18 |
| STEMMA QT cables 100 mm + 50 mm | To buy | Feather → GPS → LIS3DH |
| STEMMA QT to female-socket cable, 150 mm | To buy | LIS3DH → BME280 |
| 4 × M2.5 nylon standoffs (~7 mm) + screws | To buy | GPS board above the optocoupler |

Where to buy (prices and stock not verified at time of order): DigiKey Singapore
has both boards and cables; Amicus Engineering (Singapore) lists the LIS3DH;
The Pi Hut (UK) as a backup.

## 2. Pin map (labels printed on the Feather)

| Connection | Feather | Notes |
|---|---|---|
| GPS, LIS3DH, BME280 | STEMMA QT port | One plug-in I2C chain, no soldering |
| LIS3DH INT1 (wake on movement) | **5** | One soldered wire; pin must be GPIO 0–21 to wake from sleep |
| Optocoupler IN1–IN4 | **9, 10, 11, 12** | Camera outputs; which output goes to which socket pin depends on the camera cable |
| Optocoupler G | GND | Shared GND point with the switch |
| Rocker switch | **EN ↔ GND** | OFF cuts 3.3 V; battery still charges over USB-C |
| Battery | BAT JST | |
| USB-C | — | Charge, firmware, and pairing with the rig (data port) |
| Free | 6, 13 (red LED), A0–A5, TX/RX, SPI | |

I2C addresses: GPS 0x42, LIS3DH 0x18, BME280 0x76/0x77, battery monitor 0x36 — no clashes.
Check each pin at the bench before soldering.

## 3. Housing (three levels, case inside ~80 × 76 mm)

1. **Floor:** battery in its fences; Feather beside it, USB-C at the wall opening.
2. **Deck:** optocoupler; BME280 behind the louvres; LIS3DH in the old GPS spot.
3. **Top:** SAM-M10Q on 4 nylon standoffs above the optocoupler chips, beside the
   terminal block, antenna facing up under the lid.

Estimate: the case grows about **8 mm** taller. Desoldering the optocoupler's
terminal block (soldering the camera wires to the board) could lower it.
The deck opening position is assumed from the model; confirm on the real deck.

## 4. Cable plan

- I2C is one chain: Feather QT → GPS → LIS3DH → BME280.
- QT cable A runs up through the deck opening at the Feather's QT port end.
- Soldered wires (9): INT1, IN1–IN4, opto G, EN, switch GND.
- IN1–IN4 + G as one twisted bundle along the deck edge, tied to deck holes.
- No cables above the GPS antenna; loops stay below the GPS board.
- ~20 mm service loop on the camera socket and switch wires so the lid lifts.
- Battery lead stays on the floor level, clear of the USB-C opening.
- 28 AWG silicone wire, colours as in the diagram; solder to pads, no headers.

## 5. Power (firmware, logger side)

Smart tracking as in the interface spec §5a: GPS on while moving, off when
stopped (held position logged every minute), woken by the LIS3DH.

- **Do not** cut the STEMMA QT port power (GPIO 7) to sleep the GPS: it would
  also switch off the LIS3DH, and nothing could wake the logger. Put the GPS to
  sleep with a u-blox command instead.
- Feather in light sleep between tasks.
- Estimated about a week on 2000 mAh (6 h moving a day). **Measure with the FNB58.**

## 6. Open items

1. Measure the real parts (GPS board, optocoupler heights) and redesign the case from its source files (v1.3).
2. Confirm the deck opening position.
3. Map optocoupler outputs to the camera socket pins.
4. Bench-check every pin before soldering.
5. Move this folder to the GPS Logger project when it is created.
