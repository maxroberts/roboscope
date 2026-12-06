# Hardware findings log

Facts established by experiment on our hardware, with date and evidence. The plan
(`PLAN.md`) and code docstrings should agree with this file. Where the Meade doc and our
hardware disagree, this file wins.

## 2026-11-24: serial link and handbox identity
- The base's AUX port does not answer LX200 queries at any baud from 1200 to 115200.
  Tested with both the PL2303 and FTDI cables. The LX200 interpreter lives in the
  handbox.
- Working link: FTDI FT232R cable (`/dev/cu.usbserial-A9IDYQVP`) into the AudioStar's
  RS-232 jack, 9600 8N1. 800/800 position queries OK, ~60 ms each.
- Handbox: `:GVP` "Autostar", `:GVN` "A4S2", `:GVD` "Sep 21 2018". Starts in high
  precision.
- Replies: degree byte 0xDF, ':' before seconds (e.g. `+00\xdf00:00#`).
- `:GW#` replies 3 characters with **no '#'** (e.g. `AN0`).
- `:GpB#` gets no reply.
- The handbox clock was unset (reported 2019-01-17).

## 2026-11-24: first guarded motion test (`scripts/motion_probe.py`)
Data: `data/motion_probe_20261124_072226.jsonl`. Handbox unaligned (`AN0`).
All speeds are from the handbox's own readback, not independently measured.

**Azimuth**
- Readback updates during motion. `:Me` (east) *decreases* `:GZ` azimuth; `:Mw`
  increases it.
- Steady-state speeds from mid-move samples:
  - `:RG` (guide): ~0.0035–0.0037 °/s, about 0.85× sidereal.
  - `:RC` (center): ~0.36–0.37 °/s.
  - `:RM` (find): ~0.71 °/s.
  - Readback updates lag by about 0.3 s after a start command.
- **Direction asymmetry at guide rate:** after 3 s east (−0.0125°), 3 s west moved only
  +0.0009° and then stopped changing. Possibly backlash take-up hidden from readback.
  Unexplained; needs independent (camera) measurement.
- The east/west pairs did not cancel exactly. Net azimuth error after the whole sequence:
  −0.033°.

**Altitude**
- `:Mn`/`:Ms` at `:RC` and `:RM` produced **no change** in `:GA`.
- Re-run with the user watching (altitude steps only, data
  `data/motion_probe_20261124_083828.jsonl`): the mount **visibly and audibly tilted**.
  The side angle scale moved about 1°, consistent with 3 s at `:RC` ≈ 1.1°. `:GA`
  stayed `+00ß00:00` throughout.
- **Conclusion:** the altitude drive works over serial, but the unaligned handbox does
  not report altitude. Altitude feedback must come from elsewhere (accelerometer,
  camera, or the motor bus).
- Follow-up checks, same day:
  - **Command check:** the driver sends exactly `:GA#` (the documented "Get Telescope
    Altitude"). The reply is all zeros in both high (`+00ß00:00#`) and low
    (`+00ß00#`) precision. `:GR`/`:GD` are also stuck at 0 while unaligned.
  - **Larger moves:** `:RM` + `:Mn#` for 7 s, then `:Ms#` for 7 s. `:GA` stayed 0
    throughout.
  - **Direction and rate:** two identical `:RM` + `:Mn#` 7 s moves with a pause. The
    user saw the mount tilt the (future) tube front **up**, "roughly 5 degrees each
    time" on the side scale (coarse). So **north = up**, ~0.7 °/s at `:RM`, matching
    azimuth (0.71 °/s), and the two moves looked the same size. `:GA` stayed 0 for all
    17 samples.
  - Return and crude backlash check: two `:RM` + `:Ms#` 7 s moves (the first one a
    reversal). The user read "pretty close to 9-10˚ total" down on the side scale,
    matching the ~10° up. **No altitude backlash or slip detectable at the scale's
    ~1° resolution.** Smaller backlash needs the accelerometer or camera.
- Not tested: whether `:GA` starts updating once the handbox is aligned. We don't plan
  to use its alignment.
- Bench condition: no optical tube mounted (mount arm only), so balance and load differ
  from real use.

**Pulse guide**
- `:Mgw2000`/`:Mge2000` produced no readback change. At the 67% sidereal guide rate
  reported for the #497, 2 s would be ~0.0056°, which is resolvable at 1″ readback.
  Treat `:Mg` as not working on A4S2 in this state.

## 2026-11-24: full read-only query sweep
Every "get" command in the protocol doc was sent to the A4S2 handbox.

**Position outputs**
- `:GZ` azimuth, `:GA` altitude, 1″ resolution.
- `:GR`/`:GD` RA/Dec, derived from alt/az and the handbox's site and time.
- `:D` slewing flag; `:GW` status (`AN0`, no '#').
- There is no raw encoder, motor-current, temperature, limit-switch or focuser output.
  These positions are the handbox's estimate. If they come from motor-shaft encoders,
  as I believe (not documented for the NG), they can't see gear backlash, skipped
  teeth or clutch slip.

**Other replies**
- `Gh` high limit `71ß#` (71°); `Go` low limit `-05ß#` (−5°).
- `GT` `+60.1#`; `GH` `0` (no '#'); `Gc` `(24)#`.
- `GM`/`GN` site names; `GO`/`GP` `<AN UNUSED SITE>`.
- `Gb +20.0`, `Gf -05.5`, `GF 015'`, `Gl 000'`, `Gs 000'`, `Gq SU`, `Gy GPDCO`;
  `Lf` "Objects: 0"; `LI` static M31 string.
- `G0`/`G1`/`G2` reply `#` (empty).

**No reply:** `GE`, `Ge`, `Gm`, `GpB`, `GpH`, `GpS`, `h?`, `FB`, `Fp`, `fT`, `fC`, `??`.

## 2026-11-24: HBX port measurements (user, multimeter)
- **+12 V measured between pins 1 and 8.** This matches the expected ETX-60 map (pin 1
  Vbat, pin 8 ground) in its newer numbering direction (telescope_interface.md §5).
- **The "data" pins read as shorted to each other.** Consistent with a single shared
  data line ("the early ETX60 has all data lines joined"; DS mounts use "a common data
  line and 2 clocks"). The other pins were hard to measure.
- Still to confirm: exactly which pins are joined (expected 3, 5, 7); that the clock
  pins (expected 2, 4, 6) are not joined to data or to each other; and the idle voltage
  on pins 2–7. Continuity should be measured with power off.
- Follow-up (user, multimeter):
  - **Continuity (power off):** confirmed as expected. Data pins joined; clock pins
    isolated.
  - **Idle voltage, HBX unplugged, on a ~10.5 V battery:** pins 2–7 read **~5 V below
    pin 1 (Vbat)** but **0 V against pin 8 (ground)**, repeatably.
    - *Interpretation (hypothesis):* the bus lines float when no master is attached,
      because the pull-ups are on the master side. The meter's input drags a floating
      line toward whichever reference it's measured against. Against Vbat, the line
      rises until the motor board's input clamp holds it at about its own logic supply
      (≈5 V + a diode drop), giving ≈10.5 − 5.5 ≈ 5 V below Vbat. That also suggests
      ~5 V logic on the motor boards.
    - *To confirm:* measure pins 2–7 against pin 8 with the handbox connected through a
      breakout. They should idle near 5 V, with clock activity during polling.
  - **On 12 V wall power with the HBX port unplugged, the mount started moving, every
    time** during these tests.
    - *Likely cause (hypothesis):* noise from the AC adapter and the probes reaches the
      floating clock/data lines, and a motor board decodes a stray command.
    - The user reports it **only started when pins were touched**, but **once started,
      the motion persisted through power cycles**.
    - Unexplained. Candidates:
      - a power-off too short to drain capacitors, so the motor-board chip keeps its
        state;
      - immediate re-triggering at power-up from noise on the floating bus;
      - state stored in the motor board's non-volatile memory (no evidence for this).
    - Open questions: the nature of the motion (axis, direction, speed), how long power
      was off, and what finally stopped it.
    - Until resolved: pull the plug if it moves; keep it off for ≥30 s; attach the
      handbox before re-powering; loosen the clutches while probing.
    - **Safety rule:** don't power the base with the HBX port empty. Our controller
      must enable pull-ups and hold the bus idle before the mount is powered on.

## 2026-11-24: standard Ethernet cable on the HBX port shuts the mount off
- The user connected a regular (straight-through) Ethernet cable to the HBX port. The
  base power light went **off immediately** when switched on.
- The handbox was attached at the far end (user).
- **Explanation, supported by community sources:** the stock Meade HBX coil cord is
  reversed, pin 1 ↔ pin 8. Weasner "Autostar cable" compilation
  (http://www.weasner.com/etx/autostar/as_cable3.html):
  - S. Bird 2004: "1-8, 2-7, 3-6, 4-5, 5-4, 6-3, 7-2, 8-1 ... It is easy to get the
    connections wrong, i.e., 1 to 1, 2 to 2, etc., TAKE CARE!"
  - P. Smith 2007: "1 -> 8 / 2 -> 7 / ... / 8 -> 1".
  - R. Seymour: "connect pin 1 to pin 8 of the far end".

  A straight-through replacement therefore puts base +12 V (pin 1) on the handbox's
  ground pin and base ground (pin 8) on its supply pin: reversed polarity, so
  protection trips.
  - Straight Ethernet works only as an *extension in series with* the stock cord (via a
    coupler), which keeps the overall mapping reversed (same page).
  - Dissent: R. Allen (2008, weasner.com/etx/autostar/2008/497HBXcable.html) calls the
    cord "real 1:1". This conflicts with the majority view and is not adopted.
  - This also explains EQMOD-ETX's mirrored pin numbering: one set counts at the
    handbox end, one at the base. Our numbering is at the **base socket** (+12 V on
    pin 1, measured).
- Pending: confirm the handbox still works on its own cord.
- **Rule:** never connect the handbox through a straight-through cable. For our
  controller's cable, identify each conductor by measurement at the cut end; don't trust
  wire colors or pin numbers.

## 2026-11-24: direct motor-bus control from an Arduino Uno (no handbox)
Setup:
- `firmware/hbx_probe` on an Uno, wired to the base HBX socket: pin 6 → D2 (Az clock),
  4 → D3 (Alt clock), 2 → D4 (AUX clock), joined data → D5, each via 820 Ω; pin 8 → GND;
  pin 1 (+12 V) unconnected.
- Power order: Uno running first, then mount on battery. Clutches as found (engaged).
- Host link: a bridge process holds the Uno's port open so it never resets while the
  mount is powered. Opening the port on macOS resets the Uno even with DTR/RTS held low.

Results:
- **Mount off, Uno wired:** data line reads 0. The pull-up current flows into the
  unpowered board's input clamp, so keep this state brief.
- **Mount on:** data line reads 1. **Both motor boards acknowledge the handshake**
  (data pulled low within ~8–52 µs; released within ~32–44 µs).
- `GetMotorType` (`0x0B`): **`0x0C` on both axes**, repeatable.
- `GetStatus` (`0x08`): well-formed replies (delta 0, PWM 0, err 0 at rest). 200
  consecutive polls without error.
- Hand-turning test: inconclusive by design. The encoder is on the motor; with the
  clutch engaged the worm can't be back-driven by hand, and with it released the motor
  doesn't turn.
- **`SlewForward` (`0x07`) for 250 ms then `Stop` (`0x05`):** three runs. Each time the
  Stop was acknowledged on the first try. The user observed azimuth rotate **~1°
  clockwise (viewed from above)** and stop.
  - **But `GetStatus` returned delta 0 and PWM 0 on every read after each pulse.**
  - Hypothesis: the encoder LEDs are unset because no handbox initialized them.
    EQMOD-ETX runs Stop, Sleep `0xE4`, CalibrateLED `0x04`, waits 4 s, then reads
    GetLEDI `0x09`. Johansen says the handbox stores per-axis "Calibrate" values that
    set encoder LED brightness.
  - Next test: read GetLEDI; calibrate if 0; read status mid-pulse.

**Conclusion:** the NG's motor boards speak the ETX/DS motor protocol (handshake,
`0x0B`, `0x08`, `0x07`, `0x05` verified). The handbox is not needed to move the mount.
Encoder readout is not yet working.

## 2026-11-24: encoder readout working (sketch v2)
- With the 47 kΩ pull-ups in place, the Uno was **reset (port re-open) and re-flashed
  (upload) with the mount powered**, the user watching. **Nothing moved.**
- **GetLEDI (`0x09`) at power-up: 253 on both axes** (no handbox).
- **CalibrateLED sequence** (Stop `0x05` → 100 ms → Sleep `0xE4` → 100 ms → CalibrateLED
  `0x04` → 4 s): LED setting becomes **189 (Az)** and **169 (Alt)**. Johansen quotes
  handbox calibrate values of 199 and 183 for a DS mount.
  - The first GetStatus after calibrating showed +316 (Az) and +441 (Alt) counts, and
    Alt's error bit was 1 once. So calibration may turn the motor slightly (whether it
    visibly moved: pending user report).
  - Not yet known whether the setting survives a power cycle (assume not: the handbox
    presumably sets it at every power-up).
- **After calibration, encoder counts work.** 250 ms full-speed pulses (PWM 255 mid-slew):

  | Axis | Direction | Mid-slew delta | Delta after stop | Total |
  |---|---|---|---|---|
  | Az | fwd (CW from above) | +549 | +2488 | +3037 |
  | Az | rev | −1298 | −2574 | −3872 |
  | Alt | fwd (direction not yet observed) | +544 | +2733 | +3277 |
  | Alt | rev | −1249 | −2964 | −4213 |

  - No counts while idle.
  - The sign follows direction.
  - **Reverse runs ~25–30% farther than forward on both axes**, and is ~2× further
    along at mid-slew. Consistent across axes, so probably motor-board behavior
    (spin-up), not mechanics. Unexplained.
  - Counts per degree: not yet calibrated. One 250 ms Az fwd pulse looked like "~1°" by
    eye (3037 counts). Johansen's DS figure (1.369 counts/arcsec) would make it ~0.6°.
    Needs ground truth (camera or accelerometer, or a large move against the setting
    circle).
- Host tooling: the bridge's reply timeout (3 s) was shorter than `calibrate` (~4.3 s),
  so the calibrate replies were lost; the read-back via `ledi` confirmed the result.
  Fixed in `scripts/hbx_bridge.py` (now 15 s, to cover `run`).

## 2026-11-24: backlash vs. direction (azimuth, 250 ms full-speed pulses, encoder counts)

| Order | Pulse | Mid-slew | Total |
|---|---|---|---|
| 1 | rev (after fwd: reversal) | −1175 | −3816 |
| 2 | rev | −1225 | −3802 |
| 3 | fwd (reversal) | **+1323** | **+3985** |
| 4 | fwd | +535 | +2969 |

- **Forward shows a reversal effect:** the first fwd after a rev is ~2.5× further along
  at mid-slew and ~1000 counts longer in total than the next fwd. This is consistent with
  backlash: the motor spins up unloaded through the gear slack before it engages.
- **Reverse runs long whether or not it's a reversal,** so there's also a
  direction-dependent difference (motor drive, or a load that differs by direction).
- The encoder is on the motor, so it can't tell slack from real axis motion. The true
  backlash angle needs ground truth (camera or accelerometer).

## 2026-11-24: regulated speed control (sketch v3 `run`, SpeedStart `0x01`)
- The encoder LED settings **survived an Uno reset/upload** (189/169), since the motor
  boards stayed powered. Persistence across a mount power cycle is untested.
- Speed argument: 24-bit signed two's complement, MSB first; the sign is the direction
  (EQMOD-ETX).
- Expected scaling, from EQMOD-ETX's "ETX-xxx, DS-xxx" gearing (36 vanes × 4 × 205.333
  × 60-tooth worm ≈ 4,928 counts/°) and SIDEREALRATE = 6460.09 × counts/arcsec: speed
  value ≈ 429.5 × counts/s, so 1× sidereal = 8,844.

