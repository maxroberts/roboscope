# First night on the sky: 4 December 2026

The first night roboscope's own software pointed at and tracked real targets: Saturn
(about 20:30–22:40 PST), then Betelgeuse (blocked by a roof) and Sirius. This report
collects what was tried, what was measured, what it means, and what to do next. It was
a **windy night**, which matters for every noise and tracking figure below.

Figures and the numbers quoted with them come from `scripts/analyze_first_night.py`,
which reads the raw logs (listed in §7). The follow-on tests for the drive behavior in
§4.1 are in [test_plan_drive_lag.md](test_plan_drive_lag.md).

## Summary

- **Closed-loop tracking works.** With a reasonable calibration it held Saturn to
  **5.9 px RMS (2.7″)** over 9 minutes, within ~1.5× of the **~3 px centroid noise**
  measured with the motors stopped. That noise includes seeing and wind shake; a calm
  night will show how much is wind.
- **Open-loop tracking works once the rates are right.** On the calibration's rates it
  lost Saturn in about 10 s. On the rates closed loop had achieved it drifted
  **1.2 px/s**, and on the **sky model's rates** (site + time, no calibration) it held
  Saturn for **5 minutes at 2.5 px/s (1.1″/s)**. What is left is mostly **periodic error
  in the azimuth drive** (about ±6% of the rate, a ~13-minute cycle) and probably a
  small **base tilt**.
- **Find, search, lock works** when the target is within reach of the search: Saturn
  was re-found after two hub restarts. Sirius, about 80° away across the sky, wasn't
  within 1.5° of the prediction. Candidate causes are the manual steering and long
  slews in between (if the tube lags the motor, the encoders overstate how far it moved),
  base tilt, and the azimuth scale. The night's data can't separate them.
- **The main hardware question is lag between motor and tube.** During continuous slow
  tracking the tube follows the altitude encoder to within a few percent. During and
  right after short moves it is well behind: on average **only ~40% of the encoder's
  motion had arrived**. Across longer intervals the tube appears to catch up. The
  suspected cause is springiness (wind-up) in the drive plus stiction. The IMU used to
  see this is **not calibrated**, but the camera independently points the same way.
  This is why the camera calibrations didn't repeat and centering took several rounds.
- **Camera:** at prime focus, **0.457″/px** (effective focal length ~632 mm). Saturn
  tracks well at **50 ms × gain 4–8**; the response is linear up to saturation at
  exposure × gain ≈ 1,200 ms; gain 16 adds noise without signal.

## 1. Setup and timeline

Mount on mains power with a fresh 12.7 V battery for the motors; both Pis on mains;
camera at prime focus on the 102 mm f/6.5 refractor; home Wi-Fi; windy. Times are PST.

| Time | What happened |
|---|---|
| afternoon | Built camera calibration and closed-loop tracking (`mount/guide.py`); outdoor LED tests (mount battery at ~10 V; §4.4) |
| ~20:30 | Saturn found by hand in the camera (no finder, no eyepiece) |
| 20:36 | First calibration and first closed-loop tracking of Saturn |
| 20:44 | Second calibration (Saturn centered); altitude up/down test |
| 21:00–21:14 | Scripted data session: closed-loop baseline (P1), stationary drift (P2), third calibration (P3), open loop on calibrated rates (P4) and on learned rates (P5), single-axis response legs (P6); ended early when Saturn left the field |
| 21:14–21:20 | Saturn re-found twice by dead reckoning plus a spiral; tracking restarted |
| 21:20 | Firmware watchdog stopped tracking during the first exposure scan (§3.6) |
| 21:23–21:27 | Exposure and gain scan, 48 settings, Saturn held by tracking |
| 21:49 | Open loop at the rates closed loop had achieved |
| ~22:00 | Site entered; sky-model features built and deployed; counts per degree changed (§5) |
| 22:06–22:21 | Re-acquire after hub restarts (two successes); centering |
| 22:16 | Open loop on the sky model for 5 minutes |
| 22:22–22:38 | Closed loop with sky-model feed-forward; rate log every minute |
| 22:41–22:48 | Betelgeuse: slew and search behind a roof; Sirius: slew and 1.5° search, not found |
| ~22:55 | 2.5° spiral from the user's aim, not found; Sirius then found by eye and tracked until ~23:10 |

## 2. What was built that day

