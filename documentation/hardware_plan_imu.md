# Hardware plan: IMU on the telescope tube

**Goal:** an absolute reference for where the tube points that doesn't depend on the
motor encoders:
- **Altitude** from gravity, at any time, day or night.
- **A rough azimuth** from the magnetometer, good enough to start the first star search.
- **A motion check** from the gyro.

The encoders sit on the motor side, so they can't see backlash or slip
([hardware_findings.md](hardware_findings.md)). The IMU and the camera are the two
sensors that can.

**Status (2026-12-01):** step 1 is done. The board is wired to a replacement Zero
([wiring_imu_zero.md](wiring_imu_zero.md)) and confirmed as a **v3** (0x1d and 0x6b);
the Zero reads it at 20 Hz and the hub's `/imu` page shows it. First bench readings
(uncalibrated: |a| = 1.023 g, gyro bias up to 2.6 °/s) are in
[hardware_findings.md](hardware_findings.md), 2026-12-01. Next: step 2, the
accelerometer calibration.
**Update (2026-12-03):** moved to the original Zero W (same SD card) with the camera
reconnected, and mounted on the tube with the camera; nudge tests on the tube showed
bumps tilting the pointing by up to ~0.24° without any encoder change
(hardware_findings.md, 2026-12-03). Step 2 is still next.
It replaces the Adafruit LSM6DSOX listed in
[hardware_plan_alignment_camera.md](hardware_plan_alignment_camera.md).

## The board
The user's board is a Pololu MinIMU-9 marked "imu01c".
`config/hardware_calibration.json` assumes it is the **v3**. Pololu's pages don't
mention board labels [1, 2], so the I2C scan in step 1 confirms the version.

| | MinIMU-9 v3 [1] | MinIMU-9 v2 [2] (for comparison) |
|---|---|---|
| Chips | L3GD20H gyro; LSM303D accelerometer + magnetometer | L3GD20 gyro; LSM303DLHC accelerometer + magnetometer |
| I2C addresses (7-bit, default) | gyro 0x6B; LSM303D 0x1D (accelerometer and magnetometer share it) | gyro 0x6B; accelerometer 0x19; magnetometer 0x1E |
| Supply | 2.5–5.5 V. On-board 3.3 V regulator; I2C lines are level-shifted to VIN | |
| Ranges | gyro ±245/500/2000 °/s; accel ±2–16 g; mag ±2–12 gauss | |
| Size, weight | 20 × 13 × 3 mm, 0.7 g without header pins | |

Pololu has discontinued the v3. Its replacement, the v5, is pin-compatible but uses
different chips (LSM6DS33 + LIS3MDL), so its driver code would need rewriting [1].

## Design
**The IMU connects to the camera Zero's I2C pins**, using the Zero's 3.3 V supply. Reasons:
- **No new wires cross an axis.** The Zero is already on the tube at the focuser, so
  the IMU tilts with the tube and the camera and needs only a short cable.
- **It suits the board.** It runs on 3.3 V, so no level shifting is needed.
- **The Uno stays out of it.** The Uno is the safety-critical motor controller at the
  base, and its firmware stays free of new work.
- **The data path already exists.** IMU readings would reach the 3B+ over the same USB
  link as the camera.

Wiring (Pi header): VIN to pin 1 (3.3 V), GND to pin 6, SDA to pin 3 (GPIO 2), SCL to
pin 5 (GPIO 3). Leave VDD and SA0 unconnected: SA0 is pulled high on the board, which
gives the default addresses, and it is not 5 V tolerant [1]. The diagram, the reasons
and the board's schematic are in [wiring_imu_zero.md](wiring_imu_zero.md).

**Housing:** the IMU goes in a PLA housing fixed rigidly to the tube, on the same side
as the Zero.
- Keep it away from the motors and steel screws, which distort the magnetometer.
- Fix it so it can't shift. Its mounting offset from the optical axis is calibrated
  once (step 4) and must stay put afterwards.

**Software** (same pattern as the camera; built 2026-11-30):
- **On the Zero:** `roboscope.camera.imu` reads the board with stdlib only (the
  `I2C_SLAVE` ioctl on `/dev/i2c-1`). The register settings follow Pololu's Arduino
  drivers [3, 4]. An `ImuSampler` thread in the camera server reads it at 20 Hz into a
  120 s buffer, served on `/api/imu`.
- **On the 3B+:** the hub forwards `/api/imu` to the Zero.
- **The `/imu` page** on the hub (`static/imu.html`) shows:
  - the board's +x elevation and roll from gravity, |a|, a rough tilt-compensated
    magnetic heading, and the sample rate;
  - strip charts of all nine axes;
  - per-axis mean, SD, min and max over the window (the SD is the noise to record in
    step 2);
  - CSV download.
- **On the client:** `CameraClient.imu()` returns the raw samples: accelerometer in g,
  gyro in °/s, magnetometer in raw counts, board frame. Turning them into tube
  altitude and heading needs the mounting calibration (steps 3–4).
- **Calibration** goes in the `imu` section of `config/hardware_calibration.json`:
  accelerometer offsets and scales, the magnetometer's hard- and soft-iron corrections,
  and the mounting offset.

