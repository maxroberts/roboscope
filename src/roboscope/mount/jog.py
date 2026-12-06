"""The hub's mount service: hold-to-move steering for the telescope interface, and gotos.

Details:
    `MountJog` owns a `MotorController` (the Uno on the host Pi) for the camera hub
    (`roboscope.camera.server --mount DEVICE`). Three ways to move:
      - **Manual steering.** The browser sends `jog(axis, direction, speed)`
        repeatedly while a direction button is held (heartbeats, every ~0.2 s), and
        `stop()` on release, so a person can steer the telescope by eye from the live
        view.
      - **Goto** (`goto(az, alt)`, POST /api/mount/goto): a scripted, backlash-
        consistent move to target mount angles, run in a background thread by
        `goto.run_goto`. This is what `AlignmentSession` drives, through
        `align.HubMount` and `CameraClient.mount_goto`. See "Goto safety" below.
      - **Scripted rates** (`track_start`, `track_rates`, `track_end`): both axes at
        constant, script-set speeds until changed. `roboscope.mount.guide` uses them
        for camera calibration runs and tracking. See "Scripted rates" below.
    Positions are mount degrees from the controller's zero, not sky coordinates.

    Safety, as specified by the user for this manual tool (2026-11-26):
      - **Dead man's switch.** An axis whose last heartbeat is older than HOLD_S
        (0.6 s) is stopped by this module's loop, so a closed page, a dropped network or
        a lost "release" stops the mount within ~0.7 s plus coast. If the hub process
        itself dies, the firmware's 1 s watchdog stops it (this loop's POS polls are
        what feed that watchdog while moving).
      - **No soft limits.** On connect, both axes' soft limits are opened to
        ±UNLIMITED_COUNTS (effectively none). The user lifted the ±45° azimuth cable
        rule for this supervised tool (it still applies to unattended tests), and the
        altitude limit too: the firmware default (±190000 counts ≈ ±45°) counts from
        wherever the mount was at the Uno's last reset (every hub restart), so it
        didn't match anything physical and stopped a normal move (2026-11-26). The
        person steering is what keeps the tube off its hard stops.
      - **No Sun check.** The user chose none for this manual tool. Nothing here knows
        where the telescope points, so nothing here could check it anyway.
      - The firmware's own checks still apply: speed cap, links, uncommanded motion.

    Gotos take an optional per-axis `approach` direction (default + on both): the guide
    passes the target's tracking direction, so tracking starts with the gears engaged
    (the engagement policy, documentation/test_plan_drive_lag.md T7).

    Goto safety (the rules for scripted motion, .claude/CLAUDE.md):
      - **Travel window.** Gotos stay within `limit_deg` (config
        mount.test_motion_limit_deg, 10° since 2026-11-27) of an *anchor*: the position
        at the first goto after the hub connected, the encoders were calibrated, or the
        page jogged. So the person steering chooses where scripted motion happens, and
        a series of gotos can't wander off. A target, or its approach pre-point,
        farther than `limit_deg` − EDGE_MARGIN_DEG (1°) from the anchor is refused
        (ValueError). During the goto the firmware soft limits are set to anchor ±
        `limit_deg` as a second guard; the margin keeps the firmware's predictive
        limit stop (0.3 s ahead) from tripping at slew speed. Afterwards the limits are
        lifted again for manual steering.
      - **Manual commands win.** A jog, Stop or calibrate cancels a running goto: the
        axes are stopped and the goto thread sends nothing more (`GotoCancelled`).
      - **No Sun check here.** The hub doesn't know where the mount points in the sky;
        the caller that turns sky positions into mount angles checks the Sun
        (`AlignmentSession` does, with `Sky.is_safe`).
      - The firmware's own checks still apply, and a firmware event during a goto
        stops it and marks it failed.

    Scripted rates (calibration and tracking; the same rules as gotos where they apply):
      - **Travel window.** Started inside the window around the anchor (as for gotos;
        the current position if there is none), with firmware soft limits at anchor ±
        `limit_deg` while they run. The loop ends them once an axis is more than
        `limit_deg` − EDGE_MARGIN_DEG from the anchor. Each |rate| is capped at
        MAX_TRACK_DPS (0.05°/s, ~12× sidereal), or at a caller's higher cap up to
        MAX_SWEEP_DPS (1°/s; the spiral search).
      - **Manual nudges work on top.** A held page button overrides its axis; on
        release (the page's one-axis stop, or heartbeats ending) the axis returns to
        its scripted rate and the window re-anchors where the nudge ended. So the
        person can re-centre without ending tracking.
      - **Stop of both axes ends them** (the ■ button, Space/Esc, the page losing
        focus while a button is held), as do a goto, encoder calibration, a firmware
        stop event (limit, watchdog, uncommanded motion; not the notes) or the
        firmware stopping an axis. `track_state` (status "track") says why.
      - No Sun check here either; see roboscope.mount.guide for why tracking needs
        none.
    `last_dir` records the sign of each axis's last commanded motion (jog, goto
    approach, scripted rate); the guide's calibration uses it to check that the gear
    slack is taken up in +.

    Speeds are in degrees/s per axis, clamped to the firmware's cap (MAX_CPS counts/s
    ÷ counts per degree: Az ≈ 3.89°/s, Alt ≈ 2.84°/s with the 2026-11-24 calibration).
    The cap was raised from 1300 counts/s to 6500 on 2026-11-26 (the AudioStar
    handbox's speed 8, 1.5°/s; the page's presets are the handbox's speed ladder from
    the NG manual), then to 12000 on 2026-11-27 after a step-up test showed regulation
    holding there (documentation/mount_speed_limits.md). Coast after a stop at the cap
    is ~0.4-0.6°. It must match the firmware's MAX_CPS, or the firmware refuses the
    clamped speed.

    Connection: a background loop opens the port (which resets the Uno: positions
    re-zero, default limits return), then polls POS every POLL_S, waiting at most
    POLL_TIMEOUT_S (0.4 s) for each reply, so a lost reply is retried before the
    firmware's 1 s watchdog stops a moving axis; failed polls are logged (at most
    every 10 s, with a count). If the motor boards
    don't answer (mount off), the port stays open and the status says so; the firmware
    refuses motion until they do. If the port itself fails (Uno unplugged), it's closed
    and reopened every RETRY_S. Encoder LED calibration (`calibrate()`, CAL) is needed
    after every mount power-up; the status reports `calibrated`.

    Status reports the last 3 firmware events ("EVT ..." lines). `clear_events()` (the
    page's Clear messages, POST /api/mount/clear_events) hides those so far; it only
    changes what status shows, not the controller's own event list.

    Used by: roboscope.camera.server (the /api/mount endpoints) and
    roboscope.mount.guide (scripted rates). Tested with `SimulatedController`
    (tests/test_mount_jog.py, tests/test_mount_goto.py, tests/test_mount_guide.py).
"""