All in the camera hub on the 3B+ (`roboscope.camera.server --mount`), on the page's
Tracking panel, and tested in simulation (`tests/test_mount_guide.py`):

- **Calibration** from the target's drift with the motors stopped and each axis's image
  motion, giving plate scale, roll and the rates that cancel the drift; with gear-slack
  take-up before each run.
- **Closed-loop tracking**: a PI loop on the image error, each axis driven in one
  direction only (the user's choice, to keep backlash out); manual nudges re-center it.
- **Open loop** on the calibration's rates, and later on the **sky model's** rates.
- **Spiral search**, with an automatic stop on a bright detection.
- **Lock, re-acquire and find**: a lock records encoder and sky positions; the target's
  position now is predicted from it, then goto, search, closed loop. The lock survives
  hub restarts through a per-second position record.
- **Rate log**: every minute of closed loop, the encoder rates achieved against the sky
  model's rates.
- **Star finder fix**: the centroid window now grows for extended objects (§3.2).

## 3. Results

### 3.1 Plate scale

With the motors stopped (P2, 21:04), Saturn drifted **32.9 px/s** over 26 fixes. The sky
moves at 15.040″/s at Saturn's declination (+0.80°), so the scale is **0.457″/px**
(±0.006). That is 4.5% coarser than the nominal 0.4375″/px for 1.4 µm pixels at 660 mm,
an effective focal length of about 632 mm. The field is about 0.33° × 0.25°. Recorded in
`config/hardware_calibration.json` (`cameras.narrow.scale_arcsec_px`).

### 3.2 Locating targets

- **Speed:** 0.9–2.1 s per fix in the fast view (the camera switches to raw frames for
  each), 0.30–0.46 s in the raw view. The guide now switches to raw while it runs.
  After a change of exposure or gain, the first matching frame takes about 3.5 s.
- **Extended objects:** the out-of-focus LED (afternoon) was wider than the finder's
  fixed ±12 px window, so its centroid snapped to the 8 px block grid in ~30 px jumps
  and under-reported motion several-fold. The window now grows while the object is
  clipped and re-centers until stable. Saturn's disc and rings (~45″, ~100 px) needed
  the same fix.
- **Centroid noise:** with the motors stopped, Saturn's centroid scatters **3.1 px (x)
  and 2.6 px (y) RMS** around its straight-line drift (50 ms, gain 5). On this windy
  night that includes wind shake as well as seeing and measurement noise. It is the
  floor any tracking loop could reach at this sampling rate that night.

### 3.3 Exposure and gain

48 settings × 3 raw frames, with Saturn held by closed-loop tracking (21:23–21:27).

![Exposure scan: Saturn SNR and peak](figures/first_night/exposure_scan.png)

| Finding | Value |
|---|---|
| Response | linear: flux per (ms × gain) ≈ 548 (448–586) from 10 ms up; at 1–5 ms the wings fall below the detection threshold and flux reads low |
| Saturation | exposure × gain ≳ 1,200 ms (e.g. 100 ms × 12, 200 ms × 8); binned frames top out at 4,092 |
| Background noise (ADU) | 2.9 (gain 1), 3.3 (2), 4.5 (4), 5.9 (8), 7.5 (12), 11.7 (16) |
| Best unsaturated SNR | 200 ms × 4 (SNR ≈ 3,500) |

**Recommendations:**
- **Saturn and the bright planets, for tracking: 50 ms × gain 4–8.** That gives SNR
  1,200–1,700 with the peak at 30–60% of full scale, and quick frames. Centroid noise is
  set by seeing (and wind) at any SNR above a few hundred.
- **Brighter targets** (Sirius was ~3× Saturn's flux): lower the gain to 1–2.
- **Fainter stars:** longer exposures before more gain. Above gain 12 the gain is
  digital and only adds noise, consistent with the 2026-11-29 dark-frame measurement.
- **Settings reset to 10 ms × gain 1 when the hub restarts.** At those settings Saturn
  was ~25× dimmer than at lock time, which first broke re-acquire (§3.8). They should
  persist.

### 3.4 Closed-loop tracking

![Closed-loop error over 9 minutes](figures/first_night/closed_loop_error.png)

The longest clean run (20:55:34, 532 s, the second calibration's image model):

| | Value |
|---|---|
| Fixes | 1,166 at 2.19 per second |
| Error, after acquisition | **5.9 px RMS** (x 4.9, y 3.2 px); 95th percentile 9.7 px |
| Centroid noise floor (motors stopped) | x 3.1, y 2.6 px |

- **Within about 1.5× of the noise floor.** That floor included wind; the loop may do
  better on a calm night.
- **Azimuth (x) is worse than altitude**, with brief excursions of 10–20 px and one bad
  fix at 5.6 min. Azimuth's encoder motion is also irregular (12″ RMS around a straight
  line in P1), and its rate shows periodic error (§4.3).
- **With the sky model as feed-forward** (22:22–22:36), 15 one-minute windows held
  Saturn at **4.7–9.3 px RMS** (rate log), similar to the calibrated loop at its best,
  with no camera calibration of rates.
- **The fix rate fell to 0.7–1.0 per second** when other scripts were also locating
  (21:05–21:20). Locates should go through one place.
- **The integral term's limit (±0.005°/s) is too small** to recover from a bad
  feed-forward rate. After the third calibration the loop held Saturn with a steady
  offset instead of finding the true rate.

### 3.5 Calibration did not repeat

| Time | Scale (″/px) | Roll (°) | Axes apart (°) | Drift (″/s) | Az rate (× sid.) | Alt rate (× sid.) | Az slack (°) | Alt slack (°) |
|---|---|---|---|---|---|---|---|---|
| 20:36 | 0.892 | −94.7 | 95.1 | 27.5 | +1.614 | −0.737 | 0.051 | 0.024 |
| 20:44 | 0.779 | −91.0 | 88.4 | 25.4 | +1.447 | −0.769 | 0.051 | 0.047 |
| 21:05 | 2.810 | −96.6 | 95.2 | 87.1 | +1.022 | −3.315 | 0.036 | 0.038 |
| *true* | *0.457* | | *90* | *15.0* | *+1.35* | *−0.51* | | |

The "true" row: scale from the drift (§3.1), rates the encoders achieved while closed
loop held Saturn at 21:01–21:04 (§4.3).

- **The image directions are consistent:** roll about −91 to −97°, axes roughly
  perpendicular.
- **The magnitudes are not.** All three calibrations give a scale 1.7–6× too large,
  drifts faster than the sky can move, and altitude rates 1.5–7× too fast.
- **The likely cause is the motor-to-tube lag in §4.1.** Calibration measures image
  motion during short runs from rest, when only part of the encoder's motion has
  reached the tube. With the image motion per encoder degree underestimated,
  everything derived from it is wrong.
- **So calibration should now supply only the image directions.** Scale, rates and the
  image model can come from the sky model and the measured plate scale, as the
  sky-model feed-forward already does.

### 3.6 Robustness

- **Watchdog stop (21:20:11):** tracking ended with `EVT watchdog stopped`. The firmware
  stops the motors 1 s after the host goes quiet, but the hub's polling loop waits up to
  2 s for a reply, so a single lost reply produces this stop. These timeouts aren't
  logged. No under-voltage at the time.
- **Status crash:** the sky model returned numpy booleans and `/api/guide` failed to
  serialize them. Fixed on the night.
- **Brightness check:** re-acquire compared raw flux against the lock's flux, which
  broke when the camera settings reset. Fixed on the night: it now compares flux per
  exposure × gain.

### 3.7 Open-loop tracking

![Open-loop drift by rate source](figures/first_night/openloop_drift.png)

| Rate source | Drift |
|---|---|
| Third calibration's rates (P4) | 547 px in 9 s |
| Rates the closed loop had "learned" (P5) | 510 px in 13 s |
| Encoder rates measured during closed loop (21:49) | 219 px in 180 s, **1.2 px/s** |
| Sky model, recomputed each second (22:16) | 783 px in 312 s, **2.5 px/s (1.1″/s)** |

- **Open loop failed only because of wrong rates.** The "learned" rates in P5 were wrong
  too: the integral limit (§3.4) kept the loop from reaching the true rate after the bad
  third calibration.
- **The sky-model run's drift wasn't steady.** Over a few minutes it varied between
  −1.4 and −3.2 px/s in y and between 0.4 and 1.6 px/s in x. That fits the azimuth
  drive's periodic error (§4.3).
- **Part of the steady drift is the counts per degree.** That run used the 4,091
  counts/° set on the night; with 4,230 the commanded altitude rate is 3.3% faster
  (§5), which accounts for about 0.8 px/s of the y drift. The rest is plausibly the
  base tilt (§4.3).

### 3.8 Re-acquire and find

| Target | Started from | Result |
|---|---|---|
| Saturn (21:17) | last fix, encoder motion and measured drift (computed by hand) | found straight after the goto |
| Saturn (21:18) | in view, being centered | lost by my altitude sign error while centering; recovered by driving altitude down while watching |
| Saturn (21:22) | last fix + drift, after the 21:20 watchdog stop | found by the spiral after the goto |
| Saturn (22:07) | lock + sky model after a hub restart | **not found**: camera settings reset, so the brightness check rejected Saturn (fixed) |
| Saturn (22:10) | same, settings restored; lock 279 s old | found by the spiral (leg 3, ~13 s), at (2086, 1929) |
| Saturn (22:20) | same, after another restart; lock 141 s old | found by the spiral (leg 12, ~2 min), at (2122, 13): the lock had Saturn near a corner, so the goto aimed for a pixel close to the edge |
| Betelgeuse | Saturn lock + sky model, after a manual 120° slew | blocked by a roof |
| Sirius | same | **not found** within 1.5°; then not found by a 2.5° spiral from the user's aim |
| Sirius | user, by eye | found and tracked in closed loop |

- **The search itself worked** whenever the target was within reach.
- **The predictions for Betelgeuse and Sirius rested on a Saturn lock taken before a lot
  of motion:**
  - closed loop lost Saturn and the user steered by hand trying to catch it;
  - the hub restarted;
  - the user steered by hand again;
  - I slewed 120° in azimuth (at 2°/s) and searched.
- **The guide's prediction included all that motion, because it reads the encoders.**
  So it was right by the encoders, but if the tube lags or slips during moves (§4.1),
  the encoders overstate how far it actually went. My own quick estimate left out the
  steering before the restart, and differed from the guide's by 2.5°.
- **Even the guide's prediction was over 1.5° off.** The candidate causes are lost or
  lagging motion during the steering and slews, base tilt, and the azimuth scale (±1%
  of 120° is ±1.2°). The night's data can't separate them. A 2–3 star alignment fitting
  the pointing model's tilt terms, done without large unmonitored moves in between,
  addresses the last two; §4.1 addresses the first.
- **The spiral runs in mount coordinates** while the sky moves about 0.25° a minute. In
  a 10-minute search, Sirius moved about 2.4° relative to the pattern. Backlash on every
  reversal also makes the rings uneven.

## 4. Hardware

### 4.1 Lag between motor and tube

The IMU on the tube measures its tilt. Rotating in azimuth hardly changes gravity in the
sensor's frame, but altitude rotates it by exactly the tilt. So the angle the gravity
vector swings through, between one-second averages, measures how far the tube really
turned in altitude. The noise is about 0.025°.

![Tube tilt by IMU against encoder altitude](figures/first_night/imu_vs_encoder.png)

| Comparison (IMU ÷ encoder, altitude) | Value |
|---|---|
| **P1: 4 min of continuous slow tracking** (encoder −0.447°) | **0.97** (0.97–1.00, depending on the averaging windows) |
| **44 short moves of 0.05–0.25°** (nudges, calibration runs, legs; 0.01–0.03°/s), windows at the start and end of each move | **median 0.39**, range 0.10–0.97; upward 0.30, downward 0.46 |
| **5 pairs of fully still moments**, each bracketing ~97 s of mixed motion | **median 0.96**, range 0.35–1.35 |

**What this suggests:** while a short move is under way and just after it, the tube is
well behind the motor; over longer intervals it largely catches up. That fits
**springiness in the drive (wind-up) plus stiction**:
- at the start of a move the motor first winds up gear slack and compliance, and the
  tube barely moves;
- in continuous tracking the wind-up happens once, and then the tube follows;
- a reversal has to wind up the other way, plus the gear backlash;
- afterwards the tube may relax towards the encoder's position, or friction may hold it
  short.

The afternoon LED altitude curve (§4.2) bends upward, slow at first and steeper later,
as a soft spring with friction would. The tube's new weight imbalance and the lock or
clutch tension may set how big it is.

**How far to trust this:**
- **The accelerometer is not calibrated.** Its offsets (a few hundredths of a g) and
  scale errors (a few %) can bias these angles by up to roughly ±10%. They act the same
  way on continuous tracking and on short moves, so they can't turn 0.97 into 0.39.
- **The windows matter for short moves.** If an averaging window overlaps motion, a
  move looks shorter. The still-to-still comparison avoids that, but there are only 5
  such pairs, because tracking kept the mount moving almost all session.
- **The gyro can't help here.** Its noise (0.08–0.22°/s) is larger than the motion
  (0.01–0.03°/s), so neither its integrated rotation nor a timing correlation was
  usable.
- **Clock offsets are ruled out.** Checked afterwards (test plan, "Timing"): on the night
  the Zero's clock (IMU, camera) was within ~0.1 s of the 3B+'s (mount), against moves
  lasting 4–14 s. The night's data even hints that the tube lags the encoder by ~0.5–1 s
  (weak correlation), which would be physical.
- **The IMU at rest** (checked on 2026-12-06): it resolves ~0.005° with 10 s of
  averaging and drifts 0.004° in 10 minutes. But \|a\| reads 1.080 g, so it needs
  calibrating (T0.2) before its angle scale is trusted to better than several percent.
- **The camera points the same way, without the IMU.** The calibrations' image motion
  per encoder degree came out 40–85% below what the measured plate scale predicts
  (§3.5). Re-centering nudges moved Saturn a third as far as expected (§4.2).

**Not established:** whether motion is permanently lost or only delayed, how it depends
on speed, load and the lock, and whether azimuth behaves the same way. The tests in
[test_plan_drive_lag.md](test_plan_drive_lag.md) are designed to settle this, starting
by checking the instruments themselves.

### 4.2 Azimuth, and the afternoon LED test

- **The IMU can't see azimuth**, but the camera evidence is similar to altitude:
  re-centering nudges of 0.24°, 0.17° and 0.11° against the tracking direction moved
  Saturn 350, 330 and 320 px instead of about 1,040, 740 and 460.
- **In the afternoon LED test** (mount battery at ~10 V), azimuth − legs moved the image
  ~90 px and then stalled, and + legs showed a 0.45° dead zone. Altitude legs started
  slowly and steepened.

![LED image motion after each reversal](figures/first_night/led_backlash.png)

- **Slack taken up before calibration runs and tracking:**

  | | Azimuth | Altitude |
  |---|---|---|
  | Calibration take-ups | 0.036–0.051° | 0.024–0.047° |
  | Tracking take-ups | 0.024–0.044° | 0.013–0.023° |

  These are upper bounds on the slack from each starting state. Each includes the 25 px
  of real motion that ends the take-up.

### 4.3 Encoders against the sky

**What is being compared.** To keep a star or planet still in an alt-az telescope, each
axis has to turn at a particular speed, and those speeds change as the target crosses
the sky. Two independent sources say what they were for Saturn that night:
1. **The sky model** computes them from the site, the time and Saturn's position
   (skyfield). It knows nothing about the mount.
2. **The encoders**, read while closed-loop tracking held Saturn still on the camera.
   Whenever the image stays put, the axes must on average be turning at exactly the
   speeds the sky requires, so the encoders' speed in those minutes is a measurement of
   the required speed, in *encoder* degrees.

If encoder degrees were exactly sky degrees, the two would match. Where they don't,
the difference tells us about the mount. Speeds are given in **× sidereal**: 1×
sidereal = 15.04″/s (0.00418°/s), the speed at which the sky turns. An axis's
required speed can be above or below that, and negative when the angle is decreasing
(Saturn was setting, so its altitude fell).

![Encoder rates against the sky model](figures/first_night/rates_vs_sky.png)

**The first figure: the speeds themselves.**
- **The blue curve** is the sky model's required speed for Saturn from 20:30 to 22:45.
  Azimuth fell from 1.6× to 0.8× sidereal as Saturn moved west; altitude went from
  −0.36× to −0.75× as it sank faster towards the horizon.
- **Each orange dot** is the encoders' average speed over a 60-s window while Saturn
  was held: six windows at 21:01–21:04 (phase P1 of the session), one at 21:49 (just
  before the open-loop test) and fifteen at 22:22–22:36 (the rate log).
- **Gaps** are times without encoder logs taken while Saturn was held.
- **Reading it:** the dots sit on the curves to within a few percent, which already
  shows that the encoders' scales and directions are about right. Differences that
  small are hard to see at this scale, hence the second figure.

![Encoder rate divided by sky rate over the night](figures/first_night/rates_ratio.png)

**The second figure: each dot divided by the curve at the same moment.**
- **A ratio of 1** (dashed line) means the encoders turned exactly as far as the sky
  required.
- **1.05** means the encoder counted 5% more degrees than the sky moved.
- How a deviation behaves over time says where it comes from:

| If the ratio is... | it suggests... |
|---|---|
| constant, ≠ 1 | a scale error: wrong counts per degree |
| slowly changing with the target's position | the mount's base isn't level (tilt mixes the axes' motions) |
| oscillating | periodic error in the gears (a worm or gear tooth turning once per cycle) |
| scattered at random | measurement noise: tracking error over each 60-s window; small here (§3.4), about 0.2% of the rate |

All encoder degrees here use 3,085 and 4,230 counts/°. The 22:22–22:36 rate-log
entries were recorded at the night's 3,100/4,091 and are converted.

| Time | Azimuth | Altitude |
|---|---|---|
| 21:01–21:04 (60-s windows) | 0.98–1.04 | 0.95–0.97 |
| 21:49 | 1.011 | 0.969 |
| 22:22–22:36 (rate log) | **0.93 → 1.06 → 0.93** | **0.97 → 1.04**, rising |

**What the ratios show:**
- **Directions:** both ratios are positive, so the encoders count the same way as sky
  azimuth (from north through east) and altitude (upwards).
- **Azimuth: right on average, with periodic error.** In the 22:22–22:36 run the ratio
  went from 0.93 up to 1.06 and back to 0.93 over about 13 minutes. Its average is close
  to 1, so the scale is fine, but the drive turns alternately ~6% fast and ~6% slow. At
  Saturn's azimuth speed then (~0.9× sidereal), that's a rate error of about ±0.0002°/s,
  which adds up to roughly **±0.03° (±100″, ±240 px) of pointing error over each
  cycle**. In open loop the target wanders by about a fifth of the field's half-width
  each way; closed loop removes it. The 21:01–21:04 windows (0.98–1.04) are consistent with part
  of such a cycle. One cycle seen is not enough to pin the period down (TODO: a
  30-minute run).
- **Altitude: not a constant scale.** The ratio was 0.96–0.97 at 21:00–21:50 and rose
  to 1.04 by 22:36. A wrong counts-per-degree would give a constant ratio. A **base
  tilt** gives one that changes with the target's position: if the azimuth axis leans
  by about 1°, part of each azimuth turn becomes a change of altitude. With azimuth
  turning at 1.35× sidereal, that's ~0.024× sidereal, about 5% of Saturn's altitude
  speed, and its sign and size change as the azimuth changes. The night's
  counts-per-degree change assumed a constant scale error, which this rules out (§5).
  The pointing model's tilt terms, fitted from a few stars, measure the tilt directly.

### 4.4 Power

- **The afternoon tests ran on a mount battery at ~10 V.** The project rule is no motion
  tests on a sagging battery, so the afternoon's azimuth results need repeating on a
  full battery.
- **The night ran on a fresh 12.7 V battery**, with no under-voltage on either Pi.

## 5. Corrections to what was recorded on the night

- **Counts per degree.** On the night I changed them to 3,100 / 4,091 with ±1%, reading
  the sky-rate ratios as scale errors. §4.3 shows the altitude ratio drifts with
  position (a base tilt, not a scale), and the ±1% was overconfident. **To do:** restore
  3,085 / 4,230 with their original uncertainty; a pointing-model fit with tilt terms
  decides any refinement.
- **"Altitude slips upward only."** Both directions lag during short moves (upward more:
  median 0.30 against 0.46). Whether the motion is lost or only delayed is open (§4.1).
- **"The IMU confirms 4,230 counts/°."** It doesn't: the uncalibrated IMU's ±3% can't
  separate 4,230 from 4,091. The altitude drift in §4.3 is what argues against 4,091.
- **"The prediction for Sirius was off because of the user's steering."** The guide's
  prediction already allowed for the steering through the encoders. What the steering
  (and my slew) may have added is error from the motor-to-tube lag; that isn't
  established.

## 6. TODOs

Instruments and the drive, in daylight (see [test_plan_drive_lag.md](test_plan_drive_lag.md)):
1. **Calibrate the IMU** (accelerometer, six orientations) and validate its angles before
   using it to judge the mount (T0).
2. **Drive lag tests:** step response with long still periods, speed sweep, reversals,
   load (lock, balance, altitude), azimuth with the camera, supply voltage (T1–T6).
3. **Balance the tube** with its new load.
4. **Retest azimuth on a full battery** (§4.4).

On the sky:

5. **Calm-night repeat:** stationary drift and closed loop with the IMU logging, to
   separate wind from seeing in the ~3 px noise floor.
6. **Periodic error:** a long closed-loop run (30+ min) to measure the azimuth period and
   amplitude, then consider feeding it forward.

Software (items 7–14 **built 2026-12-06 and tested in simulation**; they still need
testing on the sky):

7. **Engagement policy** (test T7 in the plan):
   - gotos end in each axis's tracking direction (`MountJog.goto(approach=…)`, used by
     re-acquire and find);
   - pad nudges while closed loop holds move the hold point (`/api/guide/nudge`);
   - closed loop keeps a one-way axis at ≥ 10% of its base rate;
   - open loop on the sky model never stops an axis and reverses once when the rate
     changes sign.

   Still open: a camera-checked take-up at that reversal (meridian), and a deliberate
   altitude preload (T7d).
