# Test plan: lag between motor and tube

Follow-on tests for the first night's main hardware question
([first_night_2026-12-04.md](first_night_2026-12-04.md) §4.1). In short moves the tube
appeared to deliver only ~40% of the encoder's motion while the move was under way. In
continuous slow tracking it followed the encoder to within a few percent, and over long
intervals it seemed to catch up. Suspected: springiness (wind-up) in the drive plus
stiction, sized by the tube's balance and the lock or clutch tension.

**What these tests should settle:**
1. Is motion **lost** (the tube ends short for good) or **delayed** (it catches up once
   the motor stops)?
2. How does it depend on **speed, move size, direction, reversals and load**?
3. Does **azimuth** behave the same way?
4. What does that mean for gotos, alignment, calibration and tracking?

**Principle:** trust each instrument before using it to judge the mount. T0 checks the
IMU and the logging; every later test measures the tube with **two independent
instruments** (IMU and camera) as well as the encoders.

**Also in this plan**, because the drive tests depend on them:
- **Timing (T0.5):** the timestamp budget across both Pis, and how to tighten it
  (firmware poll stamps, chrony on the Zero, GPS PPS).
- **Engagement (T7):** a motion policy that keeps the gears engaged.
- **Azimuth from the magnetometer (M0–M5):** calibration (accelerometer in T0.2,
  magnetometer in M1 and M3; both are required before their data is trusted), then
  fusion with the encoders and the gyro.

All tests are daytime and indoor-capable unless noted. They move the mount by small
amounts (under 2° per test, within the ±10° rule), so each needs the user's go-ahead and
a clear scope. Battery at 12.5 V or more (check before each session).

## Instruments and logging (build first)

**One logger** (`scripts/drive_lag_log.py`, to write) on the 3B+, so every test produces
one time-aligned file:

| Source | What | Rate |
|---|---|---|
| Mount (hub) | encoder positions, commanded speeds, PWM, firmware events | 10 Hz |
| IMU (Zero via hub) | accelerometer, gyro, magnetometer, each sample's own timestamp | 20 Hz |
| Camera (hub locate) | target centroid on a fixed distant target (daytime) | 2–3 Hz, raw view |
| Test script | phase markers and commanded moves | per event |

- **Times:** the hub's wall clock throughout. The IMU samples are stamped on the Zero,
  whose clock is synced to the 3B+ by chrony; the logger records chrony's offset at
  start and end.
- **Mount speed:** the moves go through the hub's mount service at fixed speeds; no
  manual steering during a test.

## T0. Instruments

**T0.1 Static IMU noise and stability** *(preliminary run 2026-12-06, tube on a table;
see the results below)*. Ten minutes perfectly still. Gives the accelerometer's noise
per sample and per 1-s mean, bias drift over minutes, the magnitude of gravity, and the
gyro's bias and noise. This is the angle-resolution floor for every later test.

**T0.2 Six-orientation accelerometer calibration.** The IMU (on the tube or loose) rests
on each of its six faces for 30 s. Fit per-axis offsets and scales (and, with extra
orientations, cross-axis terms) so that |a| = 1 g in every orientation. Record the
result in `config/hardware_calibration.json` (`imu`). The fit residual is the quality
check.

**T0.3 Angle accuracy.** With the tube on the mount, move altitude by large steps (±2°,
±5°) and hold still 30 s after each. Compare three readings:
- the calibrated IMU's gravity swing;
- the encoder (×4,230 counts/°);
- a phone inclinometer on the tube.

Large steps make wind-up a small fraction, so this checks scale and offset, not lag. If
the IMU and the phone agree within ~1%, the IMU is trusted for T1–T4.

**T0.4 Timing.** Two parts:
- **Clocks:** IMU samples are stamped with the Zero's wall clock as they're read; mount
  positions with the 3B+'s; camera frames with the Zero's capture time. The logger
  records chrony's and timesyncd's offsets at start and end.
- **Response:** a sharp 1-s altitude move at 0.5°/s, ten times. The accelerometer's step
  should line up with the encoder's within a sample or two, unless the tube really lags.
  Repeat with the camera on a fixed target to measure the camera's latency.

Large, fast steps keep wind-up small compared with the move, so any delay left is
timing, not drive lag. (The first night's 1-s data hinted that the tube lags the
encoder by about 0.5–1 s; see the results below.)

**T0.5 Timing budget.** How old each timestamp's data is, stream by stream, and how
well the two Pis' clocks agree over time. Today (2026-12-06) the only synchronisation is
network time:
- **The 3B+** runs chrony, disciplined by internet servers.
- **The Zero** runs systemd-timesyncd against the 3B+ over USB, polling every 32 s to
  34 min and drifting freely between polls.
