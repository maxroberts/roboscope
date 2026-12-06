"""Backlash-consistent goto: move both axes to target mount angles on our motor controller.

Details:
    `run_goto` is the motion algorithm behind the hub's goto (`MountJog.goto`, POST
    /api/mount/goto), which `AlignmentSession` reaches through `align.HubMount`. It
    works in *mount degrees* (encoder degrees from the controller's zero, the frame of
    `align.MountAngles`), not sky coordinates.

    Each axis's final motion is in a set direction (`approach_dir`: + on both by default;
    `MountJog.goto(..., approach=...)` sets it per goto), so the gear slack is taken up
    the same way at every target and backlash doesn't enter the pointing error. The
    guide passes the target's tracking direction, so tracking then starts with the
    gears already engaged (engagement policy, 2026-12-06). Steps, both axes at once in
    each phase:
      1. **Slew** to the pre-point, `approach_deg` short of the target on the approach
         side, at `slew_dps`. It may move either way, and it stops early (see below), so
         it lands near the pre-point, not on it.
      2. **Approach** the target at `approach_dps`, moving only in the approach
         direction. `approach_deg` (0.5° by default) is longer than the backlash seen so
         far: ~1000 encoder counts (~0.3° az) of extra travel on a reversal at full slew
         (hardware_findings.md). Backlash itself is unmeasured; once it is
         (`config/hardware_calibration.json` mount.backlash_counts), size this from it.
      3. **Nudge**: while an axis is still short of the target by more than
         `tolerance_deg`, move it on at `nudge_dps` (up to `max_nudges` times).
      4. If an axis ended past the target by more than `tolerance_deg` (overshoot),
         repeat from step 1, up to `max_retries` times. Overshoot doesn't break the
         backlash rule (the last motion was still in the approach direction); it only
         costs accuracy.
    A move in the approach direction stops an axis when its remaining distance is under
    `lead_s` of travel at its speed; a move against it (the slew back to a pre-point)
    runs until it passes the pre-point, since stopping early there could leave the
    axis past the target, with no forward approach left. The rest is covered by coast: about 0.06–0.15 s of travel, growing with
    speed (mount.stop_coast_counts, measured 2026-11-27, including one POS round trip).
    So moves tend to stop short, and the next phase finishes them in the approach
    direction. `nudge_dps × lead_s` must stay below `tolerance_deg`, or nudges can't
    converge.

    Safety is the caller's job; `run_goto` only moves:
      - travel window and firmware soft limits: `MountJog.goto`;
      - the Sun: whoever turns sky positions into mount angles (`AlignmentSession`
        checks every target with `Sky.is_safe`). The hub doesn't know where the mount
        points in the sky, so it can't check.
    `run_goto` stops and raises if the firmware reports an event (limit, watchdog,
    uncommanded motion; not the glitch/bump/cleared notes, see
    `MotorController.stop_events`), stops an axis itself, or a move times out.

    Every motor command goes through `command(fn)`. `MountJog` passes one that holds
    its lock and raises `GotoCancelled` once a manual command has cancelled the goto, so
    a jog or Stop from the page always wins. Position reads don't go through it.

    Tested with `SimulatedController` (tests/test_mount_goto.py). That simulator has no
    coast or backlash, so the tests check the logic (approach direction, convergence,
    cancel, aborts), not real-world accuracy. On the hardware (2026-11-30,
    hardware_findings.md), 2° gotos took 5–7 s and ended within 0.0075° by the
    encoders. A slew back to a pre-point coasts ~0.4° past it at 2°/s, which costs
    approach time but nothing else. True pointing accuracy (backlash, slip) needs the
    camera.
"""

import logging
import math
import time
from dataclasses import dataclass, field
from typing import Callable

from .controller import AXES, ControllerError, MotorController

log = logging.getLogger(__name__)

MIN_MOVE_DEG = 0.0005            # below this an axis isn't moved (≈ 1.5 az counts)


class GotoCancelled(Exception):
    """A manual command (jog, stop, calibrate) cancelled the goto."""


@dataclass(frozen=True)
class GotoParams:
    """Tuning for `run_goto` (see the module notes for how each is used)."""
    slew_dps: float = 2.0            # well under the cap (Az 3.9, Alt 2.8 °/s)
    approach_dps: float = 0.25
    nudge_dps: float = 0.05
    approach_deg: dict = field(default_factory=lambda: {"az": 0.5, "alt": 0.5})
    approach_dir: dict = field(default_factory=lambda: {"az": 1, "alt": 1})
    tolerance_deg: float = 0.01      # 36″; the narrow camera's field is ~0.3°
    lead_s: float = 0.15             # stop this many seconds of travel early
    settle_s: float = 0.3            # motion ends ≤ 0.25 s after STOP (measured)
    poll_s: float = 0.05
    max_nudges: int = 3
    max_retries: int = 1

    def pre_point(self, target: dict) -> dict:
        """Where the approach starts: `approach_deg` short of `target` on each axis."""
        return {a: target[a] - self.approach_dir[a] * self.approach_deg[a] for a in AXES}


