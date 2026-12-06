"""Camera-based calibration and tracking: hold a drifting target still in the camera's view.

Details:
    The mount doesn't know where it points in the sky (no alignment yet), so this module
    learns everything it needs from the camera. It runs in the camera hub on the 3B+
    (`roboscope.camera.server --mount`, which builds it with `make_guide`), drives the
    axes through `MountJog`'s scripted rates (`track_start/track_rates/track_end`), and
    finds the target with the hub's own locate (`CameraServer.locate`: the brightest
    object's centroid in a fresh frame, full-sensor pixels).

    **Calibration** (`Guide.calibrate`, POST /api/guide/calibrate), with the target
    (e.g. Saturn) roughly centred and the mount stopped; about 15 s:
      0. The hub's view switches to raw for the duration (locate is ~3× faster
         there), and back afterwards; tracking does the same.
      1. *Drift*: motors stopped; locates over `drift_s` give the target's image
         velocity d (px/s), i.e. the sky's motion.
      2. *Azimuth*, then *altitude*: first a **slack take-up** (`_take_up`): the axis
         alone in + at `takeup_dps` until the image has moved `takeup_px` beyond the
         drift (at most `takeup_max_deg`). Added 2026-12-04 after the first hardware
         try: an az run that began with untaken slack moved the image at 6 px/s
         instead of ~80. Then the run: the axis alone at +`run_dps` for `run_s`
         (locates in the first `spin_up_s` are skipped). Each phase runs on past its
         time, up to 3×, until it has `min_points` fixes. Image velocity minus d,
         divided by the axis's speed (fitted from the encoders), gives that axis's
         column of J, the image motion in px per mount degree.
      3. Results: J (2×2), d, and the axis rates that cancel the drift,
         r = −J⁻¹·d (mount °/s): sidereal tracking for this target, now, without the
         site or an alignment. Also, as checks: plate scale (3600/|J_alt| ″/px, using
         the altitude counts/° calibration, ±3%), roll (image direction of +alt),
         parity (the sign of det J, which a mirror in the light path flips), the angle between the axes' image directions
         (≈90° expected), an altitude estimate (|J_az|/|J_alt| = cos alt), and a
         declination estimate from the drift speed (15.04″/s × cos dec).
    The result is rejected if a run barely moved the image (`min_axis_px_s`) or the
    two axes' image directions aren't roughly perpendicular (`axis_angle_range`).
    Both take-ups and runs are in + (the goto approach direction); calibration is also
    refused if an axis's last motion was −. The encoder travel each take-up needed is
    saved as `slack_deg`: an upper bound on the slack from the starting state (not
    the full backlash, unless the axis last moved the other way). A failed
    calibration's phases are saved as guide_failed_cal_*.json for diagnosis.
    Each result is saved to `save_dir` (data/guide/ on the Pi) with the raw fixes; the
    newest one under `MAX_CAL_AGE_S` is loaded when the hub starts. J's azimuth column
    depends on altitude and r on the target and time, so recalibrate for a new target.

    **Tracking** (`Guide.track`, POST /api/guide/track). First, each one-direction
    axis (below) takes up its slack in its tracking direction (`_take_up`, the other
    axis stopped), so the first corrections aren't swallowed by the gears. Then:
      - "open": run the axes at r. No camera involved.
      - "closed": hold the target on the pixel where it was when tracking started.
        Each locate gives the error e (px); the mount correction is Δm = −J⁻¹·e, and
        each axis runs at base + clamp(gain·Δm), where base = r + an integral term
        that follows slow rate changes (the alt/az rates change as the target moves).
        **One direction per axis** (the user's choice, to keep backlash out). Each
        axis's mode is fixed when tracking starts: an axis whose calibrated rate is at
        least `bidir_below_dps` is never driven against it (it may slow or stop, and
        the integral term is clamped so the base rate can't change sign). An axis with
        a smaller rate (altitude near the meridian) may correct both ways, with a
        `deadband_px` deadband. If a one-direction axis sits at 0 for over 10 s, the
        target's rate on that axis has probably changed sign (e.g. altitude after the
        meridian); status says so, and a recalibration picks the new direction.
      - A manual nudge from the page overrides an axis while held (MountJog; releasing
        the button returns that axis to tracking). Once no button is held and
        `retarget_after_s` has passed since the last nudge, the next fix becomes the
        new hold point, so nudging re-centres instead of fighting the loop.
      - A missing fix, or one more than `jump_px` (plus expected motion) from the last
        good fix, counts as lost: the axes run at the base rate (open loop). After
        `lost_stop_s` without the target, tracking stops.
      - Each closed-loop step is appended to a CSV log in `save_dir`.

    **Spiral search** (`Guide.spiral`, POST /api/guide/spiral), for finding a target
    without a finder: from the current pointing, a square spiral in mount degrees
    (legs az +, alt +, az −, alt −, lengths step, step, 2·step, 2·step, ...) at
    `speed_dps`, in the fast view so the person can watch, until a leg would end
    beyond `max_radius_deg`. The person presses ■ when the target appears and the
    mount stops there. A spiral that runs out goes back to the start with a goto.
    Azimuth steps are mount degrees, so on the sky they shrink by cos(altitude).
    Legs reverse direction, so backlash makes the pattern a little uneven; it's for
    finding, not measuring.

    Safety: everything moves through MountJog's scripted rates, so the ±10° travel
    window (with firmware soft limits), MAX_TRACK_DPS, Stop, gotos and the firmware's
    checks all apply. Corrections are capped at `max_correction_dps`. There's no Sun
    check: tracking follows the sky from where the person pointed, so it never brings
    the tube nearer the Sun than they did (and calibration moves < 0.2°); the spiral
    search stays within its radius (≤ 6°) of where they pointed.

    Timing: fix times are mid-exposure on the camera's clock (frame start_ns +
    exposure/2); encoder samples use the hub's monotonic clock. Only rates are
    compared across the two, so their offset doesn't matter.

    Tested with a simulated sky camera over `SimulatedController`
    (tests/test_mount_guide.py). Not yet run on a star.
"""

import csv
import json
import logging
import math
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from datetime import datetime, timezone

from .controller import AXES, ControllerError

log = logging.getLogger(__name__)

SIDEREAL_ARCSEC_S = 15.041
MAX_CAL_AGE_S = 6 * 3600          # older saved calibrations aren't loaded
SPIRAL_LIMITS = {"step_deg": (0.05, 3.0), "speed_dps": (0.01, 1.0),
                 "max_radius_deg": (0.1, 6.0)}


class GuideError(Exception):
    """Calibration or tracking can't start or went wrong (the message says why)."""