## Steps (one at a time, with review between each)
1. **Enable I2C and identify the board.**
   - Add `dtparam=i2c_arm=on` and `i2c-tools` through `hardware/camera_pi/` (never only
     on the Pi), then redeploy.
   - Done in `hardware/camera_pi/provision.sh` (2026-11-30), with i2c-dev loaded at boot
     and the camera service in group `i2c`. It needs a reboot after deploying.
   - The `/imu` page names the chips it found, or says why it can't read the board
     (I2C off, nothing answering, a v2 board).
   - `i2cdetect -y 1` should show **0x6B and 0x1D for a v3**, or 0x6B, 0x19 and 0x1E for
     a v2.
   - Read the chips' WHO_AM_I registers as a second check.
2. **Bench reader and accelerometer calibration** (the IMU off the scope).
   - Read all three sensors.
   - Hold the board still in six orientations (each axis up, then down) to fit each
     accelerometer axis's offset and scale.
   - Record the noise at rest, both raw and after averaging. That noise sets how well
     altitude can be measured.
3. **Mount on the tube, then calibrate the magnetometer on the scope.** The hard- and
   soft-iron corrections have to be fitted on the scope, because the tube's own metal
   moves with the sensor.
   - The fit needs a wide sweep in azimuth and altitude.
   - Scripted test motions are limited to 10°, so you'd steer the sweep yourself from
     the telescope interface, where the limits are lifted.
   - The reader only records during the sweep; it moves nothing.
4. **Mounting offset and altitude checks.**
   - Compare IMU altitude with the side angle scale and with the encoders across the
     allowed range. This should tighten the altitude counts-per-degree (now ±125 counts
     per degree).
   - Later, compare it with plate solves, which give the IMU's true altitude zero.
5. **Measure with it:**
   - **Altitude backlash and slip:** approach one altitude from above and from below,
     then compare encoder counts with IMU altitude.
   - **Base tilt:** the tube's roll and pitch as the mount turns in azimuth trace out
     the base tilt.
   - **First-star seed:** use the magnetometer heading, corrected for the site's
     magnetic declination, plus IMU altitude, to seed the alignment's index offsets.
     This cuts the narrow camera's spiral search, which took about 200 frames in
     simulation (see [PLAN.md](PLAN.md)).
6. **Use in alignment** (`roboscope.align`): add IMU altitude as an observation, or as
   a check between camera fixes.

## Risks and unknowns
- **Magnetometer accuracy near the mount is unknown.** The motors, their magnets and
  any steel in the mount bend the field. Expect the heading to be good only for a rough
  seed, not for pointing. It must be measured (step 3).
- **Achievable altitude accuracy is unmeasured.** It depends on noise, calibration and
  temperature drift; steps 2 and 4 measure it.
- **The Zero's ARMv6 CPU is slow.** Reading at a modest rate (a few Hz to tens of Hz)
  with integer maths should be negligible next to the camera, but this needs checking
  against the camera's frame rate.
- **The board is discontinued,** so a replacement would be a v5 with a different driver.

## References
1. Pololu, *MinIMU-9 v3 Gyro, Accelerometer, and Compass (L3GD20H and LSM303D Carrier)*,
   product 2468. https://www.pololu.com/product/2468
2. Pololu, *MinIMU-9 v2 Gyro, Accelerometer, and Compass (L3GD20 and LSM303DLHC
   Carrier)*, product 1268. https://www.pololu.com/product/1268
3. Pololu, LSM303 Arduino library (`LSM303.cpp`, `LSM303.h`, `README.md`; read
   2026-11-30). LSM303D registers, `enableDefault()` values, output order, and "16384
   corresponds to approximately 1 g" at ±2 g. https://github.com/pololu/lsm303-arduino
4. Pololu, L3G Arduino library (`L3G.cpp`, `L3G.h`, `README.md`; read 2026-11-30).
   L3GD20H registers, `enableDefault()` values, and "114 corresponds to approximately 1
   dps" at ±250 dps. https://github.com/pololu/l3g-arduino
5. ST, *LSM303D* datasheet, DocID023312 Rev 2, November 2013 (read 2026-12-03).
   Sensitivities (0.061 mg/LSB at ±2 g, 0.160 mgauss/LSB at ±4 gauss; p. 10), I2C
   addresses 0x1D/0x1E by SA0 (p. 22), WHO_AM_I 0x49 (p. 28). Local copy
   [LSM303D-datasheet.pdf](LSM303D-datasheet.pdf), from
   https://www.pololu.com/file/0J703/LSM303D.pdf
6. ST, *L3GD20H* datasheet, DocID023469 Rev 2, March 2013 (read 2026-12-03).
   Sensitivity 8.75 mdps/digit at ±245 °/s (p. 10), I2C addresses 0x6B/0x6A by SA0
   (p. 28), WHO_AM_I 0xD7 (p. 34). Local copy
   [L3GD20H-datasheet.pdf](L3GD20H-datasheet.pdf), from
   https://www.pololu.com/file/0J731/L3GD20H.pdf