import dataclasses
import logging
import math
import threading
import time
from typing import Callable

from .controller import AXES, ControllerError, MotorController
from .goto import GotoCancelled, GotoParams, run_goto

log = logging.getLogger(__name__)

HOLD_S = 0.6                    # heartbeat age at which a held axis is stopped
POLL_S = 0.1                    # position poll (also feeds the firmware watchdog)
POLL_TIMEOUT_S = 0.4            # POS reply wait: well under the firmware's 1 s watchdog
RETRY_S = 5.0                   # reopen interval when the port has failed
MAX_CPS = 12000.0               # firmware MAX_CPS (firmware/mount_controller; was 6500)
UNLIMITED_COUNTS = 1_000_000_000      # ~236,000° or more: no soft limit (fits the int32)
DEFAULT_SPEED_DPS = 1.0         # the user asked for a default at the fast end (1°/s)
DEFAULT_LIMIT_DEG = 10.0        # goto travel window (config mount.test_motion_limit_deg)
EDGE_MARGIN_DEG = 1.0           # gotos stay this far inside the firmware limits
MAX_TRACK_DPS = 0.05            # scripted-rate cap: ~12× sidereal; tracking needs ≲ 2×
MAX_SWEEP_DPS = 1.0             # cap a caller may ask for instead (the spiral search)