@dataclass(frozen=True)
class GuideParams:
    """Tuning for calibration and tracking (see the module notes)."""
    drift_s: float = 5.0             # calibration: motors stopped
    run_s: float = 4.0               # calibration: each axis run (after spin-up)
    run_dps: float = 0.01            # ≈ 2.4× sidereal; ~80 px/s on the 0.44″/px camera
    spin_up_s: float = 1.0           # skip fixes this long after a rate change
    takeup_dps: float = 0.03         # slack take-up speed
    takeup_px: float = 25.0          # take-up ends once the image has moved this far
    takeup_max_deg: float = 0.6      # ... or fails after this much encoder travel
    min_points: int = 4              # fixes needed per calibration phase
    min_axis_px_s: float = 10.0      # each run must move the image at least this fast
    axis_angle_range: tuple = (60.0, 120.0)   # accepted angle between the axes' image motions
    edge_px: float = 120.0           # a phase ends early this close to the sensor edge
    gain_per_s: float = 0.3          # P: correction rate per degree of error (1/s)
    integral_per_s: float = 0.03     # I: base-rate change per degree of error per s
    max_correction_dps: float = 0.01
    max_integral_dps: float = 0.005
    bidir_below_dps: float = 0.0015  # ≈ 0.36× sidereal: below this an axis may reverse
    deadband_px: float = 4.0         # bidirectional axes ignore errors this small
    jump_px: float = 250.0           # a fix this far from the last good one isn't it
    lost_stop_s: float = 60.0        # stop tracking after this long without the target
    retarget_after_s: float = 1.0    # after a manual nudge, adopt the next fix as target
    open_loop_poll_s: float = 1.0
    lock_max_err_px: float = 40.0     # closed loop records a lock while holding this well
    rate_log_s: float = 60.0          # closed loop logs achieved vs sky rates this often
    reacq_step_deg: float = 0.15      # re-acquire's spiral (field ~0.33 x 0.25 deg)
    reacq_speed_dps: float = 0.05
    reacq_radius_deg: float = 0.6
    reacq_flux_frac: float = 0.3      # a fix this bright vs the lock's flux is the target
    sky_rate_dt_s: float = 30.0       # sky rates: central difference over ±this
    find_step_deg: float = 0.2        # finding a different target (larger pointing error)
    find_speed_dps: float = 0.15
    find_radius_deg: float = 1.5
    find_flux_frac: float = 0.1       # a different target: at least this x the lock's brightness


def _fit_line(ts: list[float], vs: list[float]) -> tuple[float, float]:
    """Least-squares slope and value at the mean time of `vs` against `ts`."""
    n = len(ts)
    tm, vm = sum(ts) / n, sum(vs) / n
    stt = sum((t - tm) ** 2 for t in ts)
    if stt <= 0:
        raise GuideError("calibration fixes have no time spread")
    return sum((t - tm) * (v - vm) for t, v in zip(ts, vs)) / stt, vm


def _inv2(m: list[list[float]]) -> list[list[float]]:
    """Inverse of a 2×2 matrix [[a, b], [c, d]]."""
    (a, b), (c, d) = m
    det = a * d - b * c
    if abs(det) < 1e-9:
        raise GuideError("the two axes move the image in the same direction (singular J)")
    return [[d / det, -b / det], [-c / det, a / det]]


def calibration_summary(J: list[list[float]], drift: list[float]) -> dict:
    """Derived quantities from J (px per mount °; columns az, alt) and drift (px/s).

    Returns rates (mount °/s per axis cancelling the drift), plate scale, roll,
    parity, axis angle, and the altitude and declination estimates (module notes).
    """
    Ji = _inv2(J)
    rates = {a: -(Ji[i][0] * drift[0] + Ji[i][1] * drift[1]) for i, a in enumerate(AXES)}
    jaz, jalt = (J[0][0], J[1][0]), (J[0][1], J[1][1])
    naz, nalt = math.hypot(*jaz), math.hypot(*jalt)
    scale = 3600.0 / nalt
    cos_alt = naz / nalt
    dot = (jaz[0] * jalt[0] + jaz[1] * jalt[1]) / (naz * nalt)
    drift_as = math.hypot(*drift) * scale
    cos_dec = drift_as / SIDEREAL_ARCSEC_S
    det = J[0][0] * J[1][1] - J[0][1] * J[1][0]
    return {
        "rates_dps": rates,
        "rates_sidereal": {a: v * 3600 / SIDEREAL_ARCSEC_S for a, v in rates.items()},
        "scale_arcsec_px": scale,
        "roll_deg": math.degrees(math.atan2(jalt[1], jalt[0])),   # +alt direction, x right y down
        "parity": 1 if det > 0 else -1,          # sign of det J: flips if the image is mirrored
        "axis_angle_deg": math.degrees(math.acos(max(-1.0, min(1.0, dot)))),
        "alt_estimate_deg": math.degrees(math.acos(cos_alt)) if cos_alt <= 1 else None,
        "drift_arcsec_s": drift_as,
        "dec_estimate_deg": math.degrees(math.acos(cos_dec)) if cos_dec <= 1 else None,
    }