def _no_gate(fn):
    return fn()


def run_goto(mc: MotorController, target: dict, p: GotoParams = GotoParams(),
             max_dps: dict | None = None, command: Callable = _no_gate,
             on_phase: Callable[[str], None] = lambda phase: None) -> dict:
    """Move both axes to `target` ({"az": deg, "alt": deg}, mount degrees); see module notes.

    Args:
        mc: a connected, calibrated MotorController.
        target: mount degrees per axis.
        p: tuning.
        max_dps: per-axis speed cap in °/s (the firmware's MAX_CPS ÷ counts/°); speeds
            are clamped to it. None: no clamp here (the firmware still refuses).
        command: runs each motor command (`command(lambda: mc.stop(a))`); see notes.
        on_phase: called with "slew", "approach", "nudge" as each phase starts.

    Returns:
        Final position minus target, per axis, in degrees (+ = past the target in the
        + direction).

    Raises:
        GotoCancelled: from `command`, after a manual cancel. Nothing more is sent.
        ControllerError: a firmware event other than a note, an axis stopped by the firmware, a timeout,
            or a refused command. The axes are stopped (best effort) first.
    """
    n_events = len(mc.events)
    try:
        for attempt in range(p.max_retries + 1):
            on_phase("slew")
            _drive(mc, p.pre_point(target), p.slew_dps, p, max_dps, command, n_events)
            on_phase("approach")
            _drive(mc, target, p.approach_dps, p, max_dps, command, n_events, forward_only=True)
            for _ in range(p.max_nudges):
                pos = mc.position().degrees
                short = {a: target[a] for a in AXES
                         if (target[a] - pos[a]) * p.approach_dir[a] > p.tolerance_deg}
                if not short:
                    break
                on_phase("nudge")
                _drive(mc, short, p.nudge_dps, p, max_dps, command, n_events, forward_only=True)
            pos = mc.position().degrees
            err = {a: pos[a] - target[a] for a in AXES}
            over = [a for a in AXES if err[a] * p.approach_dir[a] > p.tolerance_deg]
            if not over:
                return err
            log.info("goto overshot on %s by %s (attempt %d)", over, err, attempt + 1)
        return err
    except ControllerError:
        try:
            command(mc.stop)
        except Exception:                      # cancelled meanwhile, or the port is gone
            pass
        raise


def _drive(mc: MotorController, targets: dict, speed_dps: float, p: GotoParams,
           max_dps: dict | None, command: Callable, n_events: int,
           forward_only: bool = False) -> None:
    """Run the axes in `targets` toward their targets at once; return once all stopped.

    Each axis runs at `speed_dps` (clamped to `max_dps`) toward its target. It is
    stopped when its remaining distance is under `lead_s` of travel if it moves in the
    approach direction, or once it reaches the target if it moves against it (coast
    then carries it a little further back, which is harmless). Then waits `settle_s`. With `forward_only`, an axis already at or past its target in the
    approach direction isn't moved (no reversal in the approach and nudge phases).
    """
    pos = mc.position().degrees
    active: dict[str, float] = {}               # axis -> signed speed, °/s
    longest = 0.0
    for a, t in targets.items():
        d = t - pos[a]
        if abs(d) < MIN_MOVE_DEG or (forward_only and d * p.approach_dir[a] <= 0):
            continue
        v = math.copysign(min(speed_dps, (max_dps or {}).get(a, speed_dps)), d)
        command(lambda a=a, v=v: mc.set_speed(a, v))
        active[a] = v
        longest = max(longest, abs(d / v))
    t_end = time.monotonic() + longest * 1.5 + 5
    while active:
        time.sleep(p.poll_s)
        now = mc.position()
        if stops := mc.stop_events(n_events):       # notes (bump, glitch) don't count
            raise ControllerError(f"controller stopped the goto: {stops[-1]}")
        for a, v in list(active.items()):
            ahead = (targets[a] - now.degrees[a]) * math.copysign(1, v)
            lead = abs(v) * p.lead_s if v * p.approach_dir[a] > 0 else 0.0
            if ahead <= lead:
                command(lambda a=a: mc.stop(a))
                del active[a]
            elif now.commanded_cps[a] == 0:
                raise ControllerError(f"controller stopped {a} during the goto "
                                      f"({ahead:.3f}° short)")
        if active and time.monotonic() > t_end:
            raise ControllerError(f"goto timed out on {', '.join(active)}")
    time.sleep(p.settle_s)