- **No pulse-per-second (PPS) signal** links them.

| Stream | Stamped where and when | Expected uncertainty | Measure by |
|---|---|---|---|
| Mount position | firmware polls each axis every 100 ms; the hub polls the Uno every 100 ms and stamps on reading | position **0–200 ms old** at its timestamp | encoder steps from a sharp move against the Uno's own `micros()` (needs the firmware change below) |
| IMU | the Zero's wall clock right after the I2C read; accelerometer updated at 50 Hz | ~20 ms + the Zero's clock offset | sample-interval jitter; the offset bound below |
| Camera | sensor start-of-exposure timestamp (Zero monotonic clock) + a wall time | exposure (e.g. 50 ms) + the monotonic-to-wall mapping | a sharp move seen by camera and encoder (T0.4) |
| Zero clock against the 3B+ | timesyncd at each poll | ~1 ms after a poll, up to tens of ms between | log timesyncd's offset at every poll for a day; the IMU-sample bound (≥ −41 ms on 2026-12-06) |

Improvements, to test in this order:
1. **Firmware:** stamp each axis's encoder poll with the Uno's `micros()` and report it
   in POS; the hub maps Uno time to its clock once per poll. Mount staleness drops from
   ≤ 200 ms to ~1 ms.
2. **Camera:** fix time = sensor start-of-exposure + half the exposure, mapped to wall
   time with a measured offset.
3. **Chrony on the Zero** instead of timesyncd (config in `hardware/camera_pi/`):
   continuous discipline with frequency tracking, ~0.1 ms over USB, and continuous
   offset reports for the logger.
4. **GPS with PPS** (the user's module; site and time too): PPS to a GPIO on the 3B+
   (optionally the Zero) as a chrony reference, for microsecond absolute time without
   the network.

**What's needed:** at tracking and jog speeds (≤ 0.03°/s) even 100 ms is only 0.003°,
so today's timing is adequate for T1–T4. It matters for fast moves (1–4°/s: 100 ms is
0.1–0.4°), for T0.4, and for fusing the gyro in M4.

## T1. Step response: lost or delayed?

From rest, move altitude by **0.1°** at 0.02°/s, then hold **60 s still**. Repeat ×5 in
each direction, without reversing between repeats (+, +, +, ... then −, −, −, ...).

Measure with the IMU, and with the camera on a fixed distant target:
- the tube's position at the end of the move;
- the tube's position over the 60 s hold: does it keep moving towards the encoder's
  position?
- the final position against the encoder.

**Outcomes:**
- **The tube catches up within seconds:** wind-up, delayed not lost. Gotos only need a
  settling wait before trusting the encoder.
- **It catches up slowly or partly:** wind-up held by stiction; predictable only
  statistically.
- **It never catches up:** real loss (slip); dead reckoning needs the camera or IMU in
  the loop.

**Variant T1b:** the same with move sizes of 0.03, 0.1, 0.3 and 1°, to find the wind-up
size: the encoder travel at which the tube "takes off".

## T2. Speed sweep

Continuous altitude moves at **0.002, 0.005, 0.01, 0.03 and 0.1°/s**, each long enough
to cover at least 0.3° (up to 150 s), both directions, with a 30 s hold after each.

- **Measured:** the tube's steady-state speed (IMU slope, and camera slope after the
  start) against the encoder's, and the start-up delay.
- **Question:** is the ratio 1 once moving at every speed (pure wind-up), or does it
  fall with speed (slip under higher torque or inertia)? Tracking runs at about 0.002°/s
  and nudges at 0.01–0.03°/s; the first night showed a difference between them.

## T3. Reversals and backlash

Altitude back and forth: +0.3°, hold 30 s, −0.3°, hold 30 s; ×5, at 0.02°/s.

- **Measured:** at each reversal, the encoder travel before the tube moves (backlash
  plus wind-up), and whether it is the same each time and in each direction.
- **Compare** with the take-up figures on the night (0.013–0.047° for altitude).

## T4. Load: lock, balance, altitude

Repeat T1 (step response) and T2 at three speeds (0.002, 0.01, 0.03°/s) under:
- **altitude lock** at its current setting, then firmer (mark the knob so it's
  repeatable);
- **balance:** as now (heavy at one end), balanced, and deliberately unbalanced the
  other way;
- **altitude** about 15°, 40° and 65°, where gravity's torque on the tube differs.

**Question:** which load factor sets the wind-up and the lag? This points to the
mechanical fix (balance, lock tension, or a stiffer coupling).

## T5. Azimuth

The IMU can't see azimuth rotation (gravity doesn't change; its gyro is too noisy at
these rates). Use the camera on a fixed distant target, well away from the Sun.

Repeat T1 (step response), T2 at three speeds, and T3 (reversals) in azimuth.

