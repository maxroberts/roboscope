# Alignment on the hardware: design for review

**Status:** proposal (2026-12-06), for the user's review before building. It turns the
first night's "find a target from a lock" into a real multi-star alignment, so that a
goto to any target lands within the camera's ~0.3° field.

## Why

On 2026-12-04 the one-target offset found Saturn again after restarts, but missed Sirius
by more than 1.5° after a 120° slew (first-night report §3.8). A single offset can't
absorb:
- **base tilt:** the encoder-against-sky rates showed one (report §4.3);
- **scale errors** in counts per degree (±2–3%, so up to ±3° over 120°);
- **motion lost during long, fast slews** (report §4.1).

The pointing model fits these from a few stars.

## What already exists (simulation-tested)

| Piece | Where | Does |
|---|---|---|
| Pointing model | `align/model.py` | encoder angles ↔ true alt/az with index (IA, IE), base tilt (AN, AW), collimation, axis non-perpendicularity, scale (SA, SE) and flex terms; weighted least squares; terms added as stars accumulate (1 star: IA, IE; 2: + AN, AW; …); hardware terms can be kept between sessions |
| Alignment session | `align/session.py` | pick bright, isolated, spread stars; for each, predict → goto → search (spiral) → observe → refit; Sun check on every move |
| Camera frame | `align/camera_frame.py` | pixel ↔ small sky offsets (scale, roll, flip, boresight) |
| Hub mount | `align/hub_mount.py` | gotos through the hub's API |
| From the first night | `mount/guide.py` | sky model, lock, re-acquire and find (goto, sky-coordinate spiral, auto-detect, closed-loop lock-on), gotos ending in the tracking direction |

## Proposed design

**1. Run the alignment inside the hub, using the guide's machinery.** A new
`Guide.align(stars=…)` (POST /api/guide/align) that, for each star:
1. predicts its encoder position from the **current model** (before the first star,
   from the seed, step 4);
2. moves there with a goto that **ends in the star's tracking direction**;
3. searches with the **sky-coordinate spiral and auto-detect**, with a radius set by the
   model's current uncertainty (wide for the first star, ~0.5° once two are in);
4. **locks on in closed loop** and holds for ~20 s;
5. records the observation **while holding**: the encoder angles and the star's
   predicted true alt/az, with the pixel offset from the boresight converted through
   the camera frame.

   Why while holding: on the first night the tube followed the encoders to within a few
   percent during continuous tracking, but lagged after short moves. Recording during
   steady tracking keeps the lost-motion problem out of the observations.
6. refits the model, then moves on.

**2. Camera frame from what was measured:** scale 0.457″/px (Saturn's drift); roll and
parity from the calibration's image directions (consistent across all three
calibrations: −91 to −97°). Recorded in `config/hardware_calibration.json` (`cameras.narrow`).

**3. Stars:** 2–3 bright stars, well spread in azimuth (the tilt terms need it) and at
30–70° altitude (avoid the zenith, where azimuth is ill-defined, and low altitudes,
where refraction is large), visited nearest-first. The page suggests them
(`StarCatalog.alignment_candidates`); the user can pick.

**4. Seeding the first star**, in order of preference:
- **(a)** the user centres the first star by hand (as on the first night) and presses
  "this is X";
- **(b)** the IMU: accelerometer for level and altitude, magnetometer for a rough
  heading, after their calibration (T0.2, M1);
- **(c)** later, GPS plus the magnetometer, with no user input.

**5. After alignment:** "Go to *name*" on the page (planets, catalog stars):
1. predict with the model;
2. goto, ending in the tracking direction;
3. search if needed;
4. closed loop;
5. each successful lock adds an observation (the model keeps improving through the
   night).

The model's hardware terms are saved between sessions, so a later night needs only 2
stars for the setup terms.

**6. Safety:** the Sun check on every target and search step (as in the session today);
Stop ends everything; the firmware limits as now. See the decision below for the travel
window.

## Decisions for the user

1. **Travel window for alignment and goto slews.** Today scripted moves stay within ±10°
   of where the page last steered. Alignment stars must be tens of degrees apart, so
   either:
   - **(a)** the user steers to each star roughly (exempt from the window), and the
     software does the last few degrees; or
   - **(b)** alignment and "Go to" may slew farther (e.g. a configurable limit, a
     confirmation per slew, the Sun check, and the cables considered fine as the user
     said on 2026-12-04).

   **(b)** makes it automatic; **(a)** keeps the current rule.
2. **How many stars:** 2 (fits index and tilt) or 3 (adds a scale check). 3 is
   recommended for the first sessions.
3. **The first star's seed:** (a) by hand at first; (b) once the IMU is calibrated.
4. **Hold time per star:** ~20 s of closed loop before recording (longer is better
   against the wind; slower).

## What it needs first

- The drive-lag tests T1–T3 (test plan) to confirm that observations taken while
  holding in continuous tracking are trustworthy, and how long to settle after a goto.
- Decision 1 above.
- Simulation tests first (the session's existing tests plus the guide's sky simulator),
  then a night with 3 bright stars.