8. **Spiral in sky coordinates:** done. The mount follows the target's sky rates while
   spiralling; legs are measured against the sky; 0.15°/s by default (find: 0.1°/s).
9. **Calibration supplies only directions:** done when a sky model is present (scale
   and rates come from the plate scale and the sky). The "last move must be +" check is
   gone.
10. **Re-acquire and find:** done. A lock is stale after 5° of encoder travel or 30 min
    (travel recorded across restarts), and a stale lock gets the wider search. Centering
    on the target rather than the lock's pixel was done on the night.
11. **Hub polling:** done. POS waits at most 0.4 s, and failures are logged.
12. **Closed loop:** the integral limit is raised from 0.005 to 0.015°/s (absorbs a 3×
    rate error in simulation). Still open: one source of locates.
13. **Camera settings survive hub restarts:** done
    (`~/.local/state/roboscope/camera_settings.json` on each Pi).
14. **Counts per degree:** restored to 3,085 / 4,230 (§5).
15. **The session script's view handling and the stuck waiter:** moot. The script was a
    one-off (not in the repo), and the waiter ended when the 3B+ was powered down.

Alignment and pointing:

16. **Alignment strategy: goto → search → lock** as the core loop, with 2–3 stars to fit
    the setup and tilt terms (`align.PointingModel`), avoiding large unmonitored moves
    between the stars. Proposal for review:
    [alignment_design.md](alignment_design.md).