**Also:** the night's azimuth periodic error (±6% of the rate, ~13 min). Record a
constant-speed azimuth run at the sidereal rate for 30 minutes against the fixed target
to measure its period and amplitude independently of the sky.

## T6. Supply voltage

Repeat T2 (three speeds) at **12.7 V and about 11 V** (bench supply in place of the
battery). The afternoon of 4 December ran at ~10 V and showed azimuth stalls.

## T7. Engagement policy

Closed loop on the first night never reversed an axis (0% of commanded rates, every
run) and, in clean runs, never dropped below 65–80% of the base rate: the gears stayed
engaged and the tube followed. The reversals came from everything around it:
- manual nudges;
- calibration runs, always in +;
- gotos, which always finish in + (altitude ended engaged against Saturn's tracking
  direction);
- spiral legs;
- changing target (Sirius rising, Saturn setting).

The proposed policy (software TODO in the first-night report §6), and tests for each
part:

**T7a. Gotos that end in the tracking direction.** Goto a fixed daytime target (or a
star at night) with the final approach (a) in the axis's tracking direction and (b)
against it; then start open loop at the target's rates. Measure the image drift over the
first 60 s (camera) and the tube's start-up delay (IMU, altitude). Prediction: (a)
starts tracking at once; (b) lags by the wind-up plus backlash.

**T7b. Nudges that move the hold point.** While closed loop holds a target, re-centre
by (a) driving the motor (today's pad) and (b) moving the loop's hold point, so the loop
only speeds up or slows down. Compare the error transients, the time to settle, and
(IMU) the tube's lag. (The hold-point nudge was built on 2026-12-06: the pad uses it while closed loop holds.)

**T7c. Open loop that never stops an axis.** Open loop at the sky rates against open
loop with a small minimum speed in the axis's direction (so the axis never stops, for
example during a deadband or near the meridian). Measure the drift. On the sky, ideally
across a target's meridian passage, where the altitude rate changes sign.

**T7d. Gravity preload for altitude.** Repeat T7a and T7c with the tube deliberately
slightly unbalanced (two or three amounts, nose-heavy and tail-heavy), together with T4.
Measure whether the altitude gear then stays engaged in both directions, and whether
wind-up and lag shrink or grow.

**Azimuth** has no gravity preload; T7a–c cover it, and a light spring or friction
preload is a mechanical option to try afterwards.

## M. Azimuth from the magnetometer, fused with dead reckoning

The IMU can't see azimuth through gravity, but its magnetometer can: the horizontal
part of Earth's field turns with the tube in azimuth. Combined with the encoders and
the gyro, it could give an independent azimuth check: one that catches lost motion,
slips and bumps that the encoders can't see, and seeds a rough absolute heading.

**M0. Heading at rest** (done 2026-12-06; tube on a table). See *Results so far*: 0.27°
noise for 1-s means, 0.07° for 10-s, 0.04–0.05° for 60-s, drift −0.11° in 10 min. The
horizontal field read only 27% of the total (expected ~52% here): uncalibrated
hard-iron offsets and nearby metal.

**M1. Hard- and soft-iron calibration.**
- **On the table:** tumble the IMU on the tube slowly through as many orientations as
  possible, figure-of-eight style, for ~2 min. Fit an ellipsoid (offsets, scales,
  cross-terms), and store the result in `config/hardware_calibration.json` (`imu`).
- **Check:** after calibration \|B\| is constant to ~1% in every orientation, and the
  dip angle matches the local value (from the world magnetic model) within ~1°.
- **Repeat on the mount:** the base's motors and steel add distortion that does *not*
  turn with the tube.

**M2. Interference from the mount.** At a fixed pointing, record the field with the
mount (a) unpowered, (b) powered but still, (c) each axis moving at 0.01, 0.1 and 1°/s,
and (d) during encoder calibration. Measured: heading shifts and extra noise caused by
motor currents (PWM) and magnets.

**M3. Heading against encoder.** Azimuth sweeps in steps (e.g. 1° steps over ±10°, then
the whole range once the user allows a full turn), holding 60 s at each step, at two or
three altitudes. Result: the magnetometer's heading against the encoder azimuth, a
distortion map (residual against azimuth), and the heading's repeatability.

**M4. Fusion, offline first.** A filter whose state is the tube's azimuth:
- **predicting** with the encoder's increments, and with the gyro's vertical component
  during fast moves (above ~0.5°/s, its bias re-zeroed whenever the mount is still);
- **correcting** slowly with the calibrated magnetometer heading (M1, M3);
- **its innovation** (the measured minus the predicted heading) estimates lost motion
  and slips.

Replay it on logged data from T1–T5 and from a night session.