| Axis | Speed value | Duration | Steady counts/s | Expected | PWM range | Total counts |
|---|---|---|---|---|---|---|
| Az | 8,844 (1×) | 5 s | **20.0** | 20.6 | 0–96 | +101 |
| Az | 88,440 (10×) | 5 s | **205.7** | 206 | 0–192 | +1,064 |
| Az | 530,640 (60×) | 3 s | **1235.3** | 1236 | 0–255 | +3,847 |
| Az | −530,640 | 3 s | **−1235.3** | −1236 | 0–255 | −3,844 |
| Alt | 88,440 | 3 s | **203.6** | 206 | 0–176 | +641 |
| Alt | −88,440 | 3 s | **−204.2** | −206 | 0–176 | −641 |

- **The motor boards regulate speed to the commanded value** (PWM varies, the rate
  holds), matching the formula to within ~1% at 10× and above.
  - Forward and reverse are symmetric under regulated speed. The fwd/rev asymmetry seen
    earlier comes from the open-loop full-speed slew commands (`0x06`/`0x07`).
  - Coast after Stop: ≤ 20 counts.
  - All stops acknowledged on the first try.
- Still unverified: the counts-per-degree figure for the NG itself (the 4,928/° comes
  from EQMOD-ETX's DS table; the NG's gearing may differ). Needs ground truth.

## 2026-11-24: counts per degree from large moves (`scripts/hbx_large_move.py`)
- Out-and-back legs at speed 530,640 (~1,235 counts/s), chained 10 s `run`s, with 10 s
  pauses for the user to read the angle. Raw output in `data/large_move_*.txt`.
- Each 10 s run gave 12,456–12,505 counts (±0.2%) on both axes.

| Axis | Out | Back | Net | User-read angle | **Counts/°** |
|---|---|---|---|---|---|
| Alt | +148,120 | −148,194 | −74 | 35° | **≈ 4,230** (±3% for ±1° reading) |
| Az run 1 | +148,012 | −148,042 | −30 | 48° | **≈ 3,085** (±2%) |
| Az run 2 | +148,058 | −148,087 | −29 | 48° (repeatable) | ≈ 3,085 |

- **The NG's gearing differs from EQMOD-ETX's DS figure (4,928/°) and differs between
  axes.** Cross-check: an earlier single Az pulse of 3,037 counts looked like "~1°"
  (3,085/° → 0.98°).
- Both axes returned to their starting marks (user), consistent with the small encoder
  net. **No slip seen.**
- **Azimuth shows significant backlash** on reversal (user, by eye). It's taken up on
  reversal and returned, so it doesn't show at the end point. Size unmeasured; the
  encoder can't separate slack from motion.
- Derived (with these figures): 1× sidereal (15.041″/s) = **12.9 counts/s (Az)** and
  **17.7 counts/s (Alt)**, i.e. speed values ≈ **5,540 (Az)** and **7,590 (Alt)** at
  ~429.5 per count/s.
- **Safety miss:** the "30°" target used the DS figure, so azimuth actually travelled
  **48° from start, past the user's ±45° cable limit.** Rule since: targets and limits
  use measured counts/° with margin, and a short calibration move comes before any long
  move on unverified scaling.

## 2026-11-24: our motor controller on hardware (firmware/mount_controller + MotorController)
Bench test (`scripts/mc_bench_test.py`; log `data/mc_bench_20261124_215254.log`). Az
was kept within ±3° of boot, inside the user's ±10° rule for this session.

| Test | Result |
|---|---|
| Watchdog (host silent, Az 0.1°/s) | `EVT watchdog stopped` 1.0 s after the last command; moved 0.101° ✓ |
| `0x00` SpeedChnge while moving | Alt +423 → +843 → −419 counts/s vs commanded +423/+846/−423, incl. a direction reversal ✓ (first verification of `0x00`) |
| Sidereal on Az (12.89 cps) | 12.54 cps over 20 s (see the low-speed sweep below: within measurement noise) |
| Predictive soft limit at +0.5° (Az, 0.3°/s) | `EVT limit` and stop at +0.439°; a further SPEED toward the limit refused ✓ |
| `move_by` Alt ±5°, Az ±3° (0.3°/s), ×2 | All errors within ±0.025° (encoder frame) ✓ |
| Net after everything | Az −0.011°, Alt +0.002° (encoder) |

Low-speed sweep (`data/lowspeed_*.txt`), 0.5×–32× sidereal, both signs, both axes:
- 28 measurements, **measured/commanded ratio 0.982–1.016**, no consistent bias.
- That's at the resolution of the measurement: positions update every 100 ms per axis,
  so a 6 s window carries ~±1.7% timing uncertainty.
- Conclusion: the boards' speed regulation is accurate to at least ~±1.5% from 0.5× to
  60× sidereal. Tracking should still close the loop on encoder position.
- Firmware improvement for finer measurement: timestamp each axis's position update in
  the POS reply.

All encoder figures are motor-side; backlash and slip are not visible to them.

## 2026-11-24: mount found unpowered; firmware v2 adds link-health checks
- A two-axis test was refused at boot with "not calibrated". `CAL` then failed with
  "noack az": the motor boards weren't answering. The mount was apparently off, or its
  battery was exhausted after the long session (to confirm with the user).
- Gap found: firmware v1's `POS` kept returning stale positions with no sign that the
  boards had gone silent, and its boot flag conflated "uncalibrated" with "not
  answering".
- **firmware/mount_controller v2:**
  - Tracks per-axis link health: 3 unacknowledged polls in a row mean the link is down.
  - Stops both axes and emits `EVT link <axis> down` if this happens while moving.
  - Refuses SPEED while a board is down.
  - Reports `linkaz/linkalt` in POS.
  - Boots with `ledi_az/ledi_alt/linkaz/linkalt`.
  - Verified with the mount off: boot `calibrated=0 ledi_az=0 ledi_alt=0 linkaz=0
    linkalt=0`, and SPEED refused with "motor board not answering (mount off?)".
- To check at the next power-up: the LED settings should read 253 again, meaning they
  reset on a mount power cycle, so `CAL` is needed every power-up.

## 2026-11-24 ~22:04: false runaway — Az board reporting garbage (incident)
What happened:
- The mount was on battery (user measured 10.5 V earlier → **10.0 V** during this
  testing; the user measured at some point during the window).
- The boards had stopped answering (previous section).
- A monitor (firmware v2, commanded speed 0 on both axes) saw the **Az board come back
  answering at 22:04:18 already reporting full drive**: PWM 252, position falling
  ~7,800 counts/s. The link dropped out every few seconds. The total by 22:05 was
  −368,361 counts ("≈119°").
- **The user saw nothing move.** The deltas were all exact multiples of 1,949 counts
  per poll (−3,898, −5,847, …), i.e. a stuck bit pattern. **These were garbage
  replies, not motion.**
- The most likely cause is a low-battery brownout leaving the Az board's
  microcontroller in a bad state. Probing the HBX pins while measuring may have
  contributed; not confirmed.
- A host STOP was sent. The board then went silent; the user power-cycled the mount.
  After the power cycle both boards answered cleanly, and **GetLEDI read 253 again:
  confirmed, the LED calibration resets on every mount power-up.**

Firmware gaps exposed:
1. Limits, watchdog and link checks only acted on axes the firmware had *commanded*.
   An axis moving (or claiming to move) at commanded speed 0 was never stopped. Had
   this been a real runaway, the cables would have been at risk.
2. Implausible status values were accepted into the position.

Fixes (firmware/mount_controller, same day):
- **Uncommanded-motion guard:** at commanded speed 0, PWM > 0 or |delta| > 20 per poll
  makes the firmware send Stop on every poll and report `EVT uncommanded`. A board
  whose link comes back up is sent Stop first (`EVT link <axis> up`).
- **Plausibility check:** |delta| > 1,500 per poll (an axis can't exceed ~1,200 per
  100 ms poll even at full slew) is treated as a bus error (`EVT garbage`). It's not
  added to the position and counts toward link-down. That would have rejected every
  delta in this incident.
- Verified after upload: clean boot (`ledi 253/253`, both links up), idle status
  clean, no events.

Rules adopted:
- Don't probe the HBX pins while the mount is powered.
- Don't run motion tests on a sagging battery; use fresh cells or the 12 V adapter.

## 2026-11-24 ~22:10–22:15: the board fault recurs; guard tuning; resync attempt
- **Health check after the mount power cycle** (22:10, battery): CAL → 189/169.
  - Az ±0.5° and Alt ±1° `move_by`: errors ≤ 0.03°.
  - Simultaneous two-axis moves: +0.61°/+0.64° vs 0.6° commanded, back to within
    0.03°.
  - No link drops, no garbage. **Motion is healthy.**
  - But the new uncommanded-motion guard **fired 6 false alarms** (deltas 30–95, PWM 0):
    normal coast just after commanded stops and CAL.
  - Fix: a 1.5 s grace after any stop or CAL, and delta-based detection needs 2
    consecutive polls (PWM > 0 still triggers once the grace has passed).
  - Not yet re-verified on hardware, because of the next point.
- **The fault recurred on the next Uno reset** (the firmware upload at ~22:11): Alt
  silent, Az sending the same garbage (delta −1949, PWM 252) ~2 s after boot.
  - The plausibility check rejected all of it: the position stayed 0, the link stayed
    down, motion was refused. ✓
- **Pattern:** both occurrences were at the first Uno reset after a session of
  continuous polling. Resets with the idle `hbx_probe` sketch never caused it.
  - Hypothesis: a reset landing mid-transaction leaves a board's bit receiver out of
    step until power-cycled. Low battery (10.0 V) may contribute.
- **Mitigation tried:** EQMOD-ETX's resync (clock high 500 ms, low 500 ms, high 250 ms)
  at boot and as `RESYNC`.
  - The boot resync did not clear the fault.
  - The `RESYNC` command reported links still down, **then ~1–1.5 s later both boards
    came back clean** (link up, PWM 0).
  - **Inconclusive:** pending whether the user power-cycled the mount at that moment.
- Open: the cause of the board fault; whether resync clears it; whether a clean
  shutdown of polling before a reset (or not resetting the Uno at all: a host that
  keeps the port open) avoids it.

## 2026-11-24 ~22:15–22:30: reset-wedge experiments and auto-recovery
User confirmed **no mount power cycle** happened at ~22:14, so the boards recovered
without one.

Experiment 1 (`data/reset_experiment_*`; read-only, 6 Uno resets while the firmware
polled):
- **5/6 resets left both boards out of bus sync:** links down, Az sending the −1949 /
  PWM 252 garbage, Alt silent.
- **A RESYNC command a few seconds after boot recovered them every time** (0.4–0.9 s
  after it).
- The boards **kept their LED calibration** (Alt still read 169 in trial 2). Their
  microcontrollers aren't rebooting; they lose bit sync.

Experiment 2 (`reset_experiment2_*`): the resync at boot, plus 600 ms of settle time
and Stop retries spaced 20 ms apart → still 5/6 wedged. **Why the boot resync fails
while a later one works is unexplained.**

Experiment 3 (`reset_experiment3_*`): firmware **auto-recovery** (resync when a link
has been down ≥2 s while stopped, at most every 5 s) → **6/6 healthy 4.7–5.3 s after
reset**, one auto-resync each.

Final motion health check (`data/health_*`, after `wait_healthy()` + CAL):
- Az ±0.5°, Alt ±1°: errors ≤ 0.02°.
- Two-axis simultaneous: +0.63/+0.62° out, back to within 0.02°.
- **No uncommanded-motion false alarms** (guard tuning verified), no garbage during
  motion.

Known gaps carried to the next session:
1. **Root cause of the wedge** is unknown: a reset mid-transaction is suspected, but
   the boot resync doesn't clear it.
2. After auto-recovery the firmware still reports `cal=0`: the resync's LED re-read
   ran before the links were back. Fix: re-read the LED setting on each link-up
   transition.
3. Counts lost while a link is down are not recovered, so the position is invalid after
   a wedge. Absolute reference (camera, accelerometer) will fix this; for now, re-zero.

## 2026-11-25 morning: wedge root cause found — the boot resync
Setup: mount on the **12 V adapter** (no battery). Read-only experiments: each builds
`mount_controller` with a compile-time variant, uploads it, then does N port re-opens
(Uno resets while the firmware polls). Logs: `data/wedge_*.txt`.