class MountJog:
    """Hold-to-move steering, gotos (with a per-axis approach) and scripted rates on a
    MotorController (module notes).

    Args:
        open_controller: returns a connected MotorController; called by the loop (and
            again after a port failure). E.g. `lambda: MotorController.open(dev, cpd)`.
        hold_s, poll_s, retry_s: see the module constants.
        limit_deg: goto travel window around the anchor (see "Goto safety").
        goto_params: tuning for `goto.run_goto`.

    Thread safety: HTTP threads call jog/stop/calibrate/goto/status while the loop
    thread polls and a goto thread may be moving; `_lock` guards the jog and goto state
    and every motor command a goto sends, and MotorController serializes the serial
    traffic itself.
    """

    def __init__(self, open_controller: Callable[[], MotorController],
                 hold_s: float = HOLD_S, poll_s: float = POLL_S, retry_s: float = RETRY_S,
                 limit_deg: float = DEFAULT_LIMIT_DEG, goto_params: GotoParams = GotoParams()):
        self._open = open_controller
        self.hold_s, self.poll_s, self.retry_s = hold_s, poll_s, retry_s
        self.limit_deg, self.goto_params = limit_deg, goto_params
        self.anchor: dict | None = None       # goto window centre, mount degrees
        self.goto_state: dict = {"state": "idle"}
        self._goto_thread: threading.Thread | None = None
        self._goto_cancel = False
        self.mc: MotorController | None = None
        self.error = "connecting"
        self.pos = None                       # latest controller Position
        self.busy = ""                        # "calibrating" while CAL runs
        # clear_events(): (controller, number of its events cleared). Status shows only
        # events after that; a new controller (reconnect) shows all of its own.
        self._events_cleared: tuple[MotorController | None, int] = (None, 0)
        self._speed = {a: 0.0 for a in AXES}  # what we commanded, deg/s (0 = stopped)
        self._sent = {a: 0.0 for a in AXES}   # monotonic time of that command
        self._deadline = {a: 0.0 for a in AXES}
        self._held = {a: False for a in AXES}  # a page button is held on this axis
        self.last_dir = {a: 0 for a in AXES}  # sign of the last commanded motion (0: none)
        self.last_manual = 0.0                # monotonic time of the last jog heartbeat
        self.pos_t = 0.0                      # monotonic time `pos` was read
        # Identifies the encoders' current zero: changes whenever positions re-zero
        # (each connect resets the Uno; CAL zeroes them). Used by the guide's lock.
        self.frame_id = ""
        # Scripted rates (track_*): {"owner", "rates" (deg/s), "n_events"} while active.
        self._track: dict | None = None
        self.track_state: dict = {"state": "idle"}
        self._lock = threading.Lock()
        self._poll_errors, self._poll_error_logged = 0, 0.0
        self.running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="mount-jog")
        self._thread.start()

    # -- requests from the page -------------------------------------------------

    def max_speed(self, axis: str) -> float:
        """The firmware's speed cap for `axis`, in degrees/s."""
        mc = self.mc
        cpd = mc.cpd[axis] if mc else 1.0
        return MAX_CPS / cpd

    def jog(self, axis: str, direction: int, speed_dps: float) -> dict:
        """Run `axis` in `direction` (+1/-1) at `speed_dps` (clamped), for HOLD_S more.

        Call it repeatedly while the button is held. A new speed or direction is sent at
        once; a repeat only extends the deadline.

        Raises:
            ValueError: bad axis, direction or speed.
            ControllerError: not connected, calibrating, or the firmware refused (e.g.
                motor board down, not calibrated).
        """
        if axis not in AXES or direction not in (1, -1):
            raise ValueError("axis must be 'az' or 'alt', direction +1 or -1")
        if not speed_dps > 0:
            raise ValueError("speed must be > 0")
        mc = self.mc
        if mc is None:
            raise ControllerError(f"mount not connected: {self.error}")
        if self.busy:
            raise ControllerError(f"mount busy: {self.busy}")
        v = direction * min(float(speed_dps), self.max_speed(axis))
        with self._lock:
            self._cancel_goto_locked("jog")
            if self._track is None:
                self.anchor = None            # a manual move: the next goto re-anchors
            if v != self._speed[axis]:
                mc.set_speed(axis, v)
                self._speed[axis], self._sent[axis] = v, time.monotonic()
            self._held[axis] = True
            self.last_dir[axis] = direction
            self.last_manual = time.monotonic()
            self._deadline[axis] = time.monotonic() + self.hold_s
        return self.status()

    def stop(self, axis: str | None = None) -> dict:
        """Stop one axis or both, now (the page's release and Stop button).

        While scripted rates run (tracking), stopping one axis is a button release: that
        axis goes back to its scripted rate and the window re-anchors; stopping both
        (the ■ button, Space/Esc, the page losing focus) ends the scripted rates.
        """
        mc = self.mc
        with self._lock:
            if axis is not None and self._track is not None:
                if axis not in AXES:
                    raise ValueError("axis must be 'az' or 'alt'")
                self._held[axis], self._deadline[axis] = False, 0.0
                self.anchor = None                 # re-anchored by the loop's next poll
                if mc is not None:
                    self._apply_locked(mc, axis, self._track["rates"][axis])
                return self.status()
            self._cancel_goto_locked("stop")
            self._end_track_locked("stopped by Stop")
            for a in AXES if axis is None else (axis,):
                self._speed[a], self._deadline[a], self._held[a] = 0.0, 0.0, False
            if mc is not None:
                mc.stop(axis)
        return self.status()

    def calibrate(self) -> dict:
        """Run the encoder LED calibration (CAL, ~9 s; turns each motor slightly).

        Needed after every mount power-up. Blocks the calling HTTP thread meanwhile.
        """
        mc = self.mc
        if mc is None:
            raise ControllerError(f"mount not connected: {self.error}")
        self.stop()
        self.busy = "calibrating"
        try:
            leds = mc.calibrate()
            self.anchor = None                # CAL zeroes the positions
            self.frame_id = f"cal-{time.time():.3f}"
            log.info("mount calibrated: %s", leds)
            self.pos = mc.position()          # so the reply shows calibrated, zeroed
        finally:
            self.busy = ""
        return self.status()

    def status(self) -> dict:
        """Connection, health, position (mount degrees from zero) and motion, as JSON."""
        p = self.pos
        mc = self.mc
        return {
            "connected": mc is not None, "error": self.error, "busy": self.busy,
            "calibrated": p.calibrated if p else None,
            "link": p.link if p else None,
            "degrees": {a: round(v, 4) for a, v in p.degrees.items()} if p else None,
            "speed_dps": dict(self._speed),
            "max_speed_dps": {a: round(self.max_speed(a), 3) for a in AXES} if mc else None,
            "default_speed_dps": DEFAULT_SPEED_DPS,
            "events": self._shown_events(mc),
            "goto": dict(self.goto_state),
            "goto_window": {"anchor": self.anchor, "limit_deg": self.limit_deg,
                            "usable_deg": self.limit_deg - EDGE_MARGIN_DEG},
            "track": dict(self.track_state),
            "last_dir": dict(self.last_dir),
        }

    def clear_events(self) -> dict:
        """Hide the firmware events reported so far from `status()`; return the status.

        For the page's "Clear messages" button: an event such as "EVT uncommanded ..."
        otherwise stays in the Mount panel until the hub restarts. Only the display is
        cleared: `MotorController.events` itself is left intact, because
        `MotorController.move_by` compares its length to notice a firmware stop. Later
        events are shown as usual; the live `error` (e.g. a board not answering) is a
        current condition and isn't cleared. Logged, so the hub log keeps the record.
        """
        mc = self.mc
        if mc is not None:
            self._events_cleared = (mc, len(mc.events))
            log.info("mount events cleared from the page (%d so far)", len(mc.events))
        return self.status()

    def _shown_events(self, mc: MotorController | None) -> list[str]:
        """The last 3 firmware events not cleared by `clear_events()` (status's "events")."""
        if mc is None:
            return []
        owner, n = self._events_cleared
        return mc.events[n if owner is mc else 0:][-3:]

    # -- goto --------------------------------------------------------------------

    def goto(self, az_deg: float, alt_deg: float, approach: dict | None = None) -> dict:
        """Start a goto to mount angles (az_deg, alt_deg) in the background; return status.

        `approach` ({"az": ±1, "alt": ±1}, optional) sets the direction each axis makes
        its final move in; the default is `goto_params.approach_dir` (+ on both). Pass
        the target's tracking direction, so tracking starts with the gears already
        engaged that way (the engagement policy; the guide's re-acquire does).

        Poll `status()["goto"]` for the outcome: {"state": "running" | "done" |
        "failed" | "cancelled", "target", "phase", "error_deg" (final position −
        target, when done), "message", "started", "finished" (epoch s)}.

        Raises:
            ValueError: non-finite angles, or the target or its pre-point outside the
                travel window (see "Goto safety").
            ControllerError: not connected, busy calibrating, a goto already running,
                encoders not calibrated, or a motor board not answering.
        """
        target = {"az": float(az_deg), "alt": float(alt_deg)}
        if not all(math.isfinite(v) for v in target.values()):
            raise ValueError("goto angles must be finite numbers")
        params = self.goto_params
        if approach:
            if any(approach.get(a, 1) not in (1, -1) for a in AXES):
                raise ValueError("approach must be +1 or -1 per axis")
            params = dataclasses.replace(params, approach_dir={
                a: int(approach.get(a, params.approach_dir[a])) for a in AXES})
        mc = self.mc
        if mc is None:
            raise ControllerError(f"mount not connected: {self.error}")
        if self.busy:
            raise ControllerError(f"mount busy: {self.busy}")
        with self._lock:
            if self._goto_thread is not None and self._goto_thread.is_alive():
                raise ControllerError("a goto is already running")
            p = mc.position()
            if not p.calibrated:
                raise ControllerError("not calibrated: run Calibrate encoders first")
            if not all(p.link.values()):
                raise ControllerError("motor board not answering (mount off?)")
            anchor = self.anchor or dict(p.degrees)
            usable = self.limit_deg - EDGE_MARGIN_DEG
            pre = params.pre_point(target)
            for a in AXES:
                for name, v in (("target", target[a]), ("approach start", pre[a])):
                    if abs(v - anchor[a]) > usable:
                        raise ValueError(
                            f"goto {name} {a} {v:.3f}° is {v - anchor[a]:+.3f}° from the "
                            f"anchor ({anchor[a]:.3f}°); the window is ±{usable:g}°. Steer "
                            f"there from the page first (that re-anchors)")
            self._end_track_locked("stopped by a goto")
            for a in AXES:                    # stop any jog, hold the window in firmware
                self._speed[a], self._deadline[a], self._held[a] = 0.0, 0.0, False
            mc.stop()
            for a in AXES:
                mc.set_limits_deg(a, anchor[a] - self.limit_deg, anchor[a] + self.limit_deg)
            self.anchor = anchor
            self._goto_cancel = False
            self.goto_state = {"state": "running", "target": target, "phase": "",
                               "error_deg": None, "message": "", "started": time.time(),
                               "finished": None}
            self._goto_thread = threading.Thread(target=self._goto_run, args=(mc, target, params),
                                                 daemon=True, name="mount-goto")
            self._goto_thread.start()
        log.info("goto %s started (anchor %s)", target, anchor)
        return self.status()

    def _goto_command(self, fn):
        """Run one goto motor command under the lock, unless the goto was cancelled."""
        with self._lock:
            if self._goto_cancel:
                raise GotoCancelled()
            return fn()

    def _goto_phase(self, phase: str) -> None:
        self.goto_state = {**self.goto_state, "phase": phase}

    def _goto_run(self, mc: MotorController, target: dict, params: GotoParams) -> None:
        """The goto thread: run_goto, then record the outcome and lift the limits."""
        state, err, msg = "failed", None, ""
        try:
            err = run_goto(mc, target, params,
                           {a: self.max_speed(a) for a in AXES},
                           self._goto_command, self._goto_phase)
            state = "done"
            tol = params.tolerance_deg
            off = {a: round(e, 4) for a, e in err.items() if abs(e) > tol}
            if off:
                msg = f"ended outside the {tol}° tolerance: {off}"
            self.last_dir = dict(params.approach_dir)   # final motion: the approach
        except GotoCancelled:
            state = "cancelled"
        except Exception as e:                     # ControllerError, or the port failed
            msg = f"{type(e).__name__}: {e}"
            log.error("goto %s failed: %s", target, msg)
        with self._lock:
            if self._goto_cancel:
                state, msg = "cancelled", self.goto_state.get("message", "")
            else:
                self._lift_limits(mc)
            self.goto_state = {
                **self.goto_state, "state": state, "message": msg, "finished": time.time(),
                "error_deg": {a: round(e, 5) for a, e in err.items()} if err else None}
        log.info("goto %s %s %s %s", target, state, err or "", msg)

    def _cancel_goto_locked(self, why: str) -> None:
        """Cancel a running goto (caller holds `_lock`): stop the axes, lift the limits."""
        t = self._goto_thread
        if t is None or not t.is_alive() or self._goto_cancel:
            return
        self._goto_cancel = True
        self.goto_state = {**self.goto_state, "message": f"cancelled by {why}"}
        mc = self.mc
        if mc is not None:
            try:
                mc.stop()
            finally:
                self._lift_limits(mc)
        log.info("goto cancelled by %s", why)

    @staticmethod
    def _lift_limits(mc: MotorController) -> None:
        """Open both soft limits again for manual steering (best effort)."""
        for a in AXES:
            try:
                mc.command(f"LIMIT {a} {-UNLIMITED_COUNTS} {UNLIMITED_COUNTS}")
            except Exception as e:             # logged; the next connect lifts them again
                log.error("could not lift the %s limit after a goto: %s", a, e)


    # -- scripted rates (calibration runs and tracking, roboscope.mount.guide) ---

    def track_start(self, owner: str, max_dps: float = MAX_TRACK_DPS) -> None:
        """Begin scripted constant-rate motion for `owner` (e.g. "tracking"); axes at rest.

        `max_dps` caps every rate (default MAX_TRACK_DPS; at most MAX_SWEEP_DPS, which
        the spiral search uses). Rates are then set with `track_rates` and the mode
        ends with `track_end`, or when Stop, a goto, encoder calibration or the window
        ends it (see "Scripted rates" in the module notes). Cancels a running goto.

        Raises:
            ControllerError: not connected, busy, not calibrated, a board not answering.
        """
        mc = self.mc
        if mc is None:
            raise ControllerError(f"mount not connected: {self.error}")
        if self.busy:
            raise ControllerError(f"mount busy: {self.busy}")
        with self._lock:
            self._cancel_goto_locked(owner)
            p = mc.position()
            if not p.calibrated:
                raise ControllerError("not calibrated: run Calibrate encoders first")
            if not all(p.link.values()):
                raise ControllerError("motor board not answering (mount off?)")
            self._end_track_locked(f"replaced by {owner}")
            for a in AXES:
                if not self._held[a]:
                    self._speed[a] = 0.0
            mc.stop()
            anchor = self.anchor or dict(p.degrees)
            self._check_window(p.degrees, anchor)
            for a in AXES:
                mc.set_limits_deg(a, anchor[a] - self.limit_deg, anchor[a] + self.limit_deg)
            self.anchor = anchor
            self._track = {"owner": owner, "rates": {a: 0.0 for a in AXES},
                           "n_events": len(mc.events),
                           "max_dps": min(max(0.0, float(max_dps)), MAX_SWEEP_DPS)}
            self.track_state = {"state": "running", "owner": owner,
                                "rates_dps": {a: 0.0 for a in AXES}, "message": "",
                                "started": time.time(), "finished": None}
        log.info("scripted rates started for %s (anchor %s)", owner, anchor)

    def track_rates(self, rates_dps: dict) -> None:
        """Set the scripted rates (deg/s per axis; a missing axis keeps its rate).

        Each |rate| is capped at the cap given to `track_start`. An axis whose page button is held keeps
        the manual speed until release, then takes this rate.

        Raises:
            ValueError: a non-finite rate.
            ControllerError: scripted rates aren't running (never started, or ended:
                the message says why), or the firmware refused.
        """
        rates = {a: float(v) for a, v in rates_dps.items() if a in AXES}
        if not all(math.isfinite(v) for v in rates.values()):
            raise ValueError("rates must be finite")
        mc = self.mc
        with self._lock:
            if self._track is None or mc is None:
                raise ControllerError("tracking ended: " + self.track_state.get("message", ""))
            cap = self._track["max_dps"]
            rates = {a: max(-cap, min(cap, v)) for a, v in rates.items()}
            self._track["rates"].update(rates)
            self.track_state = {**self.track_state, "rates_dps": dict(self._track["rates"])}
            for a, v in rates.items():
                if not self._held[a]:
                    self._apply_locked(mc, a, v)

    def track_end(self, message: str = "") -> None:
        """End scripted rates: stop the axes not held by a page button, lift the limits."""
        with self._lock:
            self._end_track_locked(message or "ended")

    def track_active(self) -> bool:
        """True while scripted rates are running."""
        return self._track is not None

    def manual_active(self) -> bool:
        """True while a page button is held on either axis."""
        return any(self._held.values())

    def manual_since(self) -> float:
        """Seconds since the last manual jog heartbeat (inf if none yet)."""
        return time.monotonic() - self.last_manual if self.last_manual else math.inf

    def _apply_locked(self, mc: MotorController, axis: str, v: float) -> None:
        """Command `axis` to `v` deg/s if that's a change (caller holds `_lock`)."""
        if v == self._speed[axis]:
            return
        if v:
            mc.set_speed(axis, v)
            self.last_dir[axis] = 1 if v > 0 else -1
        else:
            mc.stop(axis)
        self._speed[axis], self._sent[axis] = v, time.monotonic()

    def _end_track_locked(self, message: str) -> None:
        """End scripted rates if running (caller holds `_lock`); see `track_end`."""
        if self._track is None:
            return
        owner = self._track["owner"]
        self._track = None
        mc = self.mc
        if mc is not None:
            for a in AXES:
                if not self._held[a]:
                    try:
                        self._apply_locked(mc, a, 0.0)
                    except Exception as e:      # the port failed: the firmware watchdog stops it
                        log.error("could not stop %s ending %s: %s", a, owner, e)
            self._lift_limits(mc)
        self.track_state = {**self.track_state, "state": "ended", "message": message,
                            "finished": time.time()}
        log.info("scripted rates for %s ended: %s", owner, message)

    def _check_window(self, deg: dict, anchor: dict) -> None:
        """Raise ControllerError if `deg` is outside the usable window around `anchor`."""
        usable = self.limit_deg - EDGE_MARGIN_DEG
        for a in AXES:
            if abs(deg[a] - anchor[a]) > usable:
                raise ControllerError(
                    f"{a} is {deg[a] - anchor[a]:+.2f}° from the window's anchor; the "
                    f"window is ±{usable:g}°. Steer back (or stop and restart tracking)")

    def _track_poll_locked(self, mc: MotorController, p) -> None:
        """The loop's checks on scripted rates (caller holds `_lock`): window, firmware
        stops, and re-anchoring after a manual nudge."""
        if self._track is None:
            return
        if stops := mc.stop_events(self._track["n_events"]):
            self._end_track_locked(f"the controller stopped: {stops[-1]}")
            return
        for a in AXES:
            if (not self._held[a] and self._speed[a] and self.pos_t > self._sent[a]
                    and p.commanded_cps[a] == 0):
                self._end_track_locked(f"the controller stopped {a}")
                return
        if self.anchor is None:                 # a nudge ended: the window follows it
            self.anchor = dict(p.degrees)
            for a in AXES:
                mc.set_limits_deg(a, self.anchor[a] - self.limit_deg,
                                  self.anchor[a] + self.limit_deg)
        try:
            self._check_window(p.degrees, self.anchor)
        except ControllerError as e:
            self._end_track_locked(f"reached the edge of the travel window ({e})")

    def close(self) -> None:
        """Stop the loop and the mount (cancelling any goto or tracking), close the port."""
        with self._lock:
            self._cancel_goto_locked("shutdown")
            self._end_track_locked("hub shutting down")
        self.running = False
        self._thread.join(timeout=2)
        if self.mc is not None:
            self.mc.close()                   # stops both axes first
            self.mc = None

    # -- background loop --------------------------------------------------------

    def _connect(self) -> None:
        mc = self._open()
        # Lift both soft limits (see module notes).
        for a in AXES:
            mc.command(f"LIMIT {a} {-UNLIMITED_COUNTS} {UNLIMITED_COUNTS}")
        self.anchor = None                    # the Uno reset re-zeroed the positions
        self.frame_id = f"connect-{time.time():.3f}"
        self.mc = mc
        log.info("mount connected: %s", mc.boot_line)

    def _loop(self) -> None:
        while self.running:
            if self.mc is None:
                try:
                    self._connect()
                except Exception as e:             # no device, permission, no reply
                    self.error = f"{type(e).__name__}: {e}"
                    log.warning("mount connect failed: %s", self.error)
                    time.sleep(self.retry_s)
                    continue
            mc = self.mc
            try:
                now = time.monotonic()
                with self._lock:                   # dead man's switch
                    for a in AXES:
                        if self._held[a] and now > self._deadline[a]:
                            self._held[a] = False
                            if self._track is not None:
                                # Released during tracking: back to the scripted rate,
                                # and the window re-anchors where the nudge ended.
                                self.anchor = None
                                self._apply_locked(mc, a, self._track["rates"][a])
                            else:
                                mc.stop(a)
                                self._speed[a] = 0.0
                                log.info("mount %s stopped: no heartbeat for %.1f s",
                                         a, self.hold_s)
                t_read = time.monotonic()
                p = mc.position(timeout_s=POLL_TIMEOUT_S)
                with self._lock:
                    self.pos, self.pos_t = p, t_read
                    # The firmware stopped an axis itself (limit, link): forget our speed,
                    # so the next heartbeat sends it again (and reports a refusal).
                    # Scripted rates end instead (_track_poll_locked).
                    self._track_poll_locked(mc, p)
                    for a in AXES:
                        if self._speed[a] and t_read > self._sent[a] and p.commanded_cps[a] == 0:
                            self._speed[a] = 0.0
                self.error = ("" if all(p.link.values())
                              else "motor board not answering (mount off?): "
                                   + ", ".join(a for a in AXES if not p.link[a]))
            except ControllerError as e:           # a bad or lost reply: keep the port
                self.error = str(e)
                # Logged (at most every 10 s, with a count): a lost POS reply is what
                # let the firmware watchdog stop tracking on 2026-12-04, unlogged.
                self._poll_errors += 1
                if time.monotonic() - self._poll_error_logged > 10:
                    log.warning("mount poll failed (%d since the last report): %s",
                                self._poll_errors, e)
                    self._poll_errors, self._poll_error_logged = 0, time.monotonic()
            except Exception as e:                 # the port failed (unplugged)
                self.error = f"{type(e).__name__}: {e}"
                log.error("mount port failed: %s", self.error)
                try:
                    mc.port.close()
                except Exception:
                    pass
                self.mc, self.pos = None, None
                time.sleep(self.retry_s)
                continue
            time.sleep(self.poll_s)