class Guide:
    """Calibration and tracking for the hub (see the module notes).

    Args:
        mount: the hub's MountJog.
        locate: returns a locate dict like `CameraServer.locate()` ({"found", "x", "y",
            "frame": {"start_ns", "exposure_us", "sensor_w", "sensor_h"}}); may raise
            TimeoutError.
        params: tuning.
        save_dir: where calibrations and tracking logs go (None: not saved).
        view: optional (get, set) pair for the camera view ("fast" | "raw"). While a
            calibration or tracking runs, the view is set to "raw" (locate takes
            ~0.4 s there, 0.9–2.1 s in the fast view, measured 2026-12-04) and the
            previous view is restored when it ends.

    One worker thread at a time; `stop()` ends it. HTTP threads call the public
    methods; `status()` reads only plain attributes.
    """

    def __init__(self, mount, locate: Callable[[], dict], params: GuideParams = GuideParams(),
                 save_dir: Path | None = None, view: tuple | None = None,
                 sky=None, scale_arcsec_px: float | None = None):
        self.mount, self.locate, self.p = mount, locate, params
        self.view = view
        self.sky = sky                       # altaz(target, t_wall) -> (az, alt), or None
        self.scale = scale_arcsec_px         # measured plate scale, ″/px, or None
        self.target = "saturn"
        self.save_dir = Path(save_dir) if save_dir else None
        self.cal: dict | None = None
        self.state = {"state": "idle", "phase": "", "message": ""}
        self.track_info: dict = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._load_latest()
        self.lock = self._read_json("lock.json")
        self.prev_position = self._read_json("position.json")   # from before a restart
        self._rate_hist: list = []
        if self.save_dir is not None:
            threading.Thread(target=self._record_position, daemon=True,
                             name="guide-position").start()

    # -- requests -----------------------------------------------------------------

    def calibrate(self) -> dict:
        """Start a calibration in the background; poll `status()`.

        Raises:
            GuideError: busy, or an axis's last motion was − (finish centring with a
                + move: → and ▲ on the page).
        """
        wrong = [a for a in AXES if self.mount.last_dir.get(a, 0) < 0]
        if wrong:
            raise GuideError("finish centring with a + move on " + " and ".join(wrong)
                             + " (▶ for az, ▲ for alt), so the gear slack is taken up in +")
        self._start("calibrating", self._calibrate)
        return self.status()

    def track(self, mode: str = "closed", target: str | None = None) -> dict:
        """Start tracking.

        Modes: "closed" (hold the target on its pixel; with a sky model, the feed-forward
        rates and image model come from the sky, see "Sky model"), "open" (the
        calibration's rates only) and "sky" (open loop at the sky model's rates for
        `target`, recomputed every second; locates only to log the drift).

        Raises:
            ValueError: unknown mode or target.
            GuideError: busy; no calibration (closed, open); no sky model (sky).
        """
        if mode not in ("closed", "open", "sky"):
            raise ValueError("mode must be 'closed', 'open' or 'sky'")
        if target:
            self._check_target(target)
            self.target = target
        if mode == "sky":
            if self.sky is None:
                raise GuideError("no sky model: put the site in data/site.json on the hub")
            self._start("tracking", self._track_sky)
        else:
            if self.cal is None:
                raise GuideError("calibrate first")
            self._start("tracking", lambda: self._track(mode))
        return self.status()

    def reacquire(self, target: str | None = None) -> dict:
        """Find the lock's target again, or another `target` (a planet or catalog star
        name), from the last lock and the sky model; then track it (see "Lock,
        re-acquire and find").

        Raises:
            ValueError: unknown target.
            GuideError: busy, no sky model, no lock, no calibration, or the lock's
                encoder zero can't be related to the current one.
        """
        if self.sky is None:
            raise GuideError("no sky model: put the site in data/site.json on the hub")
        if self.cal is None:
            raise GuideError("calibrate first (closed loop needs the image directions)")
        if not self.lock:
            raise GuideError("no lock yet: track a target in closed loop first")
        self._lock_in_frame()                    # raises if it can't be translated
        if target:
            self._check_target(target)
        self._start("reacquiring", lambda: self._reacquire(target))
        return self.status()

    def _check_target(self, name: str) -> None:
        try:
            self.sky(name, time.time())
        except Exception as e:
            raise ValueError(f"unknown target {name!r}: {e}")

    def stop(self) -> dict:
        """Stop calibration or tracking (the axes stop)."""
        self._stop.set()
        self.mount.track_end("stopped from the page")
        t = self._thread
        if t is not None:
            t.join(timeout=5)
        return self.status()

    def status(self) -> dict:
        """State, the current calibration's summary, and tracking details, as JSON."""
        cal = None
        if self.cal:
            c = self.cal
            cal = {k: c[k] for k in ("scale_arcsec_px", "roll_deg", "parity", "axis_angle_deg",
                                     "alt_estimate_deg", "dec_estimate_deg", "drift_arcsec_s",
                                     "rates_dps", "rates_sidereal", "time")}
            cal["age_s"] = round(time.time() - c["time"])
        lock = None
        if self.lock:
            lock = {"target": self.lock.get("target"), "age_s": round(time.time() - self.lock["t"]),
                    "same_zero": self.lock.get("frame") == self.mount.frame_id}
        return {**self.state, "calibration": cal, "tracking": dict(self.track_info),
                "target": self.target, "sky": self.sky is not None, "lock": lock}

    # -- worker plumbing ------------------------------------------------------------

    def spiral(self, step_deg: float = 1.0, speed_dps: float = 0.3,
               max_radius_deg: float = 4.0) -> dict:
        """Start a spiral search around the current pointing (see "Spiral search").

        Raises:
            ValueError: a value outside SPIRAL_LIMITS, or max radius below one step.
            GuideError: busy.
        """
        vals = {"step_deg": float(step_deg), "speed_dps": float(speed_dps),
                "max_radius_deg": float(max_radius_deg)}
        for k, (lo, hi) in SPIRAL_LIMITS.items():
            if not lo <= vals[k] <= hi:
                raise ValueError(f"{k} must be {lo:g}–{hi:g}")
        if vals["max_radius_deg"] < vals["step_deg"]:
            raise ValueError("max radius must be at least one step")
        self._start("searching", lambda: self._spiral(**vals), raw_view=False)
        return self.status()

    def _start(self, state: str, fn: Callable[[], None], raw_view: bool = True) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise GuideError(f"already {self.state['state']}: stop it first")
            self._stop.clear()
            self.state = {"state": state, "phase": "", "message": ""}
            self.track_info = {}
            self._thread = threading.Thread(target=self._run, args=(state, fn, raw_view),
                                            daemon=True, name=f"guide-{state}")
            self._thread.start()

    def _run(self, state: str, fn: Callable[[], None], raw_view: bool = True) -> None:
        old_view = None
        try:
            if self.view is not None and raw_view:
                old_view = self.view[0]()
                if old_view != "raw":
                    self.view[1]("raw")
            fn()
            if self.state["state"] == state:
                self.state = {**self.state, "state": "done" if state == "calibrating"
                              else "stopped", "phase": ""}
        except Exception as e:
            if self._stop.is_set():                  # stop() ended it: not a failure
                self.state = {**self.state, "state": "stopped", "phase": "",
                              "message": "stopped from the page"}
                return
            log.error("guide %s failed: %s", state, e)
            if state == "calibrating":
                self._save_failed(str(e))
            self.state = {**self.state, "state": "failed", "phase": "",
                          "message": f"{type(e).__name__}: {e}" if not isinstance(
                              e, (GuideError, ControllerError)) else str(e)}
        finally:
            self.mount.track_end(f"{state} finished")
            if old_view is not None and old_view != "raw":
                try:
                    self.view[1](old_view)
                except Exception as e:           # logged; the view is only display
                    log.error("guide: could not restore the %s view: %s", old_view, e)

    def _phase(self, phase: str) -> None:
        self.state = {**self.state, "phase": phase}

    def _fix(self) -> dict | None:
        """One locate: {"t" (camera s), "x", "y", "w", "h"} or None if not found."""
        try:
            f = self.locate()
        except TimeoutError:
            return None
        if not f.get("found"):
            return None
        fr = f.get("frame", {})
        t = (fr["start_ns"] + fr.get("exposure_us", 0) * 500) / 1e9
        return {"t": t, "x": float(f["x"]), "y": float(f["y"]), "flux": f.get("flux"),
                "exposure_us": fr.get("exposure_us"), "gain": fr.get("gain"),
                "w": fr.get("sensor_w"), "h": fr.get("sensor_h")}

    def _near_edge(self, fx: dict) -> bool:
        e = self.p.edge_px
        if not fx["w"] or not fx["h"]:
            return False
        return fx["x"] < e or fx["y"] < e or fx["x"] > fx["w"] - e or fx["y"] > fx["h"] - e

    # -- gear slack ---------------------------------------------------------------------

    def _take_up(self, axis: str, direction: int, drift: list[float]) -> dict:
        """Run `axis` alone in `direction` until the image really moves; leave it running.

        The other axis is stopped. While the gears take up slack the image doesn't move
        (apart from the drift), so the target stays in view. Ends once the image has
        moved `takeup_px` beyond the drift's prediction; the axis keeps running at
        `takeup_dps` (the caller sets the next rate, in the same direction).

        Returns {"axis", "direction", "slack_deg" (encoder travel until the image moved;
        an upper bound on the slack, since it includes takeup_px of real motion), "px"}.

        Raises:
            GuideError: the target was lost, or `takeup_max_deg` of travel didn't move
                the image (slack larger than that, or the located object isn't the
                target).
        """
        p = self.p
        self._phase(f"{axis} slack take-up")
        ref = self._fix()
        if ref is None:
            raise GuideError(f"lost the target before the {axis} take-up")
        e0 = self.mount.pos.degrees[axis]
        self.mount.track_rates({b: (direction * p.takeup_dps if b == axis else 0.0)
                                for b in AXES})
        while True:
            if self._stop.is_set():
                raise GuideError("stopped")
            if not self.mount.track_active():
                raise GuideError("the mount ended it: " + self.mount.track_state.get("message", ""))
            fx = self._fix()
            if fx is None:
                raise GuideError(f"lost the target during the {axis} take-up")
            dt = fx["t"] - ref["t"]
            moved = math.hypot(fx["x"] - ref["x"] - drift[0] * dt,
                               fx["y"] - ref["y"] - drift[1] * dt)
            travel = abs(self.mount.pos.degrees[axis] - e0)
            if moved >= p.takeup_px:
                log.info("guide: %s take-up in %+d after %.4f° of encoder travel", axis,
                         direction, travel)
                return {"axis": axis, "direction": direction, "slack_deg": travel,
                        "px": moved}
            if travel > p.takeup_max_deg:
                raise GuideError(f"{axis} moved {travel:.2f}° without moving the image: slack "
                                 "larger than that, or the located object isn't the target")

    # -- calibration ------------------------------------------------------------------

    def _measure(self, name: str, rates: dict, duration: float, skip: float) -> dict:
        """Run `rates`, then collect fixes and encoder samples for `duration` s."""
        self._phase(name)
        self.mount.track_rates(rates)
        t0 = time.monotonic()
        fixes, enc = [], []
        # At least `duration`, then on until min_points fixes (at most 3× as long).
        while (time.monotonic() < t0 + skip + duration
               or (len(fixes) < self.p.min_points
                   and time.monotonic() < t0 + skip + 3 * duration)):
            if self._stop.is_set():
                raise GuideError("calibration stopped")
            if not self.mount.track_active():
                raise GuideError("the mount ended the calibration: "
                                 + self.mount.track_state.get("message", ""))
            fx = self._fix()
            if time.monotonic() < t0 + skip:
                continue
            if fx is None:
                raise GuideError(f"lost the target during {name}: re-centre it and "
                                 "calibrate again (check focus, exposure and gain)")
            fixes.append(fx)
            pos = self.mount.pos
            if pos is not None:
                enc.append((self.mount.pos_t, dict(pos.degrees)))
            if self._near_edge(fx):
                log.info("calibration %s: target near the edge, ending the phase early", name)
                break
        if len(fixes) < self.p.min_points:
            raise GuideError(f"only {len(fixes)} fixes during {name} (need "
                             f"{self.p.min_points}); is the target near the edge, or "
                             "locate slow? Re-centre and try again")
        ts = [f["t"] for f in fixes]
        vx, _ = _fit_line(ts, [f["x"] for f in fixes])
        vy, _ = _fit_line(ts, [f["y"] for f in fixes])
        speeds = {}
        uniq = {t: d for t, d in enc}
        for a in AXES:
            commanded = rates.get(a, 0.0)
            if len(uniq) >= 3:
                speeds[a], _ = _fit_line(list(uniq), [d[a] for d in uniq.values()])
            else:
                speeds[a] = commanded
        return {"velocity": [vx, vy], "axis_dps": speeds, "commanded": dict(rates),
                "fixes": fixes}

    def _calibrate(self) -> None:
        p = self.p
        self._phase("finding the target")
        if self._fix() is None:
            raise GuideError("no target found: centre it, check focus, exposure and gain")
        self.mount.track_start("calibration")
        self._partial = {}
        drift = self._measure("drift", {a: 0.0 for a in AXES}, p.drift_s, 0.3)
        self._partial["drift"] = drift
        runs, takeups = {}, {}
        for a in AXES:
            takeups[a] = self._take_up(a, 1, drift["velocity"])
            self._partial[f"{a} take-up"] = takeups[a]
            rates = {b: (p.run_dps if b == a else 0.0) for b in AXES}
            runs[a] = self._measure(f"{a} run", rates, p.run_s, p.spin_up_s)
            self._partial[f"{a} run"] = runs[a]
            self.mount.track_rates({b: 0.0 for b in AXES})
        self.mount.track_rates({a: 0.0 for a in AXES})
        d = drift["velocity"]
        cols = {}
        for a in AXES:
            v, s = runs[a]["velocity"], runs[a]["axis_dps"][a]
            if abs(s) < 0.2 * p.run_dps:
                raise GuideError(f"{a} hardly moved during its run ({s:.5f} °/s by the "
                                 "encoders)")
            cols[a] = [(v[0] - d[0]) / s, (v[1] - d[1]) / s]
        J = [[cols["az"][0], cols["alt"][0]], [cols["az"][1], cols["alt"][1]]]
        for a in AXES:                       # did the run move the image at all?
            px_s = math.hypot(*cols[a]) * p.run_dps
            if px_s < p.min_axis_px_s:
                raise GuideError(f"the {a} run moved the image only {px_s:.1f} px/s (need "
                                 f"{p.min_axis_px_s:g}): is the located object the target?")
        summary = calibration_summary(J, d)
        lo, hi = p.axis_angle_range
        if not lo <= summary["axis_angle_deg"] <= hi:
            raise GuideError(f"the axes move the image {summary['axis_angle_deg']:.0f}° apart "
                             f"(expected {lo:g}–{hi:g}°): calibration rejected; re-centre and "
                             "try again")
        self.cal = {"time": time.time(), "J": J, "drift_px_s": d, **summary,
                    "slack_deg": {a: takeups[a]["slack_deg"] for a in AXES},
                    "params": asdict(p), "phases": {"drift": drift, **runs}}
        self._save_cal()
        r = summary["rates_sidereal"]
        self.state = {**self.state, "message": (
            f"scale {summary['scale_arcsec_px']:.3f}″/px, roll {summary['roll_deg']:.1f}°, "
            f"tracking az {r['az']:+.2f}×, alt {r['alt']:+.2f}× sidereal")}
        log.info("guide calibration: %s", {k: v for k, v in summary.items()})

    def _save_cal(self) -> None:
        if self.save_dir is None:
            return
        self.save_dir.mkdir(parents=True, exist_ok=True)
        name = time.strftime("guide_cal_%Y%m%d_%H%M%S.json", time.localtime(self.cal["time"]))
        (self.save_dir / name).write_text(json.dumps(self.cal, indent=1))

    def _save_failed(self, why: str) -> None:
        """Save a failed calibration's phases so far (data/guide/guide_failed_cal_*.json)."""
        if self.save_dir is None:
            return
        try:
            self.save_dir.mkdir(parents=True, exist_ok=True)
            name = time.strftime("guide_failed_cal_%Y%m%d_%H%M%S.json")
            (self.save_dir / name).write_text(json.dumps(
                {"time": time.time(), "error": why, "params": asdict(self.p),
                 "phases": getattr(self, "_partial", {})}, indent=1))
        except Exception as e:                     # diagnostics only
            log.error("guide: could not save the failed calibration: %s", e)

    def _load_latest(self) -> None:
        if self.save_dir is None or not self.save_dir.is_dir():
            return
        for path in sorted(self.save_dir.glob("guide_cal_*.json"), reverse=True):
            try:
                c = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if time.time() - c.get("time", 0) < MAX_CAL_AGE_S:
                self.cal = c
                log.info("guide: loaded calibration %s", path.name)
            return

    # -- spiral search ------------------------------------------------------------------

    def _spiral(self, step_deg: float, speed_dps: float, max_radius_deg: float,
                detect: Callable | None = None, return_to_start: bool = True):
        """Square spiral out from the start (see "Spiral search").

        With `detect(fix) -> bool`, locates continuously and stops on the first fix it
        accepts, returning that fix (None if the spiral ran out). Without it, the person
        stops it with ■. A spiral that runs out goes back to the start if
        `return_to_start`.
        """
        m = self.mount
        m.track_start("spiral search", max_dps=speed_dps)
        start = dict(m.pos.degrees)
        off = {a: 0.0 for a in AXES}
        dirs = (("az", 1), ("alt", 1), ("az", -1), ("alt", -1))
        i = 0
        while True:
            axis, sign = dirs[i % 4]
            length = step_deg * (i // 2 + 1)
            if abs(off[axis] + sign * length) > max_radius_deg + 1e-9:
                break
            i += 1
            self._phase(f"leg {i}: {axis} {'+' if sign > 0 else '−'}{length:g}°, "
                        f"now {off['az']:+.2f}°/{off['alt']:+.2f}° from the start")
            target = m.pos.degrees[axis] + sign * length
            m.track_rates({axis: sign * speed_dps, ("alt" if axis == "az" else "az"): 0.0})
            while (target - m.pos.degrees[axis]) * sign > speed_dps * 0.15:
                if self._stop.is_set():
                    return None
                if not m.track_active():          # ■: stay here
                    self.state = {**self.state, "message": "stopped where you pressed ■ "
                                  f"({off['az']:+.1f}° az, {off['alt']:+.1f}° alt from the "
                                  "start, roughly)"}
                    return None
                if detect is not None:
                    fx = self._fix()
                    if detect(fx):
                        m.track_end("spiral: target found")
                        return fx
                else:
                    time.sleep(0.05)
            m.track_rates({axis: 0.0})
            off[axis] += sign * length
        m.track_end("spiral finished")
        if return_to_start:
            self._phase("not found: returning to the start")
            m.goto(start["az"], start["alt"])
            while m.goto_state.get("state") == "running":
                if self._stop.is_set():
                    return None
                time.sleep(0.2)
            self.state = {**self.state, "message": "spiral finished without a stop; back at "
                          "the start (" + m.goto_state.get("state", "?") + ")"}
        return None

    # -- sky model, lock, position record ------------------------------------------------

    def _sky_rates(self, target: str, t_wall: float) -> dict:
        """The target's az/alt rates (deg/s) from the sky model, central difference."""
        h = self.p.sky_rate_dt_s
        (az0, al0), (az1, al1) = self.sky(target, t_wall - h), self.sky(target, t_wall + h)
        return {"az": ((az1 - az0 + 180) % 360 - 180) / (2 * h), "alt": (al1 - al0) / (2 * h)}

    def _model_J(self, alt_deg: float):
        """Image px per encoder degree from the plate scale, the calibration's image
        directions, and cos(altitude) for azimuth; None without a scale or calibration."""
        if not (self.scale and self.cal):
            return None
        Jc = self.cal["J"]
        s = 3600.0 / self.scale
        a_az = math.atan2(Jc[1][0], Jc[0][0])
        a_alt = math.atan2(Jc[1][1], Jc[0][1])
        k = s * math.cos(math.radians(alt_deg))
        return [[k * math.cos(a_az), s * math.cos(a_alt)], [k * math.sin(a_az), s * math.sin(a_alt)]]

    def _read_json(self, name: str):
        if self.save_dir is None:
            return None
        try:
            return json.loads((self.save_dir / name).read_text())
        except (OSError, ValueError):
            return None

    def _write_json(self, name: str, obj) -> None:
        if self.save_dir is None:
            return
        self.save_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.save_dir / (name + ".tmp")
        tmp.write_text(json.dumps(obj))
        tmp.replace(self.save_dir / name)

    def _record_position(self) -> None:
        """Write the encoder position and zero id each second (position.json), so a lock
        survives a hub restart (the Uno reset re-zeroes the encoders at the mount's
        resting place; module notes "Lock and re-acquire")."""
        while True:
            pos = self.mount.pos
            if pos is not None and self.mount.frame_id:
                try:
                    self._write_json("position.json", {"t": time.time(), "frame": self.mount.frame_id,
                                                       "deg": dict(pos.degrees)})
                except OSError as e:
                    log.error("guide: position record failed: %s", e)
            time.sleep(1.0)

    def _lock_in_frame(self) -> dict:
        """The lock's encoder position in the current encoder zero.

        Same zero: as stored. After a re-zero (hub restart): the lock minus the last
        recorded position in the lock's zero (where the mount stopped, which became the
        new zero). Raises GuideError if neither applies.
        """
        lk = self.lock
        if lk["frame"] == self.mount.frame_id:
            return dict(lk["deg"])
        pp = self.prev_position
        if pp and pp.get("frame") == lk["frame"]:
            return {a: lk["deg"][a] - pp["deg"][a] for a in AXES}
        raise GuideError("the encoders were re-zeroed since the lock and the last position "
                         "in that zero is unknown: find and track the target by hand once")

    def _note_holding(self, fx: dict, err_px: float, rates: dict, integ: dict) -> None:
        """While closed loop holds: update the lock, and log achieved vs sky rates."""
        now = time.time()
        pos = self.mount.pos
        if pos is None:
            return
        self._rate_hist.append((now, pos.degrees["az"], pos.degrees["alt"], err_px,
                                fx["x"], fx["y"]))
        self._rate_hist = [h for h in self._rate_hist if h[0] > now - 2 * self.p.rate_log_s]
        if err_px <= self.p.lock_max_err_px and (not self.lock or now - self.lock["t"] > 2):
            sky = self.sky(self.target, now) if self.sky else None
            self.lock = {"t": now, "frame": self.mount.frame_id, "deg": dict(pos.degrees),
                         "target": self.target, "sky": sky, "x": fx["x"], "y": fx["y"],
                         "flux": fx.get("flux"), "exposure_us": fx.get("exposure_us"),
                         "gain": fx.get("gain"), "w": fx.get("w"), "h": fx.get("h")}
            self._write_json("lock.json", self.lock)
        hist = [h for h in self._rate_hist if h[0] > now - self.p.rate_log_s]
        if (self.save_dir is not None and len(hist) >= 10
                and hist[-1][0] - hist[0][0] > 0.8 * self.p.rate_log_s
                and now - getattr(self, "_rate_logged", 0) >= self.p.rate_log_s):
            self._rate_logged = now
            ts = [h[0] for h in hist]
            enc = {a: _fit_line(ts, [h[i] for h in hist])[0] for i, a in ((1, "az"), (2, "alt"))}
            rec = {"t": now, "target": self.target, "deg": dict(pos.degrees),
                   "enc_rates_dps": enc, "err_rms_px": math.sqrt(sum(h[3] ** 2 for h in hist) / len(hist)),
                   "x_mean": sum(h[4] for h in hist) / len(hist), "y_mean": sum(h[5] for h in hist) / len(hist),
                   "commanded_dps": rates, "integral_dps": integ,
                   "cal_time": self.cal.get("time") if self.cal else None,
                   "counts_per_degree": dict(self.mount.mc.cpd) if self.mount.mc else None}
            if self.sky:
                mid = (ts[0] + ts[-1]) / 2
                sky = self._sky_rates(self.target, mid)
                rec["sky_rates_dps"] = sky
                rec["sky_altaz"] = self.sky(self.target, mid)
                rec["enc_over_sky"] = {a: enc[a] / sky[a] if abs(sky[a]) > 1e-6 else None for a in AXES}
            with open(self.save_dir / "rates_log.jsonl", "a") as f:
                f.write(json.dumps(rec) + "\n")

    # -- re-acquire ----------------------------------------------------------------------

    @staticmethod
    def _rate(d: dict) -> float | None:
        """Flux per (exposure µs × gain): brightness independent of camera settings."""
        if d.get("flux") is None or not d.get("exposure_us") or not d.get("gain"):
            return None
        return d["flux"] / (d["exposure_us"] * d["gain"])

    def _is_target(self, fx: dict | None, frac: float | None = None) -> bool:
        """Is this fix the locked target? At least `reacq_flux_frac` of the lock's
        brightness, compared per exposure and gain (the camera settings may differ,
        e.g. after a hub restart resets them); raw flux if either lacks settings."""
        if fx is None:
            return False
        frac = self.p.reacq_flux_frac if frac is None else frac
        lk = self.lock or {}
        ref, now = self._rate(lk), self._rate(fx)
        if ref is not None and now is not None:
            return now >= frac * ref
        ref = lk.get("flux")
        return ref is None or (fx.get("flux") or 0) >= frac * ref

    def _predict(self, target: str, t_wall: float) -> dict:
        """Encoder degrees that put `target` at the field's centre at `t_wall`: the lock
        (in the current encoder zero) + the sky's motion from the lock's target then to
        `target` now (a one-target alignment: offset = encoder − sky, assumed constant
        across the sky) + the move from the lock's pixel to the centre (image model)."""
        lk = self.lock
        base = self._lock_in_frame()
        (az0, al0), (az1, al1) = lk["sky"], self.sky(target, t_wall)
        pred = {"az": base["az"] + ((az1 - az0 + 180) % 360 - 180), "alt": base["alt"] + (al1 - al0)}
        J = self._model_J(al1) or (self.cal or {}).get("J")
        w, h = lk.get("w") or 2592, lk.get("h") or 1944
        if J and lk.get("x") is not None:
            Ji = _inv2(J)
            cx, cy = (w - 1) / 2 - lk["x"], (h - 1) / 2 - lk["y"]     # image move wanted
            for i, a in enumerate(AXES):
                pred[a] += Ji[i][0] * cx + Ji[i][1] * cy
        return pred

    def _reacquire(self, target: str | None = None) -> None:
        """Predict where the target is (`_predict`), goto, search, track."""
        p, lk = self.p, self.lock
        tgt = target or lk["target"]
        other = tgt.lower() != str(lk["target"]).lower()
        pred = self._predict(tgt, time.time() + 8.0)    # a typical goto's duration
        self.target = tgt
        self.track_info = {"predicted_deg": pred, "lock_age_s": round(time.time() - lk["t"])}
        self._phase(f"goto {tgt}'s predicted position (lock: {lk['target']}, "
                    f"{time.time() - lk['t']:.0f} s old)")
        self.mount.goto(pred["az"], pred["alt"])
        while self.mount.goto_state.get("state") == "running":
            if self._stop.is_set():
                return
            time.sleep(0.2)
        if self.mount.goto_state.get("state") != "done":
            raise GuideError("goto: " + str(self.mount.goto_state.get("message")))
        self._phase("looking")
        fx = self._fix()
        found_by = "goto"
        frac = p.find_flux_frac if other else None
        detect = lambda f: self._is_target(f, frac)            # noqa: E731
        if not detect(fx):
            step, speed, radius = ((p.find_step_deg, p.find_speed_dps, p.find_radius_deg) if other
                                   else (p.reacq_step_deg, p.reacq_speed_dps, p.reacq_radius_deg))
            fx = self._spiral(step, speed, radius, detect=detect, return_to_start=False)
            found_by = "spiral"
            if fx is None:
                raise GuideError("not found within the search radius")
        self.track_info = {**self.track_info, "found_by": found_by,
                           "found_at": [round(fx["x"]), round(fx["y"])]}
        log.info("guide: re-acquired %s by %s at (%.0f, %.0f)", self.target, found_by, fx["x"], fx["y"])
        with open(self.save_dir / "reacquire_log.jsonl", "a") if self.save_dir else open("/dev/null", "w") as f:
            f.write(json.dumps({"t": time.time(), "target": self.target, "lock_age_s": time.time() - lk["t"],
                                "predicted_deg": pred, "found_by": found_by, "found_at": [fx["x"], fx["y"]],
                                "deg_found": dict(self.mount.pos.degrees)}) + "\n")
        self.state = {**self.state, "state": "tracking"}
        self._track("closed")

    # -- open loop on the sky model ----------------------------------------------------

    def _track_sky(self) -> None:
        """Open loop at the sky model's rates; locate only to log how far the image drifts."""
        p = self.p
        target = self.target
        r = self._sky_rates(target, time.time())
        self.mount.track_start("tracking (sky)")
        for a in AXES:                         # slack: only if the axis last moved the other way
            d = 1 if r[a] > 0 else -1
            if self.mount.last_dir.get(a, 0) != d and abs(r[a]) >= p.bidir_below_dps and self.cal:
                J = self._model_J(self.sky(target, time.time())[1]) or self.cal["J"]
                drift = [-(J[0][0] * r["az"] + J[0][1] * r["alt"]), -(J[1][0] * r["az"] + J[1][1] * r["alt"])]
                self._take_up(a, d, drift)
                self.mount.track_rates({a: 0.0})
        self._phase("open loop (sky)")
        first, fixes = None, []
        logf = open(self.save_dir / time.strftime("guide_sky_%Y%m%d_%H%M%S.csv"), "w") if self.save_dir else None
        if logf:
            logf.write("t_wall,x_px,y_px,rate_az_dps,rate_alt_dps,enc_az,enc_alt\n")
        t_start = time.time()
        try:
            while not self._stop.is_set():
                if not self.mount.track_active():
                    raise GuideError("tracking ended: " + self.mount.track_state.get("message", ""))
                r = self._sky_rates(target, time.time())
                self.mount.track_rates(r)
                fx = self._fix()
                pos = self.mount.pos
                if fx is not None:
                    first = first or fx
                    fixes.append((time.time(), fx["x"], fx["y"]))
                    fixes = [f for f in fixes if f[0] > time.time() - 120]
                    info = {"mode": "sky", "rates_dps": {a: float(v) for a, v in r.items()},
                            "target_name": target,
                            "offset_px": [round(fx["x"] - first["x"], 1), round(fx["y"] - first["y"], 1)],
                            "elapsed_s": round(time.time() - t_start)}
                    if len(fixes) >= 5 and fixes[-1][0] - fixes[0][0] > 5:
                        ts = [f[0] for f in fixes]
                        vx, vy = _fit_line(ts, [f[1] for f in fixes])[0], _fit_line(ts, [f[2] for f in fixes])[0]
                        info["drift_px_s"] = [round(vx, 2), round(vy, 2)]
                    self.track_info = info
                    if logf and pos is not None:
                        logf.write(f"{time.time():.3f},{fx['x']:.2f},{fx['y']:.2f},{r['az']:.7f},{r['alt']:.7f},"
                                   f"{pos.degrees['az']:.5f},{pos.degrees['alt']:.5f}\n")
                        logf.flush()
                else:
                    self.track_info = {**self.track_info, "note": "target not in view (still running)"}
                self._stop.wait(max(0.0, p.open_loop_poll_s - 0.5))
        finally:
            if logf:
                logf.close()
            if self.save_dir and fixes:
                with open(self.save_dir / "openloop_runs.jsonl", "a") as f:
                    f.write(json.dumps({"t_start": t_start, "t_end": time.time(), "target": target,
                                        "last_info": self.track_info}) + "\n")

    # -- tracking ----------------------------------------------------------------------

    def _track(self, mode: str) -> None:
        p, cal = self.p, self.cal
        use_sky = self.sky is not None and mode == "closed"
        r = self._sky_rates(self.target, time.time()) if use_sky else dict(cal["rates_dps"])
        Jm = self._model_J(self.sky(self.target, time.time())[1]) if use_sky else None
        bidir = {a: abs(r[a]) < p.bidir_below_dps for a in AXES}
        self.mount.track_start("tracking")
        self.track_info = {"mode": mode, "base_dps": r, "rates_dps": r}
        # Take up each one-direction axis's slack in its tracking direction first, so
        # tracking moves the image from its first moment (module notes).
        Jt = Jm or cal["J"]
        drift0 = ([-(Jt[0][0] * r["az"] + Jt[0][1] * r["alt"]), -(Jt[1][0] * r["az"] + Jt[1][1] * r["alt"])]
                  if use_sky else cal["drift_px_s"])
        for a in AXES:
            d = 1 if r[a] > 0 else -1
            # Skip the take-up if the axis already moves this way (e.g. after open loop).
            if not bidir[a] and self.mount.last_dir.get(a, 0) != d:
                self._take_up(a, d, drift0)
                self.mount.track_rates({a: 0.0})
        if mode == "open":
            self._phase("open loop")
            while not self._stop.is_set():
                if not self.mount.track_active():
                    raise GuideError("tracking ended: " + self.mount.track_state.get("message", ""))
                self.mount.track_rates(r)
                self._stop.wait(p.open_loop_poll_s)
            return

        Ji = _inv2(Jt)
        deg_per_px = (self.scale if Jm else cal["scale_arcsec_px"]) / 3600
        scale_as = self.scale if Jm else cal["scale_arcsec_px"]
        t_sky = time.time()
        integ = {a: 0.0 for a in AXES}
        # Each axis's mode was fixed above, from the calibrated rate (notes).
        held_zero = {a: 0.0 for a in AXES}
        target = last_good = None
        t_prev = None
        lost_since = None
        retarget = True
        errs: list[float] = []
        logf, writer = self._open_log()
        drift_speed = math.hypot(*drift0)
        try:
            self.mount.track_rates(r)
            self._phase("acquiring")
            while not self._stop.is_set():
                if not self.mount.track_active():
                    raise GuideError("tracking ended: " + self.mount.track_state.get("message", ""))
                fx = self._fix()
                now = time.monotonic()
                if use_sky and time.time() - t_sky > 5:      # follow the sky's rate change
                    t_sky = time.time()
                    r = self._sky_rates(self.target, t_sky)
                    if Jm:
                        Ji = _inv2(self._model_J(self.sky(self.target, t_sky)[1]))
                base = {a: r[a] + integ[a] for a in AXES}
                if self.mount.manual_active() or self.mount.manual_since() < p.retarget_after_s:
                    retarget = True                  # a nudge: re-centre on release
                    self.mount.track_rates(base)
                    self._phase("manual nudge")
                    continue
                ok = fx is not None
                if ok and last_good is not None:
                    allowed = p.jump_px + drift_speed * 2 * max(0.0, fx["t"] - last_good["t"])
                    ok = math.hypot(fx["x"] - last_good["x"], fx["y"] - last_good["y"]) <= allowed
                if not ok:
                    lost_since = lost_since or now
                    lost_s = now - lost_since
                    self.mount.track_rates(base)
                    self._phase(f"target lost {lost_s:.0f} s: open loop")
                    self.track_info = {**self.track_info, "lost_s": round(lost_s, 1),
                                       "rates_dps": base}
                    if lost_s > p.lost_stop_s:
                        raise GuideError(f"target lost for {lost_s:.0f} s: tracking stopped")
                    continue
                lost_since = None
                if retarget or target is None:
                    target, retarget, errs = (fx["x"], fx["y"]), False, []
                last_good = fx
                ex, ey = fx["x"] - target[0], fx["y"] - target[1]
                # Mount correction that moves the image by −e: Δm = −J⁻¹·e (degrees).
                dm = {a: -(Ji[i][0] * ex + Ji[i][1] * ey) for i, a in enumerate(AXES)}
                dt = min(5.0, fx["t"] - t_prev) if t_prev is not None else 0.0
                t_prev = fx["t"]
                rates = {}
                for a in AXES:
                    if bidir[a] and abs(dm[a]) < p.deadband_px * deg_per_px:
                        corr = 0.0
                    else:
                        corr = max(-p.max_correction_dps,
                                   min(p.max_correction_dps, p.gain_per_s * dm[a]))
                        lo, hi = -p.max_integral_dps, p.max_integral_dps
                        if not bidir[a]:             # the base rate keeps r's sign
                            if r[a] > 0:
                                lo = max(lo, -r[a])
                            else:
                                hi = min(hi, -r[a])
                        integ[a] = max(lo, min(hi, integ[a] + p.integral_per_s * dm[a] * dt))
                    v = r[a] + integ[a] + corr
                    if not bidir[a] and v * r[a] < 0:    # one direction per axis: no reversal
                        v = 0.0
                    rates[a] = v
                    if not bidir[a] and v == 0.0:
                        held_zero[a] = held_zero[a] or now
                    else:
                        held_zero[a] = 0.0
                notes = [f"{a} is held at 0 by the one-direction rule: the target's {a} rate "
                         "may have changed sign; recalibrate" for a in AXES
                         if held_zero[a] and now - held_zero[a] > 10]
                self.mount.track_rates(rates)
                err = math.hypot(ex, ey)
                errs = (errs + [err])[-20:]
                rms = math.sqrt(sum(e * e for e in errs) / len(errs))
                self._phase("holding")
                self.track_info = {
                    "mode": mode, "target": [round(v, 1) for v in target],
                    "error_px": [round(ex, 1), round(ey, 1)],
                    "error_arcsec": round(err * scale_as, 1),
                    "rms_arcsec": round(rms * scale_as, 1),
                    "base_dps": {a: r[a] + integ[a] for a in AXES}, "rates_dps": rates,
                    "feed_forward": "sky" if use_sky else "calibration",
                    "two_way": {a: bool(v) for a, v in bidir.items()}, "notes": notes, "lost_s": 0}
                self._note_holding(fx, err, rates, dict(integ))
                if writer:
                    pos = self.mount.pos
                    writer.writerow([f"{fx['t']:.3f}", f"{fx['x']:.2f}", f"{fx['y']:.2f}",
                                     f"{ex:.2f}", f"{ey:.2f}", f"{rates['az']:.6f}",
                                     f"{rates['alt']:.6f}", f"{integ['az']:.6f}",
                                     f"{integ['alt']:.6f}", f"{time.time():.3f}",
                                     f"{pos.degrees['az']:.5f}" if pos else "",
                                     f"{pos.degrees['alt']:.5f}" if pos else "",
                                     f"{r['az']:.7f}", f"{r['alt']:.7f}"])
                    logf.flush()
        finally:
            if logf:
                logf.close()

    def _open_log(self):
        """A CSV writer for this tracking run in save_dir, or (None, None)."""
        if self.save_dir is None:
            return None, None
        self.save_dir.mkdir(parents=True, exist_ok=True)
        f = open(self.save_dir / time.strftime("guide_track_%Y%m%d_%H%M%S.csv"), "w",
                 newline="")
        w = csv.writer(f)
        w.writerow(["t_camera_s", "x_px", "y_px", "err_x_px", "err_y_px", "rate_az_dps",
                    "rate_alt_dps", "integral_az_dps", "integral_alt_dps", "t_wall",
                    "enc_az_deg", "enc_alt_deg", "feedforward_az_dps", "feedforward_alt_dps"])
        return f, w


def make_guide(mount, locate: Callable[[], dict], view: tuple | None = None) -> Guide:
    """The hub's Guide: saves to the repo's data/guide/ (kept on the Pi by deploys);
    `view` is the server's (get, set) view pair (see `Guide`).

    The sky model needs the site in data/site.json ({"lat_deg", "lon_deg",
    "elevation_m"}; git-ignored, so the location never enters the repo) and the
    ephemeris in data/sky/. The plate scale comes from config/hardware_calibration.json
    (cameras.narrow.scale_arcsec_px). Either missing: the guide runs without that part.
    """
    root = Path(__file__).resolve().parents[3]
    sky = None
    try:
        site = json.loads((root / "data" / "site.json").read_text())
        from roboscope.sky.site import Site
        from roboscope.sky.sky import Sky
        model = Sky(Site(site["lat_deg"], site["lon_deg"], site.get("elevation_m", 0.0)),
                    data_dir=root / "data" / "sky")

        from roboscope.sky.catalog import StarCatalog
        from roboscope.sky.sky import BODIES
        catalog = StarCatalog.load(root / "data" / "sky")

        def sky(name: str, t_wall: float) -> tuple:
            """(az, alt) of a planet (BODIES) or a catalog star by name; KeyError if unknown."""
            when = datetime.fromtimestamp(t_wall, timezone.utc)
            if name.lower() in BODIES:
                a = model.body_altaz(name, when)
            else:
                a = catalog.altaz(catalog.by_name(name), model, when)
            return (float(a.az_deg), float(a.alt_deg))      # plain floats: status is JSON
    except FileNotFoundError:
        log.info("guide: no data/site.json, running without the sky model")
    except Exception as e:
        log.error("guide: sky model unavailable: %s", e)
        sky = None
    scale = None
    try:
        from roboscope.calibration import HardwareCalibration
        m = HardwareCalibration.load().get("cameras", "narrow", "scale_arcsec_px")
        scale = m.value if m.known else None
    except Exception as e:
        log.error("guide: plate scale unavailable: %s", e)
    return Guide(mount, locate, save_dir=root / "data" / "guide", view=view, sky=sky,
                 scale_arcsec_px=scale)