| Boot variant | Healthy at boot | Notes |
|---|---|---|
| Boot resync (last night's default) | **0/6** | rules out low battery (hypothesis 4) |
| 5 s quiet, then resync | 0/6 | rules out "boards need quiet time" (1, 2) |
| 200 clock bits drained, then resync | 0/6 | 2 trials then self-recovered in <1 s |
| Resync; 100 ms pause after boot Stop | 0/6 | rules out Stop→query timing (6) |
| **No boot resync** | **5/6**, then **11/12** | zero garbage |

- **Root cause of the repeated wedges: the boot resync itself** (EQMOD-ETX's long
  clock pulse: high 500 ms, low 500 ms, high 250 ms). It re-synchronizes a board that
  is already wedged, but on a freshly started board it *causes* the wedge. Why it acts
  differently in the two states is unknown. The resync was added last night as a fix
  (~22:13); every boot after that wedged.
- **Ordinary resets** (port re-open while polling) without the boot resync: **16/16
  healthy**. The "reset mid-transaction" hypothesis is not supported.
- **The reset during a firmware upload** wedged the boards 2/2 times (the first trial
  after each flash). The upload keeps the Uno in its bootloader longer. Auto-recovery
  cleared both (4.3 s, 6.9 s).
- Last night's original wedges came before the boot resync: the 22:03 one during the
  low-battery brownout, the 22:11 one right after an upload. Both are consistent with
  the above.
- **Firmware changes:** `BOOT_RESYNC` now defaults to 0. Resync stays available as
  auto-recovery and the `RESYNC` command, where it works. The LED calibration is
  re-read on every link-up transition, so `cal=` is correct after a recovery. The
  experiment knobs that made no difference were removed.
- **Health check on the fixed firmware** (`data/health_20261125_*`):
  - healthy 0.3 s after boot with no resync;
  - CAL → 189/169, `cal=1`;
  - Az ±0.5° and Alt ±1° moves within 0.011°;
  - two-axis +0.61/+0.60° out and back to within 0.005°;
  - no events.

## 2026-11-25 evening: camera Pi USB link, boot time, 3B+ SD card
Setup: the camera Pi (Pi Zero W, Trixie) powered and connected by one micro-USB data
cable from its "USB" port to the Mac; Wi-Fi up as well. Config:
`hardware/camera_pi/` (deployed with `scripts/deploy_camera_pi.sh`). Throughput and
reboot tests were ad-hoc scripts (not kept); the numbers are their printed output.

**Throughput, Zero → Mac** (10–30 MiB of random data, 2–3 runs each, timed without
the SSH login):

| Link | Plain TCP | SSH | Round trip |
|---|---|---|---|
| Wi-Fi | 0.8–2.6 MB/s (erratic) | 0.47–0.59 MB/s | — |
| USB gadget (CDC-ECM) | **14.1–14.4 MB/s**, Zero CPU 100% | 4.5–4.6 MB/s | 0.8 ms |

- Over USB the Zero's CPU is the limit. That makes ~70 ms of CPU per MB sent
  unencrypted, so a 630 KB analysis frame costs ~45 ms to ship, against ~170 ms for
  `find_star` on the Zero. This is an estimate from throughput, not a measurement
  with the camera server.
- The Zero ran from the Mac's port with no undervoltage (`throttled=0x0`).

**Stock `rpi-usb-gadget` (preinstalled, v1.0.6), first try:**
- On the first boot after enabling it (also the first boot powered from the data
  port), the link was one-way. The Zero received 1 packet while the Mac sent 124. The
  Mac never got a DHCP lease and self-assigned 169.254.x.
- Reloading `g_ether` fixed it. Unloading logged `dwc2_hsotg_ep_stop_xfr: timeout
  GINTSTS.GOUTNAKEFF`, i.e. the OUT (host → Zero) endpoint was stuck.
- The next stock boot worked.
- Its "shared" mode turns on IP forwarding and NAT, and it picks random MACs each
  boot. Both were replaced: `provision.sh` turns the stock setup off and installs our
  own (static 10.12.194.1/28 on `usb0`, dnsmasq gives the host exactly 10.12.194.2
  with no router and no DNS, fixed MACs `02:72:62:00:00:01/02`).
- `g_ether` always fails once at ~29 s ("couldn't find an available UDC"), then binds
  when dwc2 appears at ~44–56 s. This is harmless.

**Boot time (single boots, `systemd-analyze`):**

| Change | Boot |
|---|---|
| As provisioned | 3 min 4 s (NetworkManager.service 77 s) |
| Wi-Fi moved from netplan to a NetworkManager keyfile | 2 min 8 s (NetworkManager 22 s) |
| + swap to zram only, cloud-init disabled | **1 min 16 s** |

- **netplan:** NetworkManager rewrote `/etc/netplan/90-NM-*.yaml` on every boot. Each
  write ran `netplan generate` and a systemd daemon-reload of ~13 s on the Zero, 4
  times, while NetworkManager started.
- **Swap:** `rpi-resize-swap-file` re-ran `mkswap` on a 426 MiB `/var/swap` every
  boot (~21 s).
- **cloud-init:** ~45 s per boot across its stages, after the first.
- **apt-daily was not a cause.** It already runs at most once a day (stamp files),
  and on a boot where it didn't run at all the boot still took 3 min 4 s.

**Our gadget config, reboot tests** (reboot over SSH, then poll until both links
answer):
- **First version: 0/5 boots.** `usb0` stayed down because NetworkManager marks every
  gadget interface unmanaged (`/usr/lib/udev/rules.d/85-nm-unmanaged.rules`:
  `ENV{DEVTYPE}=="gadget", ENV{NM_UNMANAGED}="1"`). The stock tool works around this
  at runtime with `nmcli device set usb0 managed yes`.
- **Fix:** `rootfs/etc/udev/rules.d/86-roboscope-usb0-managed.rules` sets
  `NM_UNMANAGED=0` for `usb0` only.
- **With the fix: 21/21 boots** (5 + 15 + 1 with a never-seen host MAC, which makes
  macOS see a new device).
  - Boot took 1 min 15.0–15.9 s.
  - USB SSH worked 87–113 s after the reboot command, and Wi-Fi SSH at 102–113 s.
    USB was usually ~15 s earlier.
  - The host got 10.12.194.2 every time, and `ip_forward=0` every time.
- **Recovery:** after restarting NetworkManager or the DHCP service, the link was
  back in ~3 s. After reloading `g_ether` it was back in ~6 s.

**Cold power-up (2026-11-26, our config):** the Zero was unplugged and replugged into
the Mac's port. That's 1 of 1 boots OK:
- Times from when monitoring started, shortly after the replug:
  - the Mac's interface appeared at ~29 s;
  - USB SSH and Wi-Fi SSH both worked at ~71 s.
- Boot took 1 min 16.3 s.
- The host got 10.12.194.2, and `ip_forward=0`.
- No dwc2 `GOUTNAKEFF` timeout appeared in dmesg.

**Open:**
- The one-way first boot hasn't recurred in 23 boots. Its cause is unknown.
  - The cold power-up (above) didn't reproduce it.
  - So the remaining unrepeated condition is the stock `rpi-usb-gadget` config.
  - One cold boot is a small sample.
- If it recurs, the signature is Zero `usb0` rx_packets stuck while the host's
  packets-out count rises. Reloading `g_ether` cleared it.
- A Pi (the 3B+) as the host: the link works (2026-11-26 entry below).

**3B+ SD card** (32 GB, named "test"; f3 v10 `f3write` + `f3read` on the Mac):
- 29.61 GB written and verified, 0 sectors lost, corrupted, changed or overwritten.
  The capacity is real.
- Reads ran at 44 MB/s, steady.
- Writes averaged 4.6 MB/s, with a minimum of 0.26 MB/s, over 1 h 49 min. The card
  is sound but slow to write.

**History of the "test" card:** it is the card from the original Pi that went
"read-only" (configuration changes and uploaded files didn't survive between
sessions). It passed f3 above, so it accepts and keeps writes in the Mac. That cause was
never found. Candidates: a read-only overlay (the old OS is gone, so this can't be
checked), or low voltage. The 3B+ entry below found low voltage on every charger tried.

## 2026-11-26: host Pi (3B+) bring-up and its power supply

**Second SD card, for comparison** (31 GB, Raspberry Pi OS Buster from 2019 with a
7.7 GB root partition and 23 GB unpartitioned): a 150 MiB file in the boot partition's
free space, written and read with the Mac's cache bypassed (`F_NOCACHE`), then deleted.
- Sequential write 12.6 MB/s, read 30.9 MB/s.
- 4 KiB random: 374 reads per second; 223 writes per second, each flushed.
- A short test can flatter writes (cards have fast buffers), so 12.6 MB/s is a best
  case. Not used: the 3B+ runs from the "test" card.
- Its boot config has no read-only overlay.

**3B+ setup:** Raspberry Pi OS Lite 64-bit, Trixie, kernel 6.18.50+rpt-rpi-v8,
hostname `roboscope` (192.168.0.197). Python 3.13.5. 905 MiB RAM.
- First boot took 4 min 12 s, mostly cloud-init's one-time setup; later boots took
  1 min 5 s.
- The root filesystem grew to 29 GB on first boot. No SD or filesystem errors in the
  kernel log. Changes made on first boot (hostname, user, resize, cloud-init done) have
  survived about 5 unclean power cuts.
- Attached by USB: the Uno (`/dev/ttyACM0`, `max` already in `dialout`) and the camera
  Zero.

**Zero ↔ 3B+ USB link:** it worked without setup on the first boot. The 3B+ got
10.12.194.2 from the Zero's DHCP, with a round trip of 0.42 ms and no loss (5 pings).
On later boots, the 3B+'s `usb0` was left with no address. It boots faster than the
Zero, so NetworkManager likely gave up on DHCP before the Zero's dnsmasq was up (not
confirmed from logs). The host-Pi setup now gives it a static 10.12.194.2
(`hardware/host_pi`).

**The one-way failure recurred** (first seen 2026-11-25 on the Mac):
- **When:** after both Pis were powered up together on the bench supply (~06:40), with
  the Zero powered from the 3B+'s USB port.
- **What happened:**
  - The Zero enumerated normally (no `GOUTNAKEFF` or other dwc2 error in its dmesg).
  - About 3 minutes later the 3B+'s `cdc_ether` logged
    `NETDEV WATCHDOG: transmit queue 0 timed out` (06:43, 06:50, 06:52).
  - Counters at 07:06: the 3B+ had received 30 packets with no errors, and sent 3,
    with 180 transmit errors and 13 dropped. The Zero had received 1 and sent 30.
    So host → Zero traffic was dead, and Zero → host worked.
- **A host-side reset doesn't fix it.** De-authorizing and re-authorizing the device on
  the 3B+ (`/sys/bus/usb/devices/1-1.1.3/authorized`) failed:
  `can't set config #1, error -110`. The gadget didn't answer, so the stuck end is the
  Zero's.
- **A Zero-side reset does.** `modprobe -r g_ether; modprobe g_ether` on the Zero (over
  Wi-Fi) brought it back in ~10 s. Ping 5/5 at 0.48 ms; SSH from the 3B+ works, and
  the static address came back by itself.
- **Pattern so far:** both failures came at a cold power-up with the Zero powered
  through its data port from the host; 21 warm reboots all worked, and so did 1 Mac
  cold power-up. The 3B+ was also short of voltage at the time. Not yet known: whether
  low voltage, the ordering of power-up, or a dwc2 bug causes it.
- **Not a fix, but a mitigation to consider:** a watchdog on the Zero that reloads
  `g_ether` when `usb0`'s receive count stays flat while the link is up.

**roboscope on the 3B+:** `uv sync --dev` installed 46 packages from aarch64 wheels in
55 s (no compiling). `uv run pytest`: 102 of 103 passed in 5 min 10 s, against 26 s on
the Mac.
- The one failure was a timing assumption in `test_idle_mode_switches_and_wakes`,
  fixed in the test.
- During the run, `get_throttled` showed no under-voltage (159 readings, ~2 s apart):
  normal workloads stay above the threshold, unlike 4-core busy loops.

**Power.** `vcgencmd get_throttled` was `0x50005` (under-voltage now, and throttled):
- The firmware sets the under-voltage bit when the supply falls below about 4.63 V
  *(threshold as commonly cited; not verified against Raspberry Pi documentation)*.
  It only says below or above, not by how much.
- While it is set, the CPU is held at 600 MHz instead of 1.4 GHz.
- The kernel logs "Undervoltage detected" / "Voltage normalised".

Measurements:
- **Idle and load:** idle is the Pi doing nothing. Load is 4 shell busy-loops for
  30–120 s; they touch little memory and no radio, so this understates a real workload.
- **"% low":** the share of `get_throttled` readings with the under-voltage bit set,
  sampled every 3 s (rows 1–5) or at 5 Hz.
- **Pin 2:** the multimeter on GPIO pin 2 (5 V) against a port shell, which reads an
  average.

| # | Supply | Attached | Idle % low | Load % low | Pin 2 |
|---|---|---|---|---|---|
| 1 | First supply | Zero, Uno, keyboard receiver | 100 (10/10) | – | – |
| 2 | Second charger + cable | Zero, Uno, receiver | 70 (7/10) | – | – |
| 3 | Second charger | Zero, Uno | 20 (4/20) | – | – |
| 4 | Second charger | Zero | 15 (3/20) | – | – |
| 5 | Second charger | nothing | 5 (1/20) | 100 (14/14) | – |
| 6 | Second charger | Zero, Uno | 22 | 99 | – |
| 7 | Third charger | Zero, Uno | 38 | 96 | – |
| 8 | Bench supply, 5.10 V, 2.5 A limit | Zero, Uno | 30 | 97 | – |
| 9 | Bench supply, 5.25 V | Zero, Uno | 0 | 94; 89 over 2 min | ~5.0 V idle, ~4.9 V load |
| 10 | Original brick | Zero, Uno | – | 96 | ~4.7 V (taken during the run, probably the load phase) |

- In row 5 (the Pi alone, under load), the CPU sat at 600 MHz at 48–53 °C. The
  slowdown came from voltage, not heat.