**M5. Validation against the camera.** The camera is the reference: a fixed distant
target by day, stars by night. Compare the fused azimuth's errors with the encoder's
alone over steps, slews (including a long one like the night's Saturn-to-Sirius move)
and bumps. Success: the fused estimate catches errors ≥ 0.1° that the encoders miss.

**Expected capability**, from M0 (to be confirmed by M1–M5):
- **absolute heading** ±1–2° after calibration, limited by local distortion;
- **changes** of ~0.1° over 10–60 s;
- **0.05–0.1° short-move lag:** too small for the magnetometer alone; the camera stays
  the reference for that.

## Analysis and outputs

- **One script** (`scripts/analyse_drive_lag.py`, to write) produces, per test, a figure
  of tube position against encoder position over time, and a table of the quantities
  above.
- **Record:** conclusions go in `hardware_findings.md`; any new constants (wind-up,
  backlash, settle time, periodic error) in `config/hardware_calibration.json`.
- **Software consequences to decide afterwards:**
  - a settling wait after gotos;
  - approach moves long enough to finish wind-up;
  - calibration from continuous motion only;
  - feed-forward of periodic error;
  - or a mechanical fix that makes all of these unnecessary.

## Results so far

### T0.1 (preliminary), 2026-12-06

Tube and electronics off the mount, resting still on a table; 10 minutes at 20 Hz
(`data/imu_static_20261206_060325.jsonl`, analysed by `scripts/imu_static_check.py`).

![IMU at rest: tilt noise and Allan deviation](figures/test_drive_lag/imu_static_20261206_060325.png)

| Quantity | Value |
|---|---|
| Accelerometer noise per sample | 0.92, 0.79, 1.22 mg (x, y, z) |
| Tilt noise | 0.072° per sample; **0.017° for 1-s means** |
| Tilt Allan deviation | 4.3′ at 0.05 s, 0.95′ at 1 s, **0.31′ (0.005°) at 10 s**, then ~0.25–0.29′ to 60 s |
| Drift (first vs last 30 s) | 0.004° over 10 min |
| \|a\| at rest | **1.080 g** (±0.001): 8% high, so offsets and/or scales need calibrating (T0.2) |
| Gyro bias | −1.51, +1.89, −1.11 °/s |
| Gyro noise | 0.08, 0.09, 0.17 °/s per sample |

**What this means:**
- **Resolution:** with ~10 s of averaging the IMU resolves tilt changes of ~0.005°, far
  finer than the 0.05–0.3° moves the drive tests use. The angle **scale** is
  unverified until T0.2 and T0.3: the 8% \|a\| error means angle ratios could be off by
  up to several percent, not by the factor of 2–3 seen in short moves.
- **The gyro** is useful only for fast moves (≳ 0.5°/s), and only after its bias is
  removed.
- **On the windy night** the IMU's scatter between 1-s means while the mount was still
  was ~0.025°, against 0.017° on the table: consistent with some wind or mount shake.

### M0 (preliminary), 2026-12-06

Same capture as T0.1; the magnetometer updates at 6.3 Hz (raw counts, 0.160 mgauss per
count).

| Quantity | Value |
|---|---|
| Field magnitude | 3,133 counts ≈ 50 µT |
| Horizontal / total | 0.27 (dip 74°); expected ~0.52 (dip ~59°) for this latitude: distorted |
| Heading noise | 1.07° per update; **0.27° for 1-s means; 0.07° for 10-s; 0.04–0.05° for 60-s** |
| Heading drift | −0.11° over 10 min |

With a correct horizontal component (after M1) the noise should roughly halve.

### Timing (2026-12-06, and the first night's data)

- **Today:** the Zero's time service reports an offset of −1.0 ms (delay 0.3 ms) to
  the 3B+, which is synced to NTP servers within 0.5 ms. An independent bound from 200
  IMU requests: the Zero is **at most ~41 ms behind** the 3B+. (A direct SSH comparison
  gave a meaningless "1.4 s", because SSH and Python start-up on the Zero take ~3 s per
  round trip.)
- **On the first night** (sync logs don't survive reboots, as neither Pi has a clock
  battery): each locate came back on the 3B+ a **median of 0.116 s** (0.091–0.251 s)
  after the frame's Zero wall time. That is normal capture and transfer latency, so the
  Zero's clock was within ~0.1 s of the 3B+'s. The IMU uses the same clock.
- **So clock offsets can't explain the short-move "lag":** at most ~0.1 s against moves
  lasting 4–14 s.
- **A hint of physical lag:** across the night's session, 1-s tilt steps correlate best
  with encoder steps when the tube is taken to lag the encoder by **~0.5–1 s**. The
  correlation is weak (|r| ≈ 0.27) and broad; T0.4 and T1 measure it properly.