Field use:

17. **Exposure presets** on the page: 50 ms × 4–8 for planets, longer for stars.

From the user:

18. **GPS module** for site and time; it also covers the real-time-clock TODO.
19. **A startup chime** in the spirit of the ETX handset, through a small speaker.

## 7. Data and reproduction

Raw data (git-ignored, under `data/`; copied from the hub's `~/roboscope/data`):

| Path | Contents |
|---|---|
| `night_20261204_210026/` | the 21:00 session: `phases`, `fixes`, `mount` (10 Hz), `imu` (20 Hz), `guide`, `legs`, raw frames |
| `guide_pi/` | the hub's `data/guide/`: calibrations, closed-loop logs (to 23:11, Sirius included), `rates_log.jsonl`, `guide_sky_20261204_221606.csv`, `openloop_runs.jsonl`, `reacquire_log.jsonl`, `lock.json`, `position.json` |
| `openloop_20261204_214920.jsonl` | open loop at measured closed-loop rates |
| `expscan_20261204_212317/` | exposure scan frames and `settings.jsonl` |
| `backlash_20261204_162401.json`, `backlash_20261204_163855.json` | afternoon LED runs (the first invalid, §3.2) |
| `alt_slip_20261204_204751.json` | the 20:47 up/down altitude test |
| `hub_journal_20261204.txt` | the hub's log, 15:00–00:30 |
| `night_20261204_stream.mjpeg` | 30 minutes of the camera stream, from 21:08 |

Regenerate the figures and `figures/first_night/summary.json` with
`uv run python scripts/analyze_first_night.py` (it needs `data/site.json` for the sky
model; the site itself appears nowhere in the outputs). Related notes:
[hardware_findings.md](hardware_findings.md) (2026-12-04 entries) and
[PLAN.md](PLAN.md).