- Row 10's idle phase got only 2 samples, because the clock stepped mid-run.
- The charger in rows 2–6 was later found to output far too low a voltage (seen on
  the user's meter).
- The Pi rebooted uncleanly around 06:10, between rows 5 and 6. Most likely it browned out
  as the Zero and Uno were plugged back in, but the journal is volatile, so this is
  unconfirmed.
- During provisioning (apt, Wi-Fi downloads, CPU at 1.4 GHz with the bit clear), the
  bench supply showed **over 1 A**, more than during the busy-loop tests. Those had held
  the CPU at 600 MHz, which caps its draw.

Reading the results:
- **The flag overstates the time spent low.** At 5.25 V the meter averaged ~4.9 V
  under load, above 4.63 V, yet the flag was set ~90% of the time. The likely cause:
  short dips while the CPU draws current in bursts, with the bit held between dips.
  The holding is inferred, not documented. Confirming the dips' depth needs a meter's
  MIN/MAX mode or a scope.
- **The flag saturates under load for every supply.** It can't rank supplies; the
  meter can.
- **The Zero and the Uno are minor loads compared with the supply path.** Removing
  them changed idle dips from 4/20 to 1/20, but the Pi alone still failed under load.

Upshots (user's, 2026-11-26):
- There is a meaningful voltage drop from the supply to the GPIO pins: at least
  0.25 V (5.25 V set, ~5.0 V at pin 2 at idle, ~4.9 V under load).
- Wall power bricks are likely too low in voltage for this.
- The wires in micro-USB cables are very thin.
- Look into powering the Uno and the Zero through some kind of powered USB hub.

Decisions for now:
- Run the 3B+ from the bench supply at 5.25 V and accept the residual risk: SD writes
  during dips, and the CPU slowed under load. A better power solution is being worked
  out in parallel.
- The Uno stays on the Pi's USB power for now. Watch `get_throttled` and the kernel's
  under-voltage messages during Uno and mount operations.

**USB link watchdog (camera Pi, `roboscope-usb-watchdog.service`):**
- **How it works:** every 10 s, while a host has the gadget configured, the Zero pings
  10.12.194.2 over `usb0`. After 3 misses it reloads `g_ether`.
- **Backoff:** the wait after a reload is 60 s, doubling up to 30 min while the link
  stays dead, and resetting on any reply.
- **Tests:**
  1. Healthy link for ~4 min: no action.
  2. The 3B+'s `usb0` taken down: detected after 35 s, and the 3B+ could reach the
     Zero again 45 s after the failure began.
  3. The 3B+'s end left unconfigured for 5 min: reloads at 07:30:35, 07:32:13 and
     07:34:50, with waits of 60, 120 and 240 s. So it backs off rather than looping.

**Cold power-ups with the watchdog** (3B+ USB log times; the Zero's own clock is wrong
until NTP):

| Power-up | Link at first | Watchdog | 3B+ → Zero SSH works |
|---|---|---|---|
| Zero replug 1 (enumerated 08:19:23) | one-way | reload 08:20:24 | 08:20:31 |
| Zero replug 2 (08:23:50) | one-way | reload 08:24:51 | 08:25:03 |
| Zero replug 3 (08:26:16) | one-way | reload 08:27:17 | 08:27:27 |
| Zero replug 4 | one-way | reload | 08:30:32 |
| Full power cycle 1, mount off, Uno unplugged | one-way | reload | 09:19:44 |
| Full power cycle 2, same | **worked** | none | 09:24:07 |

- **The signature is identical every time:** the Zero's `usb0` has rx=1 (tx 25–39),
  then nothing more arrives. The reload fixed every case, giving a working link
  ~60–70 s after enumeration.
- **Score so far:** 7 of 9 cold power-ups came up one-way (counting the first Mac
  boot, the first 3B+ power-up, these 6, and 1 clean Mac cold power-up). Warm
  reboots: 0 of 21.
- **Not caused by low voltage:** full power cycle 1 failed with `throttled=0x0` (no
  under-voltage since boot).
- Replugging the Zero does cause a 3B+ under-voltage event within a few seconds,
  likely the Zero's inrush current.
- Hypothesis at this point: the early `modules-load` load of `g_ether` (before the
  controller exists) was the cause. It was tested below and rejected as the sole cause.

**3B+ after full provisioning** (persistent journal, Bluetooth off, netplan and
cloud-init gone):
- Boot takes **18.3 s** (5.6 s kernel + 12.6 s userspace), down from 1 min 5 s.
- The persistence marker written at 06:41:55 survived both full power cuts.
- `get_throttled` read `0x0` after both boots. The mount was off and the Uno unplugged
  for these, so the Pi's load was lower.


## 2026-11-26 late morning: one-way USB link root cause and fix

**Test method:** each cycle is a real cold power-up of the Zero, made without touching
cables:
- `uhubctl -l 1-1 -p 2 -a off`, 8 s, then `on`. On the 3B+ this switches power to all
  its USB ports together; port-level switching on hub 1-1.1 did *not* cut power (the
  Zero kept its boot).
- So the Uno must be unplugged during these tests; the mount was off.
- **Pass:** the 3B+ can ssh to the Zero over USB (10.12.194.1).
- **Fail:** the Zero's watchdog had to reload `g_ether`.
- `uhubctl` is installed on the 3B+ by `hardware/host_pi/provision.sh`.

**Results** ("gap" is from the gadget binding, when the host enumerates it and can
send, to when the Zero opens `usb0`):

| Zero setup | Gap | Cold power-ups failed |
|---|---|---|
| `g_ether` from modules-load.d (binds ~42 s); NetworkManager opens `usb0` | ~23 s | 3 of 5 (10 of 14 with the earlier manual power-ups, 7 of 9) |
| `g_ether` loaded by udev once the controller exists (binds ~50 s); NetworkManager opens `usb0` | ~13 s | 4 of 8 |
| modules-load.d + udev rule that opens `usb0` when it appears | ~12 s (udev busy at boot) | 5 of 10 |
| udev load + the same open-on-appear rule | ~5 s | 0 of 11 |
| **udev rule that loads `g_ether` and opens `usb0` in one command (kept)** | **0.8–1.2 s** | **0 of 12** |

- With the fix, every cold power-up had a working link 91–96 s after power-on, against
  ~120 s when the watchdog had to step in.
- Warm reboots with the fix: 5 of 5 clean (no watchdog action), at 102–104 s after
  the reboot command.
- No 3B+ under-voltage events during any of these runs.

**Conclusion:**
- **What matters:** how soon the Zero opens `usb0` after the host enumerates the gadget.
  With `usb0` open within ~5 s: 0 of 23 failed. Opened 12–23 s later: 19 of 32 failed
  (all configurations, including the manual power-ups; the first Mac boot was on the
  stock `rpi-usb-gadget` setup).
- **Earlier load alone doesn't matter:** loading `g_ether` before the controller exists
  is fine on its own.
- **Why warm reboots never failed:** timing alone may explain it, since boot ordering
  differs on a warm reboot, but this wasn't checked.
- **Likely mechanism (not proven):**
  - Linux's `usbnet` host driver times out its transmit queue after 5 s (seen on the
    3B+ as `NETDEV WATCHDOG: transmit queue 0 timed out`) and cancels its pending sends.
  - Cancelling an OUT transfer that the Zero is still NAKing, because no receive buffer
    is queued while `usb0` is down, can leave dwc2's OUT endpoint stuck. The Zero then
    receives 1 frame and nothing more.
  - The `GOUTNAKEFF` / `EPDisable` timeouts appear only when `g_ether` is unloaded from
    the stuck endpoint.
  - The Mac failure (2026-11-25) presumably had the same cause.

**Kept in `hardware/camera_pi/rootfs`:**
- `etc/udev/rules.d/87-roboscope-gadget-load.rules`: when UDC `20980000.usb` appears,
  `modprobe g_ether && ip link set usb0 up`, logged as `roboscope-gadget`.
- `88-roboscope-usb0-up-early.rules`: opens `usb0` whenever it appears, for other load
  paths such as the watchdog's reload.
- The modules-load.d file is removed. The watchdog stays as a safety net.

**Not yet tested:** the fix with the Mac as host (cold plug), and with the Uno attached
to the 3B+.

## 2026-11-26 afternoon: camera over the USB link

**Approach:** keep the camera server on the Zero's loopback and reach it through an SSH
tunnel over the USB link (`connect(host="10.12.194.1")`). This needed no server change
and exposes nothing new on either network.

**Measured from the 3B+** (`CameraClient`, binned frames, no optics so `found=False`):

| | USB (SSH tunnel) | Wi-Fi (SSH tunnel) |
|---|---|---|
| Tunnel setup | 0.6–1.0 s | 1.8 s |
| `status` | 53–163 ms | 100–218 ms |
| `locate` | 0.28–0.35 s (median 0.30 s) | 0.48–0.65 s |
| Raw frame (0.63 MB) | 0.31–0.41 s (median 0.40 s, ~1.6 MB/s) | 4.1–22 s (0.2 MB/s at best) |

- Server at 10 fps throughout. No 3B+ under-voltage (`0x0`).
- SSH over USB is limited by the Zero's CPU, which is also running capture; plain TCP
  reached 14 MB/s on 2026-11-25.
- **Route choice:** `client.pick_host()` tries a 0.5 s TCP connect to 10.12.194.1:22
  and falls back to `roboscopeCam.local`. `connect()` and `camera_view.py` use it when
  no host is given.
  - The 3B+ picked USB.
  - The Mac, with the Zero not plugged in, picked Wi-Fi after the 0.5 s probe.
- **Waking from idle:** frames during the first few seconds after the server leaves
  idle mode take 0.7–1.0 s, while capture speeds back up from 1 fps.

**First request after a gap took ~7 s; fixed with linger:**
- **Symptom:** the first `status` through a new tunnel took 6.8 s when no SSH session
  had been open for a while. A second tunnel straight after took 0.44 s.
- **Not the server:** on the Zero itself, `status` after idle took 0.1–0.6 s.
- **Cause:** with systemd linger off, the Zero stops `max`'s user manager
  (`user@1000.service`) after the last session closes and starts it again at the next
  login: 3.1 s and >4 s of CPU. An SSH login after a 60 s gap took 5.2 s; the next one
  took 1.3 s.
- **Fix:** `loginctl enable-linger max` (camera Pi `provision.sh`). After a 60 s gap,
  logins take 1.05 s both times, and the tunnel's first `status` 0.38 s.

**Preview rate check (Safari reported "much slower than 2 fps"):**
- **The stream delivers 2 fps.** 20 frames in 10 s, counted both on the Zero's
  loopback and on the Mac through the 3B+ jump tunnel, ~8.6 KB per frame. The server
  was capturing at 9.3 fps.
- **Likely reason it looked slow:** with no optics, consecutive frames look identical.
  Safari's handling of MJPEG in an `<img>` wasn't measured.
- **Frame stamp added** to each preview frame (`#seq HH:MM:SS.d`, bottom-left, tiny
  built-in font), so updates and dropped frames are visible on screen. It cost
  41.5 ms per frame on the Zero when glyphs were enlarged with `np.kron` on every
  frame, and 3.35 ms with the enlarged glyphs cached.

**"Super laggy" from another computer: the Zero's Wi-Fi power save.**
- **Report:** the live view in Safari on a second MacBook on the LAN was unusable.
  From this Mac, through the 3B+ and the USB link, it had looked fine.
- **Pings from this Mac (20 each):**

  | Target | Average | Worst | Minimum |
  |---|---|---|---|
  | 3B+ over Wi-Fi | 14 ms | 94 ms | |
  | Zero over Wi-Fi | **1,591 ms** | 3,332 ms | 258 ms |

  - The Zero's signal was good: −47 dBm on 2.4 GHz, against the 3B+'s −51 dBm on
    5 GHz.
  - Its boot log showed `brcmf_cfg80211_set_power_mgmt: power save enabled`, and
    NetworkManager's profile setting was "default".
- **Test:** power save off, temporarily (`nmcli connection modify --temporary …
  802-11-wireless.powersave 2`, run over the USB link through the 3B+ so the Wi-Fi
  reconnect couldn't cut the session).
  - Average 116 ms, then 39 ms over 60 pings (minimum 5 ms, worst 292 ms, 2 of 60 lost).
- **Kept:** `NetworkManager/conf.d/90-roboscope-wifi-powersave.conf`
  (`wifi.powersave=2`) on the Zero only; the 3B+ keeps the default (user's choice).
  - After a reboot the log shows it disabled at 71 s.
  - 60 pings: average 78 ms, worst 711 ms, none lost (just after boot).
- **Likely the other machine's route:** it isn't plugged into the Zero, so
  `camera_view.py` would have tunnelled over the Zero's Wi-Fi. Its exact route wasn't
  checked.
- **Decision (user, 2026-11-26):** viewers shouldn't depend on the Zero's Wi-Fi. Move
  rendering and serving to the 3B+, with the Zero sending frames over USB.

## 2026-11-26 afternoon: camera hub on the 3B+

**Setup:**
- **Zero:** its camera server now also listens on the USB link. A new `/api/raw`
  endpoint gives the next frame after a sequence number, as raw uint16 with metadata
  headers.
  - systemd's per-service IP filter (`IPAddressAllow=localhost 10.12.194.2`,
    `IPAddressDeny=any`; the kernel has `CONFIG_CGROUP_BPF=y`) admits only the Zero
    itself and the 3B+ over USB.
- **3B+:** runs the same server with `--source remote`
  (`RemoteSource`, a `systemctl --user` service with linger). It fetches 4 frames/s
  while active and 1/s "passively" while idle, and renders, locates and serves.
- **Clients:** `connect()` goes to the hub, directly on the 3B+ and through an SSH
  tunnel to `roboscope.local` elsewhere.

**Access filter, tested:**

| Request to the Zero's server (port 47623) | Result |
|---|---|
| From the Zero itself (loopback) | 200 |
| From the 3B+ to 10.12.194.1 | 200 |
| From the 3B+ to the Zero's Wi-Fi address | blocked (timeout) |
| From the Mac over Wi-Fi | blocked (timeout) |

**Cost per frame on the Zero** (measured in isolation): binning (`bin_bayer`, binned
mode) 30.6 ms, serializing 5.6 ms for 629,856 bytes.

**Measured with one viewer on the hub, the Mac tunnelling to the 3B+:**

| | Before (preview rendered on the Zero) | Hub on the 3B+ |
|---|---|---|
| Zero's server process CPU | 51% (2 fps preview) | 65% (4 frames/s to the hub; 24% idle) |
| 3B+ hub CPU | – | ~10% |
| Preview at the Mac | 2.0 fps | 2.1 fps (32 frames in ~15 s) |
| Round trip from the Mac | ~150 ms (two hops) | 30 ms |
| Newest frame's age at the server | 0.06–0.17 s | 0.20–0.44 s |
| `locate` | ~0.3 s (from the 3B+) | 0.48–0.53 s (from the Mac) |
| Raw frame | ~0.4 s (from the 3B+) | 0.42–0.61 s (from the Mac) |

- **The Zero isn't lighter, per frame:** shipping a frame cost about what rendering a
  preview frame did. Kernel time was high (35% "sy"), so the network send is likely the
  expensive part.
- **My estimate was wrong:** I had expected ~80 ms per shipped frame against ~200 ms to
  render one. In practice they're about equal.
- **What the hub does buy:**
  - viewers no longer touch the Zero's Wi-Fi or its CPU;
  - the preview rate no longer costs the Zero anything;
  - locate runs on the 3B+.
- **What it costs:**
  - frames are 0.25 s apart at the hub, so locate is ~0.2 s slower;
  - `--pull-fps` trades Zero CPU against that delay.
- **Idle chain:** with no requests, the hub went idle at 13:53:13 and the Zero 30 s
  later (passive fetches don't count as activity). The Zero's server then used ~12% CPU.
- **Client paths checked:**
  - `connect()` on the 3B+ goes direct (no tunnel; first locate after idle 0.63 s);
  - the Mac reaches the hub through a tunnel;
  - the Zero is still reachable directly for debugging;
  - `camera_view_via_host.sh` loads the page and closes cleanly on Ctrl-C.

**Bug found and fixed: the hub stalled after the Zero's server restarted.**
- **Symptom:** after a Zero redeploy restarted its camera service, every hub fetch
  returned `504 Gateway Timeout`.
- **Cause:** the restarted server numbers frames from 1 again, but the hub kept asking
  for frames after its last number (several hundred). The hub's own frames also carried
  the Zero's numbers, so its MJPEG viewers would have stalled too.
- **Fix in `RemoteSource`:**
  - it numbers frames itself;
  - after any failed fetch it asks for the upstream's latest frame;
  - it sends its sensor settings again, because a restarted Zero comes back with
    defaults.
- **Test:** `tests/test_camera_remote.py::test_hub_recovers_from_upstream_restart`.
  Checked to fail without the fix: it presets a high upstream number, since the
  synthetic source's numbering would otherwise overtake the old one within a second.
- **On hardware:** with the hub set to a 20 ms exposure, `systemctl restart
  roboscope-camera` on the Zero (14:03:10).
  - `locate` through the hub worked about 3 s later, with a 20 ms frame, and the
    Zero's settings read 20 ms again.
  - The hub's frame numbers continued from 37 to 52.
  - The 22 "capture failed" log lines are the fetches made while the Zero's server
    was down.

## 2026-11-26 afternoon: Zero feed stress test, preview size and fps limits

**Method:**
- The hub was stopped. A load script on the 3B+ fetched `/api/raw` from the Zero over
  USB at fixed target rates.
- **Recorded per step:** delivered rate, fetch time, frame age on arrival (Zero's
  `X-Now-Ns − X-Start-Ns` plus the transfer time), frame-number gaps, and errors.
- **Capture rate:** worked out as delivered × mean frame-number gap.
- **Zero CPU:** sampled from `/proc/stat` every 2–3 s by one shell loop.
  - A first monitor that started `top`, `curl` and Python every 3 s on the Zero cost
    so much CPU that it roughly halved the rates measured.
  - Its numbers are discarded.

**Full-size frames, rising rate** (first run, heavier monitor; ceiling only):
- Delivery topped out at about 4.3 fps, whatever the target. The Zero's CPU was
  saturated, and its own capture rate fell from ~9 to ~6.5 fps.
- No errors at any rate.
- Frame age at arrival was 0.45–0.6 s median at every rate, even at 2/s, with spikes
  to 1.5 s. So most of the delay is built in (camera buffering, binning, the copy)
  rather than queueing.

**Smaller frames:** `/api/raw?reduce=k` max-pools k×k (stars survive).
- numpy reshape-and-max took 72 ms on the Zero for k=2.
- Repeated halving with `np.maximum` on strided rows and columns gives identical
  output (checked against the reference for k = 2, 3, 4) in 12.5 ms.
- **Frame sizes:** full 648×486 = 630 KB, half 324×243 = 157 KB, quarter 162×121 =
  39 KB.

**Overload leaves the Zero slow afterwards:** steps run straight after a saturating step
(or right after the Zero woke from its 1 fps idle mode) delivered far less. For example,
half size at 10/s got 5.5 fps in one sequence and 8.4–9.2 in others. So each rate was
measured **in isolation**: 12 s of load, 20 s of rest, twice, in a shuffled order. The
Zero was 54% idle at rest.

| Size | Target | Delivered (repeat 1 / 2) | Zero CPU idle | Capture | Fetch p50/p95 | Frame age p50 |
|---|---|---|---|---|---|---|
| full | 3 | 3.05 / 3.04 | 31% / 28% | ~9.7 fps | 126–133 / 184–209 ms | 324–343 ms |
| full | 4 | 4.04 / 4.04 | 23% / 28% | ~9.7 | 122–126 / 165–193 | 330–334 |
| full | 5 | **4.32** / 5.01 | 18% / 17% | 5.5 (first step after idle) / 9.6 | 127–152 / 203–982 | 348–366 |
| full | 6 | 5.99 / 6.00 | 9% / 6% | ~9.5 | 125–138 / 174–195 | 335–359 |
| half | 6 | 6.03 / 6.01 | 19% / 18% | ~9.6 | 98–99 / 145–158 | 317–321 |
| half | 7 | 7.02 / 6.99 | 12% / 16% | ~9.5 | 96–100 / 131–142 | 303–321 |
| half | 8 | 7.99 / 8.04 | 7% / 10% | ~9.5 | 99–103 / 150–152 | 312–319 |
| half | 10 | 8.69 / 8.79 | 4% / 1% | ~9.5 | 106–108 / 162–167 | 315–319 |
| quarter | 8 | 8.04 / 8.04 | 11% / 12% | ~9.5 | 88–91 / 149 | 300–307 |
| quarter | 10 | 9.70 / 8.98 | 1% / 4% | ~9.7 | 96–101 / 140–173 | 284–312 |

**Limits chosen** (`RemoteSource.MAX_PREVIEW_FPS`): the highest rate delivered at 97%
or better of target with at least 10% of the Zero idle, in both repeats.
- **full 4, half 7, quarter 8 fps.**
- The hub caps `preview_fps` to these for the chosen `preview_size`. Locate and `.npy`
  downloads always fetch full-size frames, unpaced.
- No errors in any step. Frame age at arrival was ~0.3 s median and ≤0.6 s worst in
  the isolated runs, at every size.

**Verified through the hub** (each size set to `preview_fps` 30; 12 s of MJPEG counted on
the Mac through a tunnel; Zero CPU from `/proc/stat`):

| Size | Clamped to | Streamed | Zero idle |
|---|---|---|---|
| full | 4 | 4.00 fps | 23% |
| half | 7 | 6.92 fps | 16% |
| quarter | 8 | 7.75 fps | 10% |

- With a quarter-size preview, `locate` took 0.42–0.46 s on full-size frames
  (`frame.scale` 4 = the full binned grid).
- Settings were restored to full size at 2 fps.

## 2026-11-26 afternoon: demand-matched capture

**Why:** the per-frame cost model (from the isolated runs: CPU per frame shipped = drop
in Zero idle ÷ rate) gave full ~75 ms, half ~58 ms, quarter ~54 ms. That's about 50 ms
fixed (binning 31 ms, pooling 12.5 ms for reduced sizes, per-request overhead) plus
~0.04 ms/KB. Meanwhile, capturing 10 fps that nobody used cost ~46% of the Zero's CPU
(54% idle at rest). That's why frame rate didn't scale inversely with frame size.

**Change:**
- The hub sends `fps=<preview_fps>` with each fetch.
- While that's recent (5 s) and nobody streams from the Zero directly, the Zero caps its
  capture at 1.1 × that rate (`PicameraSource.set_max_fps` → `FrameDurationLimits`).
- Unit test: `test_upstream_capture_matches_hub_demand`.

**Re-measured** (same isolated method; the load script sends `fps=` like the hub):

| Size | Target | Delivered | Zero idle | Capture | Before the change |
|---|---|---|---|---|---|
| full | 4 | 4.04 / 4.06 | 46% / 44% | 4.6–4.8 fps | 23–28% idle |
| full | 5 | 5.04 / 5.05 | 32% / 35% | 5.7 | one repeat delivered 4.3 |
| full | 6 | 6.02 / 6.02 | 18% / 25% | 6.7 | 6–9% idle |
| full | 7 | 7.01 / 7.02 | 6% / 8% | 7.8–7.9 | – |
| half | 7 | 4.72 (waking from idle mode, 27% idle) / 7.03 | 27% / 24% | 4.7 / 7.8 | 12–16% |
| half | 8 | 8.02 / 8.01 | 9% / 17% | 8.7 | 7–10% |
| half | 9 | 5.82 / 8.86 | 1% / 4% | 6.2 / 9.3 | – |
| quarter | 8 | 7.99 / 8.03 | 12% / 15% | 8.7–8.8 | 11–12% |
| quarter | 9 | 9.02 / 9.02 | 8% / 8% | 9.2–9.6 | – |

- **New limits: full 6 (was 4), half 7, quarter 8.**
- The gain is large at low rates and small near 10 fps, where 1.1 × the rate is
  already close to the old 10 fps capture.
- **Delays after idle mode, explained:** steps run right after the Zero sat in its
  1 fps idle mode delivered less for a few seconds, with CPU to spare. New frame-rate
  controls take effect ~3 frames later, which at 1 fps is 3 s or more. This likely
  explains the "slow after overload" runs earlier too.
- **At the default** (full, 2 fps, one viewer through the hub):
  - the Zero captured at 2.2 fps ("capture rate cap 2.2 fps" in its log) and was
    **62% idle** (24% before);
  - 46 MJPEG frames in 25 s;
  - **locate took 0.40–0.71 s**, against 0.42–0.53 s before, since fresh frames are
    ~0.45 s apart.

## 2026-11-26 evening: page errors, settings sweep, latency

**Page errors.** After the user saw error messages while changing settings, both
services' logs were checked. There were no capture or request errors during their
session. Only "capture rate cap" changes were logged. Two page bugs explained the
messages:
- **A stale error.** The hub kept `last_error` forever. A "Connection refused" from a
  few seconds of Zero restart at 16:40 (a deploy) was shown on the page for hours,
  although frames were flowing. Fixed: a successful capture clears it.
- **A hidden error.** A rejected setting (e.g. an emptied box, sent as 0) shared one
  error line with the status poll, which overwrote it within 2 s. Fixed: rejections get
  their own line. Some rejection messages are confusing: gain 0 is reported as
  "exposure_ms and gain must be > 0".

**Settings sweep** (scratchpad script, on the 3B+ against the hub, a stream open):
- 27 changes covering every page control, 6 s each, then a locate.
- Every change was accepted in 5–10 ms (except the three deliberate invalid values,
  rejected with 400).
- No capture error, no stream stall over 1.05 s, every locate answered (0.23–1.45 s;
  no star in view).
- **Full sensor mode runs at ~2 fps whatever preview_fps says** (12 frames in 6 s at
  preview_fps 6). The fps limits table was measured in binned mode, so the page's
  "max 6" hint is wrong in full mode.

**Latency** (2026-11-26, exposure 10 ms, binned unless noted):
- Method:
  - each stream part now carries `X-Wall-Time`, the time the Zero's Python got the
    frame (Zero clock);
  - a viewer on the Mac, through the same SSH tunnel as the view script, recorded each
    part's arrival;
  - clock offsets were measured over SSH (Zero +45 ms, 3B+ −34 ms against the Mac,
    ±2 ms; both Pis NTP-synced) and corrected for;
  - on the Zero, its sensor timestamps showed **80–130 ms from exposure start to the
    frame reaching Python** (exposure, readout, driver queue);
  - setting latency = from POST to the first hub frame with the new exposure.

| Preview | Frame age at viewer, median (min–max) | + Zero part | ≈ light to screen | Setting change to new frame |
|---|---|---|---|---|
| full, 2 fps | 695 ms (451–1319) | ~0.1 s | **~0.8 s** | 3.2–4.0 s |
| full, 6 fps | 293 ms (230–589) | ~0.1 s | **~0.4 s** | 1.0–1.5 s |
| half, 7 fps | 231 ms (98–336) | ~0.1 s | **~0.35 s** | 1.0–1.2 s |
| quarter, 8 fps | 177 ms (100–251) | ~0.1 s | **~0.3 s** | 0.9–1.1 s |
| full sensor mode, full, 2 fps | 650 ms (518–871) | ~0.1 s | ~0.75 s | 3.9–4.1 s |

- At low rates, most of the delay is the frame interval: the Zero captures and the hub
  fetches on independent schedules, so a frame waits on average about half a frame
  interval (~0.23 s at 2 fps) before the hub takes it, then the hub waits up to one
  interval to stream it. The fixed path (fetch, bin, render, JPEG, SSH) is ≈ 0.1–0.2 s.
- A setting change takes about 7 frame intervals to show: the request queue on the
  Zero already holds frames exposed with the old settings. At 2 fps that is 3–4 s.
- For steering by eye, use 6–8 fps: what you see is ~0.3–0.4 s old.

**For comparison, the 2019 setup on this Zero** (`hardware/camera_pi/legacy_2019`,
`documentation/camera_pi_state.md`):
- UV4L streamed MJPEG at 640×480, 5 fps, quality 10 (its config). `resetGarageCam.sh`
  restarted it by hand at 20 fps.
- UV4L's raspicam driver had the camera firmware scale the frames and JPEG-encode them
  in hardware, so little of the work fell on the CPU (its load wasn't recorded in 2019). Our path ships raw 10-bit frames, so locate gets unprocessed pixels, and the
  Zero's CPU does the binning.

## 2026-11-26 evening: speed cap raised for manual steering
- The user wanted to steer at 1°/s from the camera page. The firmware cap
  (`MAX_CPS` 1300 counts/s = Az 0.42, Alt 0.31 °/s) blocked it.
- Baseline, the AudioStar handbox's speeds from the NG manual (local copy
  `../StarNavigator-NG_InstructionManualV001a.pdf`, "Slew Speeds"): 1 = 1× sidereal
  (0.004°/s), 2 = 2×, 3 = 8×, 4 = 16×, 5 = 64× (0.27°/s), 6 = 0.5°/s, 7 = 1°/s,
  8 = 1.5°/s, 9 = "Max" (depends on battery). The handbox speeds measured on 2026-11-24
  (`:RC` ≈ 0.37, `:RM` ≈ 0.71 °/s in azimuth) fall inside this range.
- **`MAX_CPS` raised to 6500 counts/s** (Az 2.11, Alt 1.54 °/s), enough for speed 8 on
  both axes. Firmware uploaded from the 3B+ with `scripts/upload_firmware_host_pi.sh`
  (avrdude, flash verified). The page's speed presets are the handbox ladder.
- **Regulated speeds hold up to the new cap.** The user steered from the page
  (the "max" preset is 1.537°/s, the lower of the two axis caps) while a read-only
  script sampled `/api/mount` at 10 Hz on the 3B+. Encoder rate over each steady hold
  (≥ 3 s, first 0.5 s skipped):

  | Axis | Commanded °/s | Encoder °/s | Ratio |
  |---|---|---|---|
  | Az | 1.537 (4,742 counts/s) | 1.513 | 98% |
  | Az | 1.000 | 1.003 | 100% |
  | Az | 0.270 | 0.272 | 101% |
  | Alt | 1.537 (6,500 counts/s) | 1.542 | 100% |
  | Alt | 1.000 | 1.011 | 101% |
  | Alt | 0.270 | 0.281 | 104% |

  No new under-voltage on the 3B+ (`throttled=0x50000`, both bits from earlier). The
  ratios include the counts-per-degree uncertainty (±2–3%), since both sides use it.
- **Calibration (CAL) looks faster than "max"** to the user: the boards' LED
  calibration drives the motors open-loop at full power, like the handbox's speed 9.
  Where regulation stops keeping up above 6,500 counts/s is not yet known. Coast after
  a stop was measured the next day (2026-11-27, "speed and coast test").
- **Altitude soft limit lifted too.** A downward steer stopped with `EVT limit alt
  pos=-188428` (−44.5°): the firmware default of ±190000 counts, counted from wherever
  the mount was at the Uno's last reset. That zero moves with every hub restart, so the
  limit matched nothing physical. `MountJog` now opens both axes' limits on connect
  (user's choice for this supervised tool); the firmware accepted both LIMIT commands.

## 2026-11-27: hub crash-loop reset the Uno during boot
- At power-up the hub started before the camera Zero was reachable. `main()` opened the
  mount (resetting the Uno), then exited on the Zero's "No route to host", and systemd
  restarted it every ~5 s: about 8 Uno resets in the first ~90 s, while the motor
  boards were also booting.
- During that window the firmware reported garbage deltas on both axes (up to 30720),
  the alt link dropping, `EVT uncommanded alt delta=431 pwm=240 stop sent` (possibly
  ~0.1° of real motion), and once `EVT uncommanded az delta=0 pwm=63 STOP NOT
  ACKNOWLEDGED - CUT POWER`. The next reset cleared it. After the Zero came up (~45 s)
  the hub held the port, and the mount has been healthy since (links up, no events).
- Two host-side bugs surfaced: the controller took line fragments as replies
  (`"T uncommanded az ..."` as the boot line, `"nt"` as LIMIT's reply, which failed
  the connect).
- Fixes: the hub now waits for the Zero (`wait_for_upstream`) before opening the mount,
  and the controller's reader drops any line that isn't OK/ERR/EVT. Deployed; a hub
  restart afterwards was clean. Not yet tested through a cold power-up.
- `throttled=0x50000` within the first minute of uptime: under-voltage again at boot.

## 2026-11-27: speed and coast test up to the 6,500 cap
- Supervised (user's go-ahead), hub stopped, CAL run first, both soft limits set to
  ±9.5° from the start (the user's new 10° rule for test motions, tube and camera now
  mounted). Scratchpad script on the 3B+: each axis, each speed, both directions, 2.2 s
  hold sampling POS at ~10 Hz, then STOP and sample until the position is still for
  0.5 s. Ended Az −0.00°, Alt +0.03° from the start; no events, no new under-voltage.
- **Regulation holds within 1% at every speed up to the cap** (rate over the hold after
  the first 0.6 s), the worst case 99.3% (Alt +1300):

  | counts/s | Az % (+ / −) | Alt % (+ / −) | Az coast, counts (+ / −) | Alt coast, counts (+ / −) |
  |---|---|---|---|---|
  | 1300 | 100.1 / 100.6 | 99.3 / 100.3 | 100 / 47 | 60 / 89 |
  | 3085 | 100.0 / 99.6 | 100.1 / 100.0 | 148 / 283 | 156 / 147 |
  | 4742 | 100.0 / 100.1 | 99.9 / 100.0 | 493 / 459 | 346 / 610 |
  | 6500 | 99.9 / 100.0 | 100.1 / 100.1 | 719 / 792 | 865 / 564 |

- **Coast after STOP** is up to ~0.26° (Az) and ~0.20° (Alt) at the cap, ~0.05–0.09° at
  1°/s. (The "still within 0.6–0.8 s" first written here was wrong: that script
  counted until the position had been steady for a further 0.5 s. Corrected by
  `scripts/mc_speed_test.py` the same day: motion ends 0.05–0.25 s after STOP.) It is
  measured from the last POS
  before STOP, so it includes up to one POS round trip of travel before the STOP
  arrives. Recorded in `config/hardware_calibration.json` (`stop_coast_counts`). Alt is
  asymmetric at speed (865 up vs 564 down at the cap), probably tube balance.
- **The PWM field is not a drive-headroom measure:** its median over every steady hold
  was 0, with an occasional 255. So the plan to read the remaining headroom at the cap
  from PWM failed. Where regulation stops keeping up above 6,500 counts/s still needs
  a test firmware with a higher cap (`MAX_DELTA` 1500 per 100 ms allows up to
  15,000 counts/s).
- One `err` poll on Az at the first move (1300 counts/s), none afterwards.

## 2026-11-27: step-up test to 12,000 counts/s
- Why: find where regulation stops keeping up above the 6,500 cap (research notes:
  [mount_speed_limits.md](mount_speed_limits.md)). Supervised, with the user's go-ahead.
- How: a temporary firmware build (`MAX_CPS` 12,000, otherwise unchanged) flashed from
  the 3B+, hub stopped. A scratchpad script set both soft limits to ±9.5° and ran each
  axis at 6,500, 8,000, 10,000 and 12,000 counts/s, out and back, each leg at most 5°
  (hold ≤ 2.2 s; rate measured after the first 0.5 s). The normal firmware (6,500) was
  reflashed afterwards and the hub restarted. Ended Az +0.06°, Alt −0.08° from start.

  | counts/s | Az °/s | Az % (+ / −) | Az coast, counts (+ / −) | Alt °/s | Alt % (+ / −) | Alt coast, counts (+ / −) |
  |---|---|---|---|---|---|---|
  | 6,500 | 2.11 | 100.1 / 100.0 | 758 / 702 | 1.54 | 100.3 / 100.1 | 544 / 880 |
  | 8,000 | 2.59 | 99.9 / 100.4 | 971 / 991 | 1.89 | 100.2 / 100.3 | 1,193 / 1,224 |
  | 10,000 | 3.24 | 100.4 / 100.0 | 819 / 1,325 | 2.36 | 100.1 / 100.0 | 1,555 / 1,150 |
  | 12,000 | 3.89 | 99.9 / 100.3 | 1,797 / 1,772 | 2.84 | 100.0 / 100.0 | 1,503 / 1,596 |

- **Regulation holds to 12,000 counts/s on both axes** (Az 3.9, Alt 2.8 °/s). No
  controller events during the runs; `throttled` unchanged (0x50000, old bits).
- **Coast** grows to ~0.58° (Az) and ~0.37° (Alt) at 12,000. (Settle times of
  0.7–0.9 s first written here included a 0.5 s stillness check; motion actually ends
  ≤ 0.25 s after STOP, see the `mc_speed_test.py` entry below.) The scatter (e.g. Az 819 vs 1,325 at 10,000) is mostly the measurement:
  coast is counted from the last POS before STOP, and one POS round trip (~50 ms) is
  ~500 counts at 10,000 counts/s.
- **Both uploads wedged the boards briefly**, as documented. After the test build's
  upload: a resync, then links up. After the restore: `EVT garbage az delta=-1949` ×3,
  then a resync and links up after ~3 s. The stuck-board value 1,949 per poll is just
  above `MAX_DELTA` (1,500), so `MAX_DELTA` must not be raised to allow more speed.
  12,000 counts/s (1,200 per 100 ms poll) leaves 25% margin to it.
- The script logged one boot-line fragment as `ignored fragment` (the new reader
  filter working).
- **Cap set to 12,000 counts/s** (user's choice, 2026-11-27): firmware `MAX_CPS`,
  `roboscope.mount.jog.MAX_CPS`, the simulator and `config/hardware_calibration.json`.
  The user asked to watch for issues at these speeds; the watch list is in
  [mount_speed_limits.md](mount_speed_limits.md).

## 2026-11-27: `scripts/mc_speed_test.py` (repeatable speed test) on hardware
- The new script replaces the two scratchpad scripts of the morning. It is run on the
  3B+ with the hub stopped; it refused to start while the hub held the port, as designed.
- Full default ladder (then with 2.2 s holds): 23/24 legs within ±3%, no events,
  `throttled` unchanged, ended Az −0.16°, Alt −0.11° from start. Logs on the 3B+:
  `~/roboscope/data/mc_speed_20261127_*.log`.

  | counts/s | Az % (+ / −) | Az run-on °  (+ / −) | Alt % (+ / −) | Alt run-on ° (+ / −) |
  |---|---|---|---|---|
  | 200 | 96.5 / 98.6 | 0.003 / 0.005 | 99.3 / 100.2 | 0.001 / 0.002 |
  | 1,300 | 99.6 / 100.0 | 0.029 / 0.008 | 99.2 / 100.7 | 0.009 / 0.034 |
  | 3,000 | 99.9 / 100.0 | 0.091 / 0.043 | 100.0 / 99.9 | 0.030 / 0.042 |
  | 6,500 | 100.1 / 100.1 | 0.246 / 0.118 | 100.1 / 100.1 | 0.135 / 0.209 |
  | 9,000 | 100.1 / 99.9 | 0.379 / 0.223 | 100.2 / 100.3 | 0.323 / 0.341 |
  | 12,000 | 99.9 / 100.2 | 0.596 / 0.584 | 99.9 / 100.2 | 0.495 / 0.517 |

- **Low speeds need longer holds.** The one failure was Az +200 at 96.5%, the first leg
  after the port opened. A rerun (200 counts/s ×3) gave exactly the same +193 on its
  first leg and 97.6–100.5% on the rest. With 4 s holds (200 and 1,300 counts/s ×2,
  both axes) all 16 legs were within 1.3%, including the first. 4 s is now the
  default hold. Fast legs are bounded by the 5° leg limit and are unaffected.
- **Settle time corrected.** Motion ends 0.05–0.25 s after STOP. The 0.6–0.9 s reported
  in the two earlier 2026-11-27 entries came from scripts that also counted their
  0.5 s stillness check; those entries now say so.
- Run-on matches the step-up test (Alt at 12,000 here ~0.5° vs ~0.37° there; scatter
  of one POS round trip, ~600 counts at that speed).

## 2026-11-27 06:28 PST: 3B+ supply raised from 5.25 V to 5.5 V
- The user raised the bench supply feeding the 3B+ to 5.5 V to see whether it stops
  the under-voltage events. Baseline before the change (this boot, up 1 h 22 min):
  - 10 kernel `Undervoltage detected!` events. Apart from the boot, they came in two
    clusters: 06:05–06:07 (around a code deploy and `uv sync`) and 06:21–06:26, while
    the camera Zero, which is powered from the 3B+'s USB port, ran the MJPEG probe at
    100% CPU. The last one ended 06:25:56.
  - `throttled=0xd0008` at 06:28:01: the soft temperature limit was active then (bit 3)
    and had occurred (bit 19), besides the under-voltage bits. 57.5 °C at 06:28:06,
    load average ~2.7.
- `get_throttled`'s "has occurred" bits stay set until a reboot, so the test is the
  kernel log: `journalctl -k | grep -i undervoltage` after 06:28 PST.

## 2026-11-27: hardware MJPEG preview on the camera Zero (feasibility probe)
- Why: the user wants a faster live view for debugging, like the 2019 UV4L stream
  (hardware MJPEG, 640×480). Today the Zero ships raw 16-bit frames (~630 KB at "full")
  and bins them on its CPU, which caps the preview at 6–8 fps.
- Present on the Zero: the `bcm2835-codec` hardware codec, the `bcm2835-isp`, and
  picamera2 0.3.39 with `MJPEGEncoder`. ~290 MB RAM available.
- Probe (scratchpad script, camera service stopped for each run): video configuration
  with a 640×480 YUV420 ISP stream, AWB on, manual 10 ms exposure, hardware MJPEG at
  `Quality.MEDIUM`, ~17–20 KB per frame. CPU from /proc/stat over 8 s per phase.

  | Configuration | Target fps | Encoded fps | Zero CPU |
  |---|---|---|---|
  | + unpacked raw stream (1296×972), as today | 30 | 20.2 (17.4 with raw reads at ~2 Hz) | 100% |
  | same | 15 | 14.9 (14.9) | 100% |
  | same | 10 | 10.0 (9.9) | 100% |
  | same | 5 | 5.0 (5.0) | 30–50% |
  | no raw stream, sensor mode auto (640×480) | 30 / 20 / 15 / 10 | 30.0 / 20.0 / 15.0 / 10.0 | 68 / 43 / 38 / 32% |
  | no raw stream, sensor mode forced to 1296×972 | 30 / 15 | 30.1 / 15.0 | 70 / 43% |

- **Delivering the unpacked raw stream to Python on every frame is what costs CPU**,
  not the encoding. Without it, 30 fps fits in ~70% of the Zero's CPU.
- **Field of view:** the 1296×972 mode covers the full sensor (crop 2592×1944); the
  640×480 mode crops to 2560×1920 (1.2% narrower). Forcing 1296×972 keeps the fast
  view's field identical to star finding's at no extra CPU.
- The sample frame was valid but near-black: 10 ms at gain 1 on a dim scene.
- No 3B+ under-voltage events during the two runs after the 06:28 supply change (the
  earlier runs at 100% Zero CPU coincided with the 06:21–06:26 events).

## 2026-11-27: fast view (hardware MJPEG) in service
- Built from the probe above. The Zero's default "fast" view: the 1296×972 sensor mode
  (full field), a 640×480 ISP stream with AWB on, hardware MJPEG, no raw stream. The
  hub reads the Zero's `/stream` and passes the JPEGs through; the page draws them in a
  canvas with its own overlays.
- Measured on the 3B+ reading the hub's `/stream` for 5 s: **29.6 fps, 19.2 KB per
  frame, frame age median 16 ms** (7–43 ms; the Zero's capture time vs the 3B+'s
  clock). Before: 2–8 fps and ~0.3–0.8 s from light to screen. The Zero's CPU was ~87%
  busy (13% idle) while streaming, more than the probe's 70% because it also serves
  the stream over HTTP.
- In the fast view, locate takes 0.8–1.0 s through the hub (10 ms exposures) and a raw
  `.npy` download 0.94 s: the Zero switches to its raw setup on demand. The stream
  resumes ~2.6 s after the last raw request (RAW_HOLD_S 1.5 s plus the switch).
- A 200 ms / gain 8 snapshot (cover off, an out-of-focus bright scene) shows colour
  working but with **a cyan centre and magenta edges**: the ISP's lens-shading
  correction is tuned for the camera module's own lens, not the telescope. Fixable
  with a tuning file that makes the lens-shading table flat (done in code 2026-11-29,
  see below). At 200 ms
  the fast view runs at ~5 fps (the frame period follows the exposure).
- No 3B+ under-voltage events after the 06:28 supply change through these tests.

## 2026-11-27: OS maintenance yields to the telescope (both Pis)
- Why: the Zero's apt update (08:04) and man-db rebuild (08:05) ran while the user was
  debugging the stream, and its daily upgrade (06:25) during the MJPEG probes; each
  deploy also ran an `unattended-upgrade --dry-run` that took minutes on the Zero.
- Now (user's choice, no fixed time window): the maintenance units (apt-daily,
  apt-daily-upgrade, man-db, e2scrub_all, fstrim, dpkg-db-backup, logrotate) get a
  drop-in (`hardware/*/rootfs/usr/local/lib/roboscope/maintenance-dropin.conf`):
  - `ExecCondition=` `maintenance-ok.py`: skip the run while the local camera server
    (Zero) or hub (3B+) reports `idle: false`, asked with `/api/status?passive=1` so
    the question doesn't wake it; run anyway if nothing answers;
  - `Nice=19`, `CPUWeight=1`, `IOSchedulingClass=idle`, `IOWeight=1`.
- Deploys no longer run the dry run (the Zero's provisioning took 2 min 22 s after
  the change, most of it the systemd reloads and the camera restart).
- Verified with the camera page open: both Pis show the priorities on man-db.service,
  and `systemctl start man-db` logged "Skipped due to 'exec-condition'" with
  "roboscope: telescope in use". The check itself costs ~2.6 s of CPU on the Zero (at
  the lowest priority) per maintenance run.
- Consequence: a browser tab left streaming all day postpones maintenance all day;
  each daily timer tries again the next day.

## 2026-11-29: flat lens shading for the fast view
- **Correction (later the same day):** this entry's premise was wrong. The cast is
  not caused by the stock tables; it is a fixed pattern already in the raw data. See
  "colour shading: in the raw data, corrected with measured tables" below.
- What lens shading is and why the stock tables are wrong at prime focus:
  hardware/camera_pi/README.md, "Lens shading (fast view)".
- The Zero's and the 3B+'s `ov5647.json` are identical (md5 3ed84db8…, both from
  `libcamera-ipa`), so the tables read on the 3B+ are the ones the camera uses. Range
  across the frame: luminance 1.004–2.263; Cr 1.031–1.105 (3000 K), 1.295–1.488
  (5000 K), 1.511–1.569 (6500 K); Cb 1.659–1.839, 1.161–1.271, 1.151–1.255. Red rises
  towards the edges and blue peaks in the centre at every temperature.
- Source of the fast view's cyan centre / magenta edges, from the Zero's
  `/usr/share/libcamera/ipa/rpi/vc4/ov5647.json`, `rpi.alsc` (read 2026-11-27): a
  16×12 luminance table from 1.01 at the centre to 2.24 in the corners, applied at
  `luminance_strength` 0.5; colour tables that vary across the frame (Cr at 3000 K:
  centre 1.031, corner 1.105; Cb: 1.831 and 1.684); and the adaptive correction on.
  All of it is tuned for the module's own lens, which is removed at prime focus. Auto
  white balance then shifts the whole frame. The raw view and locate don't use the ISP
  and are unaffected.
- Change: `lens_shading` setting, default "flat". The Zero's server opens the camera
  with a copy of the stock tuning in which each colour table is its own mean (keeps
  the per-colour-temperature gain AWB was tuned with), the luminance table is 1.0 and
  `n_iter` is 0 (adaptive off). "stock" reopens it with the unmodified file. The page
  has a "Lens shading" control. Nothing on the Pi's disk changes.
- On the Zero (06:12–06:21): the first version never applied the flat tables. Every
  open logged `Using tuning file /usr/share/libcamera/ipa/rpi/vc4/ov5647.json`. Cause:
  `_open` called `Picamera2.global_camera_info()` (for the model name) before
  `Picamera2(tuning=...)`. libcamera loads the tuning when picamera2 starts its camera
  manager, and that call started it while `LIBCAMERA_RPI_TUNING_FILE` was still unset;
  the open that followed reused it. A probe with the service stopped showed
  `Picamera2(tuning=dict)`, `(tuning=path)` and `(tuning=None)` each loading their own
  file, three times in one process (picamera2 0.3.39, libcamera 0.8.0+rpt20261104).
  Fix: the model comes from the previous open's camera_properties; the server opens
  with stock first, then reopens with flat.
- After the fix: startup logs stock then `/tmp/tmp…` (flat); switching to stock and
  back logs each file in turn, and the stream pauses 1.2–1.5 s per switch.
- **Not yet checked: the colour itself.** The scene was dark (green ~17 of 255 at
  10 ms gain 1, unchanged at 300 ms gain 8, before sunrise), so centre/edge colour
  ratios were noise. Repeat in daylight or with a lamp: `/api/jpeg` frames with flat
  vs stock, compare centre and edge R/G and B/G, and check white balance looks right.

## 2026-11-29: automatic OS upgrades off; upgrade by hand (both Pis)
- Why: after power-up the apt timers catch up on missed runs. On the Zero
  `unattended-upgrade` started at 05:49, 3 min after boot, while the camera was still
  idle (so the "yields to the telescope" check let it run), upgraded 7 packages
  (wireless firmware, login.defs, passwd) and held the dpkg lock until 05:58. The
  camera deploy at 05:5x failed on that lock. The Pis are only on while the user works,
  so every automatic upgrade lands in a session. The user chose to turn them off.
- Change: `20auto-upgrades` sets Update-Package-Lists, Unattended-Upgrade and
  AutocleanInterval to 0 on both Pis (checked with `apt-config dump` after deploying).
  `scripts/upgrade_pis.sh` upgrades both (apt-get update + unattended-upgrade, same
  policy as before, no automatic reboot) and touches `/var/lib/roboscope/last-os-
  upgrade`. `upgrade-age.py` prints the age at each SSH login (update-motd.d), as a
  WARNING past 30 days or when nothing is recorded; the camera page shows the same
  for both Pis. Provisioning now waits up to 15 min for the dpkg lock instead of
  failing.
- State after deploying: both Pis' logins and the page say "no OS upgrade recorded"
  until `upgrade_pis.sh` is first run (not run yet; left to the user).
- Later the same day: an **Upgrade OS** button on the camera page (user's choice of
  a passwordless sudoers rule over typing the password into the page, which would
  cross the LAN as plain HTTP). Both Pis get `/usr/local/sbin/roboscope-os-upgrade`
  and a sudoers rule for that one command; `upgrade_pis.sh` now uses it too and no
  longer asks for a password. The button starts it as a transient systemd unit on
  each Pi (outside the Zero camera service's IP filter, which blocks all outside
  traffic) and the page shows progress. Accepted risk: anyone who can open the page
  can start an upgrade.

## 2026-11-29: camera gain: analogue to ~12x, digital above
- Question: libcamera accepts AnalogueGain 1-63.94 for the OV5647; is all of it real
  (analogue) gain? Method: `scripts/camera_gain_probe.py` on the Zero (camera server
  stopped ~1 min): dark frames at 0.2 ms, raw 10-bit, one Bayer colour (G1), central
  half, two frames per gain.

  | gain | sigma ADU | sigma/gain | dark mean | values near the dark level |
  |---|---|---|---|---|
  | 1 | 0.52 | 0.52 | 16.2 | every code |
  | 2 | 0.66 | 0.33 | 15.5 | every code |
  | 4 | 0.90 | 0.22 | 15.0 | every code |
  | 8 | 1.42 | 0.18 | 14.3 | every code |
  | 12 | 1.99 | 0.17 | 14.2 | every code |
  | 16 | 2.78 | 0.17 | 11.6 | odd codes only (step 2) |
  | 24 | 3.81 | 0.16 | 12.5 | mixed |
  | 32 | 4.90 | 0.15 | 9.0 | every 4th code (step 4) |
  | 48 | 5.25 | 0.11 | 5.0 | clipped at 0, unreliable |
  | 63.9 | 6.34 | 0.10 | 6.4 | clipped at 0, unreliable |

- Conclusion: analogue up to at least 12x (every code used, noise referred to gain 1
  falling 0.52 -> 0.17). From 16x the sensor multiplies digitally (missing codes), and
  noise/gain stops improving (0.15-0.17 from 8x to 32x). libcamera's DigitalGain stayed
  1.03 throughout, so the multiplication is inside the sensor, in the raw data. The
  dark level also sinks and clips at 0 above ~16x, cutting off the low side of the
  background noise. Practical rule: gain <= ~12; for more signal use a longer exposure.
  The falling noise/gain at 48-64 is an artefact of the clipping.
- The first attempt through the hub (2x2-summed frames, median-based noise) was too
  coarse: sums hide a per-pixel step and the median quantized the noise. The per-pixel
  probe replaced it.
- Recorded: config/hardware_calibration.json cameras.narrow.max_analogue_gain (12,
  sigma 4) and read_noise_adu_gain1 (0.52). The camera page's gain slider marks 12x.

## 2026-11-29: colour shading: in the raw data, corrected with measured tables
- Trigger: with a lit scene (a tree, in focus) the fast view's colours looked right at
  dawn and turned washed out, with a green centre and magenta edges, after sunrise. The
  user rightly doubted the "it's the stock tables" explanation. Tests, in order:
  1. Software state: no restart, error or code change on the Zero between "good" and
     "bad" (same process since 06:44, code from 06:19); a fresh restart gave identical
     colour (centre R/G 0.81 / edge 1.09 both times). The cast is in the Zero's JPEGs,
     so the page (flip) can't cause it. The 2026-11-27 out-of-focus snapshot (stock
     tables) shows the same pattern.
  2. Washed-out look: overexposure as the light grew (31.6 ms x gain 11.3 unchanged).
     At 4-8 ms the leaves were green and red berries visible again. The radial cast
     stayed.
  3. Raw vs processed in the same request (probe on the Zero, each tuning in its own
     process): raw R/G edge/centre 1.30, B/G 1.37 with every tuning; processed 1.38-1.49
     and 1.37-1.57. The ISP follows the raw data; the stock tables mainly change edge
     brightness. (In one run that switched tuning three times in one process, the later
     tunings didn't take effect; unexplained. The server's switching was confirmed by
     separate measurements.)
  4. Scene vs fixed: a 0.159 deg az move (half a frame, via the hub's jog API, guarded,
     returned to within 0.009 deg) shifted the tree but not the colour pattern: fixed
     to the camera/telescope.
- Measurement (scripts/flat_field_run.sh): 16 raw captures at a 4x4 grid of offsets
  (+-0.3 deg az, +-0.2 deg alt; returned to +0.002/-0.001 deg; camera server stopped
  ~5 min), fitted by scripts/flat_field_fit.py: R/G edge/centre 1.306, B/G 1.372, up
  to 1.41 / 1.55 in the corners; fit rms 1.0% / 1.6%; per-capture scatter 1.8% / 3.7%;
  minimum exactly at the frame centre. Brightness could not be measured (left half:
  corners 0.78, right half 1.10: the scene's lighting). Data: data/flat_field_20261129
  (not committed). Recorded: hardware_calibration.json
  cameras.narrow.colour_shading_{rg,bg}_edge_over_centre.
- Cause: unknown; the centred, fixed pattern fits sensor microlenses made for the stock
  lens's steep light. The IR-cut filter question is open (the user doesn't think it
  was removed; nothing in software can remove it).
- Correction, two lessons:
  - First tables (scaled to mean 1, then to 1 at the centre) made the frame evenly
    purple, identical either way: libcamera divides each colour table by its own
    minimum, per channel (raspberrypi/libcamera alsc.cpp compensateLambdasForCal, read
    via GitHub 2026-11-29), so only a table's shape counts and the correction raised
    red and blue in the centre. AWB couldn't undo it (it moves along its colour-
    temperature curve). The same reading found `normalise` and `reaverage` in that
    file to be no-ops as written (std::for_each discarding results); not relied on.
  - Fix: also multiply the AWB ct_curve's r and b by the centre boost (x1.402, x1.523).
    A probe confirmed it before it went into the code.
- Result (hub, 8.91 ms, gain 6.06): "measured" R/G 0.64/0.66/0.65 and B/G 0.79/0.79/0.77
  (centre/mid/edge) vs "flat" 0.75/0.96/1.11 and 0.71/0.94/1.14. Even across the frame.
  The overall tint is AWB's (on an almost all-green scene it chose ~3600 K: a little
  teal). "measured" is now the default.

## 2026-11-30: hub gotos on hardware (mount adapter, first run)
- Setup: Pis and mount freshly powered; the new code was deployed to the 3B+
  (`deploy_host_pi.sh --code-only`); encoders calibrated through the hub (CAL); the
  scope was where the user left it, so the goto anchor was the encoder zero. Power
  stayed clean (`get_throttled` 0x0 before and after). The scripts ran on the 3B+
  through `CameraClient` (scratch files, not committed).
- Seven gotos within ±2° of the anchor (+az, back, +alt, back, two two-axis moves,
  home), default `GotoParams`. The phases were slew at 2°/s, approach at 0.25°/s and
  nudge at 0.05°/s, all ending in +. Results:
  - All seven `done`, with no firmware events.
  - 4.8–6.7 s per goto. A nudge was needed in 5 of 7.
  - Final encoder error at most 0.0075° (27″), within the 0.01° tolerance. Azimuth
    tends to end short (−0.005 to −0.007°), as the stop-early rule intends.
  - These are *encoder* errors. Backlash and slip don't show in them, so true
    pointing error still needs the camera (the daytime test).
- Cancel: Stop, 0.8 s into a goto to +3° az, cancelled it.
  - Azimuth coasted 0.27° after the Stop at 2°/s, then held still.
  - The goto sent nothing more, and the soft limits were lifted again.
  - At that moment altitude was at −0.93°. Its slew back to the pre-point (−0.5°)
    runs until it passes the pre-point, then coasts, so it went about 0.4° beyond. That's harmless (the
    approach just starts lower), but it costs ~1.7 s at 0.25°/s. Possible
    refinement: a slower slew for short reversals.
- Window: a goto to +9.5° az was refused (HTTP 400, "the window is ±9°"). The anchor
  stayed at the zero.

## 2026-12-01: tube IMU first read; Zero without a camera; fixed Wi-Fi addresses
- Setup: the MinIMU-9 wired to a replacement Zero with header pins (the SD card moved
  over; no camera on that board yet), per `wiring_imu_zero.md`. Provisioned with I2C on
  and rebooted.
- First scan found nothing, with **both SDA and SCL reading low** (`pinctrl get 2,3`),
  although the Pi's own 1.8 kΩ pull-ups should hold them high. The cause was poor
  contact in the user's connectors. After the user remade and rang them out, both lines
  read high and `i2cdetect -y 1` showed **0x1d and 0x6b: a v3**, as assumed. Lesson: a
  low idle bus means a connection fault, not software.
- The camera server exited at startup without a camera ("No camera number 0 found"),
  restarting every few seconds, so the IMU wasn't served. Fixed: `main()` falls back to
  `NoCameraSource` and keeps serving the IMU and status, with "no camera: …" as
  `last_error`.
- About 6 h later the IMU page showed the Zero as disconnected. Its server was still
  running, but every request failed with "RuntimeError: can't start new thread": 370
  threads, all asleep, ~3 GB of virtual memory (the 32-bit address space, filled by
  thread stacks). The cause was `/stream`, which noticed a departed client only when
  a write failed. With no camera it never writes, so every reconnect from the hub's
  stream left a thread waiting forever. Fixed: while no frames arrive, the stream
  checks its socket for EOF every `STREAM_POLL_S` (5 s) and ends (`_client_gone` in
  server.py). There is a regression test. After the redeploy the server runs 8 threads.
  The same leak could hit a Zero with a camera whose capture stalls.
- First readings, board at rest on the bench (200 samples over 10 s at 20.0 Hz, via the
  hub), board frame, uncalibrated:
  - accelerometer: (−0.374, −0.903, +0.302) g, |a| = 1.023 g (scale ~2% high; step 2
    calibrates it); SD 1.5, 0.7, 1.0 mg per axis;
  - gyro: bias (−1.10, +2.57, +0.10) °/s; SD 0.08, 0.08, 0.19 °/s;
  - magnetometer: (1044, 1087, −1750) counts; SD 14, 4, 7 counts.
- The replacement board got a new DHCP address (192.168.0.135), because the router's
  reservations follow the Wi-Fi MAC. Both Pis now set a **fixed address** in their own
  Wi-Fi profile (`WIFI_ADDRESS` in each provision.sh): Zero 192.168.0.223, 3B+
  192.168.0.197; gateway and DNS 192.168.0.1. Both were rebooted and came up on them;
  the 3B+ showed no power flags (`get_throttled` 0x0). The router's old reservations
  still keep these addresses from other devices; if they are removed, keep the two
  addresses outside the DHCP pool.

## 2026-12-03: new Uno; IMU on the original Zero; one uncommanded-alt alarm
- Setup: the user's rewiring with a new Uno R3 (USB serial 75335313437351D0A241) on the
  3B+, the IMU moved to the original Zero W (same SD card; it came up on the fixed
  192.168.0.223), camera reconnected. Firmware uploaded and verified (11,002 bytes);
  both motor-board links up; CAL gave 189/169, as on 2026-11-24.
- All checks passed with nothing moving: no power flags on either Pi; USB link 0.35 ms;
  camera fast view ~28 fps through the hub (after waking from idle); IMU 19.9 Hz, no
  missed samples.
- **One alarm, not reproduced.** At 12:17:10, mount idle and still uncalibrated, nothing
  commanded, the firmware logged `EVT uncommanded alt delta=-1 pwm=255 STOP NOT
  ACKNOWLEDGED - CUT POWER`. That is one status poll claiming full drive (PWM 255) with
  1 count of motion, followed by a single failed Stop handshake (the uncommanded-motion
  guard tries Stop once per poll, not with stopAxis's retries). No further event; the
  link stayed up. It came 2 s after the camera's fast stream started (Zero to 30 fps
  and 100% CPU, powered from the same 3B+ USB ports as the Uno), so a dip on that rail
  was a candidate cause.
  - Repeat (calibrated, user present): the fast stream started and stopped 10 times
    (20 s on, 10 s off) while /api/mount was polled every 0.5 s. No new event, no
    position change, links up, `get_throttled` 0x0 on both Pis.
  - Most likely a single corrupted status read (like the PWM 252 garbage of
    2026-11-24), but not proven. The firmware logs only an event's start, so how long
    it lasted is unknown. Before CAL the encoder counts may not show real motion.
- **Nudge test** (first look; the user says some bumps weren't representative: the setup
  wasn't fully mounted and one bump was too hard): the user pushed the tube by hand
  in altitude and azimuth, mount calibrated, nothing commanded, /api/mount polled
  every 0.2 s for 150 s. Result: no events, no link change, and the position moved
  by only 0.0002° in altitude (about 1 count) over the whole run. Bumps don't reach
  the motor-shaft encoders, presumably because the gearing can't be back-driven by
  pushing the tube (drive type not confirmed). So bumps alone shouldn't trip the
  uncommanded-motion guard, but a pointing shift from a bump (flex, slip) would be
  invisible to the encoders; only the IMU or a plate solve would see it. To repeat
  with the tube mounted and realistic bumps.
- **Nudge test repeated, camera and IMU mounted on the tube** (user's realistic bumps:
  altitude both ways, azimuth both ways). The mount was calibrated and nothing was
  commanded. /api/mount was polled every 0.2 s and every IMU sample (20 Hz) was
  recorded for 150 s.
  - Encoders: **no change at all** (az 0.0000°, alt 0.0000° at the end); no guard
    events, links up, no power flags.
  - IMU: 4 bumps, each 0.1–0.2 s long, peak rotation rates of 8.7, 11.3, 22.3 and
    13.2 °/s. Lasting tilt change of the gravity vector (2 s at rest before vs after
    each bump): 192, 92, 855 and 200 arcsec; **537 arcsec (0.15°) from start to end**.
    The noise of that measure is a few tens of arcsec (a dry run at rest gave 15–48").
  - So realistic bumps shift the pointing by up to ~0.24° (most of the camera's ~0.3°
    field) without the encoders seeing it: flex, slip in the drive or clutch, or the
    tube or IMU shifting in their mounts. The IMU sees the tilt part (altitude and
    roll); a shift purely in azimuth would show only in the gyro or a plate solve. The
    test can't tell which part moved; a camera image before and after would.
  - Design consequence: the uncommanded-motion guard needs no special case for bumps
    (they never reach it), but the pointing model does. A gyro spike above a few °/s
    with the mount stopped should mark the pointing as suspect, until a plate solve
    (or the IMU tilt) re-establishes it.
- **Guard fix (firmware, same day).** The uncommanded-motion guard now:
  - retries Stop like `stopAxis` (20 tries, 20 ms apart);
  - calls a motor seen on for one poll a `glitch` (logged once it's still, with peak
    PWM, counts and duration), and raises `uncommanded` only if it's still on at the
    next poll;
  - prints CUT POWER only when every retry of a Stop failed, once per episode;
  - logs motion with the motor off as a `bump` (a note, not an alarm, one precautionary
    Stop);
  - logs `cleared <kind> <axis> counts=.. ms=..` when an episode ends.
  The host's `move_by` and goto no longer abort on the glitch/bump/cleared notes
  (`MotorController.stop_events`). Under this firmware the 12:17 reading would most
  likely have shown as `EVT glitch alt pwm=255 counts=-1 ms=~100`. Uploaded (11,864
  bytes, verified); links up, calibration kept. Check (user's go): five gotos
  through the hub, ±1° on each axis and back to 0, each followed by 3 s at rest past
  the 1.5 s coast grace. All finished (final errors ≤ 0.008°), **no events of any
  kind** (so coast after a stop raises no false bump or glitch), `get_throttled` 0x0.
  The glitch, bump and cleared reports themselves haven't occurred on hardware yet.
- **Flat field re-measured on a grey overcast sky** (16:15–16:25; the user
  pointed the scope at plain grey sky and offered it for calibration). scripts/flat_field_run.sh: 16
  positions, all captured; mount returned to within 0.003°. The light faded during the
  run (exposure at gain 1 rose from 320 to 770 ms). Fit (scripts/flat_field_fit.py,
  data/flat_field_20261203, not committed): R/G edge/centre **1.260**, B/G **1.134**;
  fit rms 0.6% / 0.5%; per-capture scatter 0.1% / 0.2%, a tenth of the 2026-11-29 run
  on a tree through a window (1.306 / 1.372, scatter 1.8% / 3.7%).
  - Red agrees with 2026-11-29 within 4%; blue differs a lot (1.37 vs 1.13). Either the
    blue shading depends on the light's spectrum (foliage vs grey sky), or the textured
    green scene biased the earlier blue fit. Not settled; a repeat on another sky (or
    with a known light source) would tell.
  - The new table replaced lens_shading_ng102.json and was deployed to both Pis. On the
    same sky, fast view, corner/centre colour ratios went from up to 5% off (bottom
    corners greenish) to within 1–2% (rough: JPEGs near white). Recorded in
    hardware_calibration.json (cameras.narrow.colour_shading_*).

## 2026-12-04: 12 V battery to 5 V converter for the Pis (Tekivi SJ-LED-DC-DC)
- Purpose: run the 3B+ (and the Zero and Uno it powers over USB) from the mount's 12 V
  battery, with a short cable to the 3B+.
- Identification (user's photos): back silkscreen "TEKIVI SJ-LED-DC-DC"; no maker
  datasheet found online. The board is a common LM2596 module with a 3-digit
  voltmeter and a select button: chip marked "LM2596S-ADJ P+" (National logo,
  code JM35RP), 47 µH inductor ("470"), 100 µF 50 V input and 220 µF 35 V output caps (as read from the photos),
  one 3296 trim pot (voltage only, no current-limit pot), screw terminals IN/OUT. It is
  a voltage regulator, not a constant-current LED driver, despite the name. The
  chip's authenticity isn't checked (copies of this chip are common).
- Chip limits, from TI's datasheet SNVS124G (March 2023) [1]:
  - rated 3 A output load current; input 4.5–40 V, 45 V absolute max (§1, §7.1, §7.3);
  - switch current limit 3.6 / 4.5 / 6.9 A min/typ/max at 25 °C (peak; 3.4–7.5 A over temperature; §7.9);
  - 150 kHz switching; thermal shutdown and current-limit protection (§1, §7.9);
  - efficiency 80% at 12 V in, 5 V out, 3 A (5 V fixed version, §7.6);
  - switch saturation 1.16 V typ, 1.5 V max at 3 A, so input must stay well above the
    output (§7.9);
  - thermal: the TO-263's copper is its heat sink; RθJA 50 °C/W with 0.5 in² of copper,
    30 with 2.5 in², 20 with 3 + 16 in² (§7.4). At 2 A, 12 V in, 5 V out on 9 in² of
    2-oz copper the junction runs ~47 °C above ambient (Figure 9-19, p. 34); "when load
    currents higher than 2 A are used, double-sided or multilayer PCB with large copper
    areas or airflow can be required" (§9.4.3).
- Assessment: this module's board is about 1.5 in², far less copper than TI's test
  board, so treat it as good for about 2 A continuous in still air, less in a closed
  box; 3 A only briefly or with airflow/heatsinking. At 2 A out (≈10.5 W) it draws about
  1.1 A from the battery at 80% efficiency.
- Open: the system's actual 5 V current (read from the bench supply with the camera
  streaming); the output voltage to set (5.25 V hoped for with the short cable; check
  `vcgencmd get_throttled` under load); behaviour when the mount's motors pull the
  shared battery down.
- References:
  1. Texas Instruments, *LM2596 SIMPLE SWITCHER® Power Converter 150-kHz 3-A Step-Down
     Voltage Regulator*, SNVS124G, revised March 2023. Local:
     documentation/LM2596-datasheet.pdf; https://www.ti.com/lit/ds/symlink/lm2596.pdf
- **First load test on the converter** (09:37–10:01, LM2596 module fed from the bench
  12 V supply, output set to 5.5 V, the old long cable to the 3B+; the Zero and the Uno
  powered from the 3B+ as before):
  - A first try at 5.25 V was invalid: a charge-only cable left the Zero without its
    USB link, and another battery pack was still attached. Then at 5.5 V, with the
    mount's 12 V battery unplugged by mistake, the motor bus gave dozens of `garbage`
    and `link down/up` events and false glitch/uncommanded/bump notes. The garbage
    also made the firmware read the encoders as calibrated, so a goto Claude sent as a
    probe started (09:51:19) and was stopped after 6 s; with the mount unpowered
    nothing moved. Lesson: a status that says "calibrated" after garbage isn't proof.
  - Clean run (mount powered again; hub restarted, so positions zeroed; CAL 189/169),
    3B+ power flags logged every second:
    - idle 60 s, then the camera's fast stream (28–29 fps): no flags on either Pi;
    - five ±1° gotos during the stream: all done within 0.006°, no events;
    - stream plus all four 3B+ cores busy for 60 s: **under-voltage on the 3B+**,
      three episodes 17–60 s in (kernel "Undervoltage detected" 10:00:03–10:00:07 and
      10:00:33–10:00:49; `throttled` 0xd0005), plus the 60 °C soft temperature limit
      (55.8 °C read just after). Camera stream unaffected (27.9 fps); the Zero stayed
      at 0x0 throughout.
  - So at 5.5 V on the long cable the converter carries normal operation but not a
    full CPU load on the 3B+, which plate solving will produce. Next: the planned
    short cable, the converter's voltage under that load, and the bench supply's
    current at each phase.


## 2026-12-04: camera calibration and backlash on an outdoor LED (afternoon)
Setup: the rig outdoors, aimed at a small LED 5–100 ft away (far out of focus), first
hardware runs of the new tracking code (`mount/guide.py`). Daylight; the LED was nowhere
near the Sun. **The mount's 12 V battery was at ~10 V** (the user read it afterwards),
so the azimuth results below may be partly a power problem; repeat on a full battery.
Data: `data/backlash_20261204_162401.json` (run 1) and `_163855.json` (run 2), from
`/tmp/backlash.py` on the 3B+ (per axis, legs −,+,−,+ at 0.01°/s until the image moved
120 px or the encoder 0.6°; encoder and centroid ~2.5×/s).
- **Locate speed:** 0.9–2.1 s per fix in the fast view (the camera switches to raw
  frames for each one), 0.30–0.46 s in the raw view. The guide now switches the view
  to raw while it runs.
- **First calibration attempt failed (az run 6 px/s instead of ~80):** azimuth's gear
  slack wasn't taken up although its last move was +. The guide now takes up slack
  explicitly before each calibration run and at the start of tracking.
- **Star finder bug (fixed):** the defocused LED (~340 sensor px across) was wider than
  `find_star`'s fixed ±12 px window, so its centroid snapped to the 8 px block grid in
  ~30 sensor-px jumps and under-reported motion several-fold (run 1, discarded). It also
  put the page's green box off the LED. The window now grows while the object is
  clipped and re-centres until stable; afterwards the LED's centroid was steady to
  ±1 px and the box sat on it (user). Saturn (rings ~45″) needs the same.
- **Run 2, altitude (consistent):** after every reversal a dead zone of
  **0.023–0.025° (~87″) of encoder travel**, then ~1,500 px/° of image motion, the
  same in both directions. A first altitude backlash figure, with the tube freshly
  rebalanced afterwards (heavy new load at one end).
- **Run 2, azimuth (anomalous):** − legs moved the image ~90 px in the first 0.17°
  and then **stalled** (≈15 px over the next 0.43° while the encoder kept counting);
  + legs showed a **0.43° dead zone** before moving; the moving rate was only ~540 px/°
  (vs ~1,500 for altitude, which should be similar near the horizon). Motion that stops
  while the encoder counts suggests the tube lagging the motor (az lock/clutch slip,
  or drag), consistent with 2026-12-03's bumps that shifted pointing without encoder
  change. The user then tightened the az lock further ("it was pretty tight") and
  rebalanced the tube. Not yet retested.
- **Image scale doesn't match prime focus:** ~1,500 px per degree of altitude
  (≈2.4″/px), against ~7,900 px/° at prime focus. *Resolved that night:* the camera
  is at prime focus (Saturn's drift gives 0.457″/px). The shortfall is the drive
  delivering only part of each short move (the lag described in the night entry
  below), possibly together with the LED being far out of focus.
- Wi-Fi: the user saw lag and continued motion after release on the phone; this Mac
  had a clean link (4 ms, no loss). Separately, the uv-installed Python on this Mac
  got "No route to host" to the 3B+ while curl worked (macOS Local Network
  permission), so test scripts now run on the 3B+ against localhost.

## 2026-12-04: first night on the sky (Saturn, Sirius)
Full write-up, figures and data list:
[first_night_2026-12-04.md](first_night_2026-12-04.md). In short:
- **Plate scale 0.457″/px** (±0.006) from Saturn's drift with the motors stopped
  (32.9 px/s at Saturn's declination, +0.80°): effective focal length ~632 mm.
  Recorded in `config/hardware_calibration.json`.
- **Closed-loop tracking:** 5.9 px RMS (2.7″) over 9 minutes on a windy night, against a
  centroid noise floor of ~3 px with the motors stopped.
- **Open loop:**
  - calibration rates lost Saturn in ~10 s;
  - measured closed-loop rates drifted 1.2 px/s;
  - sky-model rates drifted 2.5 px/s (1.1″/s) over 5 minutes.
- **Lag between motor and tube:**
  - continuous slow tracking: the tube (IMU) follows the altitude encoder within a few
    percent;
  - during and just after short moves: ~40% (median) of the encoder's motion;
  - across long intervals: it seems to catch up.

  Suspected: wind-up plus stiction. It also spoiled the camera calibrations' scale and
  rates. Not yet established as lost rather than delayed motion.
- **Encoders against the sky:**
  - azimuth shows periodic error (rate ±6%, ~13 min, about ±0.03° of pointing);
  - altitude's ratio drifts with position (0.96 → 1.04), pointing to a base tilt rather
    than a scale error. The night's change of counts per degree was reverted on
    2026-12-06.
- **Robustness:** one firmware watchdog stop (a lost POS reply against a 2 s wait);
  camera settings reset on hub restarts (both fixed in software 2026-12-06).
- **Exposure scan (Saturn):** linear to saturation at exposure × gain ≈ 1,200 ms;
  50 ms × gain 4–8 recommended for planets; gain 16 adds noise only.

## 2026-12-06: IMU at rest; clock offsets between the Pis
Tube and electronics off the mount, still on a table; 10 minutes at 20 Hz
(`data/imu_static_20261206_060325.jsonl`, `scripts/imu_static_check.py`). Details in
[test_plan_drive_lag.md](test_plan_drive_lag.md), *Results so far*.
- **Accelerometer:**
  - noise 0.8–1.2 mg per axis;
  - tilt noise 0.017° for 1-s means; Allan deviation 0.005° at 10 s, flat to 60 s;
  - drift 0.004° in 10 min;
  - **|a| = 1.080 g: 8% high, so it needs the six-orientation calibration (T0.2).**
- **Gyro:** biases −1.5, +1.9, −1.1 °/s; noise 0.08–0.17 °/s. Useful only for fast
  moves.
- **Magnetometer:**
  - heading noise 0.27° (1-s means), 0.07° (10 s), 0.04–0.05° (60 s); drift −0.11° in
    10 min;
  - the horizontal field reads 27% of the total (expected ~52% here): uncalibrated
    and/or nearby metal (M1).
- **Clocks:**
  - the Zero's timesyncd reports −1.0 ms to the 3B+ (synced to NTP within 0.5 ms);
  - an independent bound from IMU timestamps: the Zero is at most ~41 ms behind;
  - on 2026-12-04, camera frame times (Zero) against the 3B+'s arrival times gave a
    median latency of 0.116 s, so the clocks agreed within ~0.1 s.

  Clock offsets can't explain the short-move lag. A direct SSH comparison is useless:
  SSH and Python start-up on the Zero take ~3 s per round trip.
