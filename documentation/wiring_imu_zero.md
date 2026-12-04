# Wiring: Pololu MinIMU-9 v3 ↔ camera Pi Zero (I2C)

This is the single reference for how the tube IMU connects to the camera Zero. The plan
([hardware_plan_imu.md](hardware_plan_imu.md)) and the reader
(`src/roboscope/camera/imu.py`) point here. The board's own schematic is stored next to
this file: [minimu-9-v3-schematic-diagram.pdf](minimu-9-v3-schematic-diagram.pdf) [1],
with the datasheets of its two chips, the LSM303D and the L3GD20H [4].

**Status (2026-12-01):** wired by the user to a replacement Zero with header pins (the SD
card moved over; no camera connected on that board yet). Confirmed: `i2cdetect -y 1`
shows 0x1d and 0x6b, and the Zero reads the board. The first attempt failed on poor
connector contact (both bus lines read low); see hardware_findings.md, 2026-12-01.
**Update (2026-12-03):** moved by the user to the original Zero W (same SD card, camera
connected), same wiring; it reads at 19.9 Hz with no missed samples
(hardware_findings.md, 2026-12-03).

## 1. Connections

Four wires. Match each by the **label printed on the IMU board**. The schematic numbers
the board's 5-pin header 1–5 as **SCL, SDA, GND, VIN, VDD**; SA0 is a separate pad
[1].

```
  MinIMU-9 v3 header (schematic JP1)        Raspberry Pi Zero 40-pin header
                                            (physical pin numbers)
   1  SCL ────── yellow ──────────────┐
   2  SDA ────── blue ────────────┐   │      2    4    6    8   ...   40
   3  GND ────── black ───────┐   │   │    ┌────┬────┬────┬────┬─ ─ ─┬────┐
   4  VIN ────── red ─────┐   │   │   │    │ 5V │ 5V │GND │    │     │    │
   5  VDD   (no connection)   │   │   │    ├────┼────┼────┼────┼─ ─ ─┼────┤
      SA0 pad (no connection) │   │   │    │3V3 │SDA │SCL │    │     │    │
                          │   │   │   │    └────┴────┴────┴────┴─ ─ ─┴────┘
                          │   │   │   │      1    3    5    7   ...   39
                          │   │   │   └──▶ pin 5  SCL (GPIO 3)
                          │   │   └──────▶ pin 3  SDA (GPIO 2)
                          │   └──────────▶ pin 6  GND
                          └──────────────▶ pin 1  3V3
```

| IMU pin | Pi Zero pin | Pi signal | Notes |
|---|---|---|---|
| **VIN** | **1** | 3V3 power [3] | Powers the board's 3.3 V regulator and is the high side of its I2C level shifters (2.5–5.5 V allowed) [1, 2] |
| **GND** | **6** | GND [3] | Any GND pin works (6, 9, 14, 20, 25, 30, 34, 39) [3] |
| **SDA** | **3** | GPIO 2, SDA [3] | |
| **SCL** | **5** | GPIO 3, SCL [3] | |
| VDD | — | | The board's 3.3 V regulator output. Leave unconnected [1, 2] |
| SA0 | — | | Pulled high to VDD through 10 kΩ on the board, which gives the default addresses (LSM303D 0x1D, L3GD20H 0x6B). 3.3 V logic, not 5 V tolerant [1, 2] |

## 2. Why this hookup
- **VIN, not VDD, takes the Pi's 3.3 V.** Pololu also allows leaving VIN open and
  feeding 2.5–3.6 V into VDD [2], but then the level shifters' high side (pulled up to
  VIN through R1/R2 [1]) has no supply. With VIN = 3.3 V the I2C lines swing 0–3.3 V,
  which matches the Pi.
- **Pull-ups:** the board pulls SCL and SDA up to VIN through 10 kΩ (R1, R2) and the
  chip side to VDD through 10 kΩ (R3, R4) [1]. The Pi adds fixed 1.8 kΩ pull-ups to
  3.3 V on GPIO 2 and 3 [3]. No external resistors are needed.

## 3. Cautions
- **Wire with the power off.**
- **Keep 5 V off the IMU.** Pins 2 and 4 are 5 V, right next to pin 1 [3]. VIN would
  survive 5 V [2], but the level shifters would then drive SDA/SCL to 5 V into the Pi's
  3.3 V I2C pins.
- **Never supply VDD while VIN is connected**, and never more than 3.6 V on VDD [2].
- **Find pin 1 by the square solder pad.** The Raspberry Pi documentation puts pin 1 at
  the lower-left corner of the header in its reference orientation [3]; the square pad is
  the check that doesn't depend on orientation.

## 4. Check
After the Zero is provisioned with I2C on (`hardware/camera_pi/provision.sh`, then a
reboot), run `i2cdetect -y 1` on the Zero:
- **0x1d and 0x6b** for a v3 [2]; the `/imu` page then names both chips.
- 0x19, 0x1e and 0x6b would mean a v2 board (`hardware_plan_imu.md`, "The board").
- Nothing: check the power, the GND wire and SDA/SCL swapped (pins 3 and 5). If
  `pinctrl get 2,3` shows the lines **low** while idle, a connection is faulty: the Pi's
  pull-ups alone hold them high (this happened on 2026-12-01: poor connector contact).

## References
1. Pololu, *MinIMU-9 v3 schematic diagram* (2014), local copy
   [minimu-9-v3-schematic-diagram.pdf](minimu-9-v3-schematic-diagram.pdf), from
   https://www.pololu.com/file/0J737/minimu-9-v3-schematic-diagram.pdf (read
   2026-12-01). Header JP1 order, the 3.3 V LDO from VIN to VDD, level-shifter MOSFETs
   Q1/Q2 with 10 kΩ pull-ups to VIN (R1, R2) and to VDD (R3, R4), SA0 pulled to VDD
   (R5).
2. Pololu, *MinIMU-9 v3 Gyro, Accelerometer, and Compass (L3GD20H and LSM303D Carrier)*,
   product 2468 (read 2026-12-01). Pin descriptions: VIN 2.5–5.5 V and the level-shifter
   reference; VDD as regulator output or 3.3 V input, "never supply voltage to VDD when
   VIN is connected"; SA0 not 5 V tolerant; default I2C addresses.
   https://www.pololu.com/product/2468
3. Raspberry Pi Ltd, *Raspberry Pi hardware documentation*, "40-pin GPIO header" (read
   2026-12-01). Pin functions table (pin 1 3V3, pins 2 and 4 5V, pin 3 GP2 SDA, pin 5
   GP3 SCL, GND pins), "GP2 (SDA) and GP3 (SCL) have fixed 1.8 kΩ resistors" (pull-ups to
   3.3 V per the table), and pin 1's position on Zero models.
   https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio
4. ST, *LSM303D* and *L3GD20H* datasheets (the board's two chips; read 2026-12-03),
   stored next to this file: [LSM303D-datasheet.pdf](LSM303D-datasheet.pdf),
   [L3GD20H-datasheet.pdf](L3GD20H-datasheet.pdf). From Pololu's product page:
   https://www.pololu.com/file/0J703/LSM303D.pdf,
   https://www.pololu.com/file/0J731/L3GD20H.pdf. Each gives the chip's I2C addresses by
   SA0 (LSM303D p. 22, L3GD20H p. 28) and its supply range.
