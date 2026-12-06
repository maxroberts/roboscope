"""Tests of camera-based calibration and tracking (roboscope.mount.guide) and MountJog's
scripted rates, against a simulated sky camera over SimulatedController.

Details:
    `SimSky` plays the camera: the target's pixel is p0 + J·(sky-side degrees moved) +
    drift·t, using the simulator's true (unrounded) positions, with a short frame delay
    per locate. Optional gear slack per axis: the sky side follows the encoder only
    once the encoder is half the slack past it. It can hide the target, or change the drift after
    calibration (a rate error the closed loop must absorb). No backlash, coast or speed
    regulation is modeled (SimulatedController has none; slack only in SimSky), so these tests check the
    logic, not the hardware's accuracy. Runs in real time with short phases (~25 s).

    Checks:
      - `calibration_summary` on a hand-made J: rates cancel the drift; scale, roll,
        altitude and declination estimates.
      - MountJog scripted rates: they move the axes; a jog overrides an axis and the
        rate resumes on release (heartbeats ending, or the page's one-axis stop); Stop
        of both axes ends them; the travel window ends them.
      - With gear slack, calibration takes it up first and still recovers J, and
        tracking (which takes up slack in its own directions) holds the target.
      - Calibration recovers J, the drift and the tracking rates; it's accepted after a
        − move (the take-up handles slack), fails clearly when the target is missing,
        and is rejected when the located object doesn't move with the mount.
      - Closed loop absorbs a 3× rate error (the integral limit).
      - Closed-loop tracking holds the target (also after the drift changes), never
        reverses a one-direction axis, adopts a new hold point after a nudge, and stops
        after losing the target; open loop runs at the calibrated rates.
      - Sky model (a fake one moving the target at the true rates): open loop on it
        holds the target; closed loop uses it as feed-forward, records a lock, writes
        the rate log and the position record; re-acquire after slewing away finds the
        target and tracks it; a lock translates across an encoder re-zero; the
        prediction for another target (one-target alignment) and the centering shift.
      - Engagement policy: nudges move the hold point and the loop follows without
        reversing; closed loop keeps a one-way axis at ≥ min_speed_frac of its base
        rate; open loop on the sky model never stops an axis and reverses once when the
        rate changes sign.
      - Spiral search in sky coordinates: legs carry the target's sky rates; a lock
        is stale after stale_path_deg of travel or stale_age_s; the travel since the
        lock is recorded (position.json) for use across restarts.
      - Spiral search: ■ stops it where it is; one that runs out goes back to the
        start; bad values are refused.
      - Calibrations are saved and reloaded; the view goes raw while running and back
        afterwards; /api/guide* on the server.
"""

import json
import math
import threading
import time
import urllib.request

import pytest

from roboscope.camera.server import CameraServer
from roboscope.camera.sources import SyntheticSource
from roboscope.mount.controller import AXES, MotorController, SimulatedController
from roboscope.mount.guide import Guide, GuideError, GuideParams, calibration_summary
from roboscope.mount.jog import MountJog

CPD = {"az": 3085.0, "alt": 4230.0}
SCALE = 0.44                                  # ″/px
PX_PER_DEG = 3600 / SCALE
ALT_DEG = 40.0
ROLL = math.radians(30)                       # image direction of +alt
# J columns: +alt along ROLL; +az perpendicular, shortened by cos(alt).
J_TRUE = [[PX_PER_DEG * math.cos(ALT_DEG * math.pi / 180) * math.cos(ROLL + math.pi / 2),
           PX_PER_DEG * math.cos(ROLL)],
          [PX_PER_DEG * math.cos(ALT_DEG * math.pi / 180) * math.sin(ROLL + math.pi / 2),
           PX_PER_DEG * math.sin(ROLL)]]
# Drift that az +0.003°/s and alt +0.002°/s cancel (both one-direction axes).
R_TRUE = {"az": 0.003, "alt": 0.002}
DRIFT = [-(J_TRUE[0][0] * R_TRUE["az"] + J_TRUE[0][1] * R_TRUE["alt"]),
         -(J_TRUE[1][0] * R_TRUE["az"] + J_TRUE[1][1] * R_TRUE["alt"])]

FAST = GuideParams(drift_s=1.5, run_s=2.0, spin_up_s=0.3, min_points=4,
                   takeup_dps=0.05, takeup_max_deg=0.15,
                   gain_per_s=0.8, integral_per_s=0.3, lost_stop_s=1.0,
                   retarget_after_s=0.3, open_loop_poll_s=0.1)


class SimSky:
    """A camera watching a drifting target through the simulated mount (module notes)."""

    def __init__(self, sim: SimulatedController, frame_s: float = 0.08, noise_px: float = 0.0,
                 slack_deg: dict | None = None):
        self.sim, self.frame_s, self.noise = sim, frame_s, noise_px
        # Gear slack per axis: the sky-side angle follows the encoder only once the
        # encoder has moved half the slack past it (starts in the middle).
        self.slack = slack_deg or {a: 0.0 for a in AXES}
        self.sky = {a: sim.pos[a] / CPD[a] for a in AXES}
        self.t0 = time.monotonic()
        self.m0 = {a: sim.pos[a] / CPD[a] for a in AXES}
        self.p0 = (1296.0, 972.0)
        self.drift = list(DRIFT)
        self.drift_t, self.drift_off = self.t0, [0.0, 0.0]
        self.hidden = False

    def set_drift(self, d):
        """Change the drift from now on, keeping the image continuous."""
        now = time.monotonic()
        self.drift_off = [self.drift_off[i] + self.drift[i] * (now - self.drift_t) for i in (0, 1)]
        self.drift, self.drift_t = list(d), now

    def pixel(self) -> tuple[float, float, float]:
        self.sim._advance()
        now = time.monotonic()
        for a in AXES:                                   # slack (sampled at each call)
            enc, h = self.sim.pos[a] / CPD[a], self.slack[a] / 2
            self.sky[a] = min(max(self.sky[a], enc - h), enc + h)
        dm = [self.sky[a] - self.m0[a] for a in AXES]
        x = (self.p0[0] + J_TRUE[0][0] * dm[0] + J_TRUE[0][1] * dm[1] + self.drift_off[0]
             + self.drift[0] * (now - self.drift_t))
        y = (self.p0[1] + J_TRUE[1][0] * dm[0] + J_TRUE[1][1] * dm[1] + self.drift_off[1]
             + self.drift[1] * (now - self.drift_t))
        return x, y, now

    def locate(self) -> dict:
        t_start = time.monotonic()
        time.sleep(self.frame_s)
        x, y, _ = self.pixel()
        frame = {"start_ns": int(t_start * 1e9), "exposure_us": 0,
                 "sensor_w": 2592, "sensor_h": 1944}
        if self.hidden or not (0 <= x < 2592 and 0 <= y < 1944):
            return {"found": False, "frame": frame}
        return {"found": True, "x": x, "y": y, "frame": frame}


def make_rig(params=FAST, limit_deg=10.0, save_dir=None, slack_deg=None):
    sim = SimulatedController()
    jog = MountJog(lambda: MotorController(sim, counts_per_degree=CPD), poll_s=0.05,
                   limit_deg=limit_deg)
    deadline = time.monotonic() + 5
    while jog.pos is None and time.monotonic() < deadline:
        time.sleep(0.02)
    sky = SimSky(sim, slack_deg=slack_deg)
    return Guide(jog, sky.locate, params, save_dir=save_dir), jog, sim, sky


@pytest.fixture
def rig():
    g, jog, sim, sky = make_rig()
    yield g, jog, sim, sky
    g.stop()
    jog.close()


def wait_state(g: Guide, states, timeout_s=20.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        st = g.status()
        if st["state"] in states:
            return st
        time.sleep(0.05)
    raise AssertionError(f"guide still {g.status()}")


def calibrate(g: Guide) -> dict:
    g.calibrate()
    st = wait_state(g, ("done", "failed"))
    assert st["state"] == "done", st
    return g.cal


# ---- pure maths ----

def test_calibration_summary():
    s = calibration_summary(J_TRUE, DRIFT)
    assert s["rates_dps"]["az"] == pytest.approx(R_TRUE["az"])
    assert s["rates_dps"]["alt"] == pytest.approx(R_TRUE["alt"])
    assert s["scale_arcsec_px"] == pytest.approx(SCALE)
    assert s["roll_deg"] == pytest.approx(30.0)
    assert s["alt_estimate_deg"] == pytest.approx(ALT_DEG)
    assert s["axis_angle_deg"] == pytest.approx(90.0)


# ---- MountJog scripted rates ----

def test_track_rates_move_and_jog_override(rig):
    _, jog, sim, _ = rig
    jog.track_start("test")
    jog.track_rates({"az": 0.01, "alt": 0.005})
    assert sim.cps["az"] == pytest.approx(0.01 * CPD["az"], abs=0.01)
    jog.jog("az", -1, 0.5)                               # override while held
    assert sim.cps["az"] == pytest.approx(-0.5 * CPD["az"], abs=0.01)
    assert sim.cps["alt"] == pytest.approx(0.005 * CPD["alt"], abs=0.01)
    time.sleep(1.0)                                      # released (no heartbeats)
    assert sim.cps["az"] == pytest.approx(0.01 * CPD["az"], abs=0.01)
    assert jog.track_active()
    jog.jog("alt", 1, 0.5)
    jog.stop("alt")                                      # the page's release: one axis
    assert jog.track_active()
    assert sim.cps["alt"] == pytest.approx(0.005 * CPD["alt"], abs=0.01)
    jog.stop()
    assert not jog.track_active() and sim.cps == {"az": 0.0, "alt": 0.0}
    assert jog.status()["track"]["state"] == "ended"


def test_track_ends_at_window_edge():
    g, jog, sim, _ = make_rig(limit_deg=1.03)            # usable ±0.03°
    try:
        jog.track_start("test")
        jog.track_rates({"az": 0.05})
        deadline = time.monotonic() + 5
        while jog.track_active() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not jog.track_active()
        assert "edge of the travel window" in jog.status()["track"]["message"]
        assert sim.cps["az"] == 0.0
    finally:
        jog.close()


# ---- calibration ----

def test_calibration_recovers_geometry(rig):
    g, jog, sim, _ = rig
    cal = calibrate(g)
    for i in (0, 1):
        for j in (0, 1):
            assert cal["J"][i][j] == pytest.approx(J_TRUE[i][j], rel=0.05, abs=60)
    assert cal["rates_dps"]["az"] == pytest.approx(R_TRUE["az"], rel=0.1)
    assert cal["rates_dps"]["alt"] == pytest.approx(R_TRUE["alt"], rel=0.1)
    assert cal["scale_arcsec_px"] == pytest.approx(SCALE, rel=0.05)
    assert not jog.track_active() and sim.cps == {"az": 0.0, "alt": 0.0}
    assert jog.last_dir == {"az": 1, "alt": 1}


def test_calibration_accepted_after_minus_move():
    # The take-up handles slack, so the last direction no longer matters (2026-12-06).
    g, jog, _, _ = make_rig(slack_deg={"az": 0.05, "alt": 0.02})
    try:
        jog.jog("alt", -1, 0.1); time.sleep(0.3); jog.stop()
        cal = calibrate(g)
        assert cal["scale_arcsec_px"] == pytest.approx(SCALE, rel=0.06)
    finally:
        g.stop(); jog.close()


def test_closed_loop_absorbs_large_rate_error(rig):
    # The sky runs at 3x the calibrated drift: the integral term has to supply ~2x the
    # base rate on top, which the old 0.005 deg/s limit could not (2026-12-04, cal. 3).
    g, jog, sim, sky = rig
    calibrate(g)
    sky.set_drift([d * 3 for d in DRIFT])
    g.track("closed")
    time.sleep(12.0)
    st = g.status()
    assert st["phase"] == "holding", st
    x, y, _ = sky.pixel()
    t = st["tracking"]["target"]
    assert math.hypot(x - t[0], y - t[1]) < 20


def test_calibration_fails_without_target(rig):
    g, _, _, sky = rig
    sky.hidden = True
    g.calibrate()
    st = wait_state(g, ("done", "failed"))
    assert st["state"] == "failed" and "no target" in st["message"]


# ---- tracking ----

def _commanded(sim, axis, since=0):
    """Speeds (counts/s) sent to `axis` since the `since`-th command line."""
    return [float(l.split()[2]) for l in sim.sent[since:] if l.startswith(f"SPEED {axis} ")]


def test_closed_loop_holds_target_and_absorbs_rate_change(rig):
    g, jog, sim, sky = rig
    calibrate(g)
    n_sent = len(sim.sent)
    g.track("closed")
    time.sleep(2.0)
    sky.set_drift([d * 1.15 for d in DRIFT])             # the real rate differs by 15%
    time.sleep(5.0)
    st = g.status()
    assert st["state"] == "tracking" and st["phase"] == "holding", st
    target = st["tracking"]["target"]
    x, y, _ = sky.pixel()
    assert math.hypot(x - target[0], y - target[1]) < 15     # px (~7″)
    for a in AXES:                                       # one direction: never reversed
        assert min(_commanded(sim, a, n_sent) or [0]) >= 0
    g.stop()
    assert not jog.track_active() and g.status()["state"] == "stopped"


def test_nudge_sets_new_hold_point(rig):
    g, jog, sim, sky = rig
    calibrate(g)
    g.track("closed")
    wait_until = time.monotonic() + 5
    while g.status()["phase"] != "holding" and time.monotonic() < wait_until:
        time.sleep(0.05)
    t1 = g.status()["tracking"]["target"]
    n_sent = len(sim.sent)
    for _ in range(3):                                   # hold ▲ for ~0.3 s, as the page does
        jog.jog("alt", 1, 0.05)
        time.sleep(0.1)
    jog.stop("alt")                                      # release: back to tracking
    assert jog.track_active()
    time.sleep(2.0)
    t2 = g.status()["tracking"]["target"]
    assert math.hypot(t2[0] - t1[0], t2[1] - t1[1]) > 30   # moved by the nudge
    x, y, _ = sky.pixel()
    assert math.hypot(x - t2[0], y - t2[1]) < 15
    assert min(_commanded(sim, "alt", n_sent) or [0]) >= 0     # never pulled back


def test_lost_target_goes_open_loop_then_stops(rig):
    g, jog, sim, sky = rig
    calibrate(g)
    g.track("closed")
    time.sleep(1.0)
    sky.hidden = True
    time.sleep(0.5)
    assert "open loop" in g.status()["phase"]
    assert sim.cps["az"] > 0                             # still tracking at the base rate
    st = wait_state(g, ("failed",), timeout_s=5)
    assert "lost" in st["message"] and not jog.track_active()


def test_open_loop_runs_calibrated_rates(rig):
    g, _, sim, _ = rig
    calibrate(g)
    g.track("open")
    deadline = time.monotonic() + 10
    while g.status()["phase"] != "open loop" and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.3)
    assert sim.cps["az"] / CPD["az"] == pytest.approx(g.cal["rates_dps"]["az"], rel=1e-3)
    assert sim.cps["alt"] / CPD["alt"] == pytest.approx(g.cal["rates_dps"]["alt"], rel=1e-3)


def test_track_needs_calibration(rig):
    g, _, _, _ = rig
    with pytest.raises(GuideError, match="calibrate"):
        g.track()


# ---- persistence and HTTP ----

def test_calibration_saved_and_reloaded(tmp_path):
    g, jog, _, _ = make_rig(save_dir=tmp_path)
    try:
        calibrate(g)
        assert len(list(tmp_path.glob("guide_cal_*.json"))) == 1
        g2 = Guide(jog, lambda: {"found": False}, FAST, save_dir=tmp_path)
        assert g2.cal["J"] == g.cal["J"]
        g.track("closed")
        time.sleep(1.0)
        g.stop()
        assert len(list(tmp_path.glob("guide_track_*.csv"))) == 1
    finally:
        jog.close()


def _req(base, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_guide_endpoints():
    g, jog, _, _ = make_rig()
    srv = CameraServer(SyntheticSource(), "127.0.0.1", 0, mount=jog)
    srv.guide = g
    srv.start()
    try:
        base = f"http://127.0.0.1:{srv.address[1]}"
        assert _req(base, "/api/status")[1]["guide"] is True
        assert _req(base, "/api/guide")[1]["state"] == "idle"
        assert _req(base, "/api/guide/track", {"mode": "closed"})[0] == 409   # not calibrated
        assert _req(base, "/api/guide/track", {"mode": "sideways"})[0] == 400
        code, st = _req(base, "/api/guide/calibrate", {})
        assert code == 200 and st["state"] == "calibrating"
        assert _req(base, "/api/guide/stop", {})[1]["state"] in ("failed", "stopped", "done")
    finally:
        srv.stop()
        jog.close()


def test_calibration_rejects_target_that_ignores_the_mount(rig):
    g, _, _, sky = rig
    sky.p0 = (1296.0, 972.0)
    J_TRUE_saved = [row[:] for row in J_TRUE]
    try:
        for row in J_TRUE:                               # the "target" doesn't move with the mount
            row[0] = row[1] = 0.0
        g.calibrate()
        st = wait_state(g, ("done", "failed"))
        assert st["state"] == "failed" and "without moving the image" in st["message"]
        assert g.cal is None
    finally:
        for i, row in enumerate(J_TRUE_saved):
            J_TRUE[i][:] = row


def test_view_switched_to_raw_and_restored(rig):
    g, _, _, _ = rig
    view = {"v": "fast"}
    seen = []
    g.view = (lambda: view["v"], lambda v: (seen.append(v), view.update(v=v)))
    calibrate(g)
    assert seen == ["raw", "fast"] and view["v"] == "fast"


def test_calibration_takes_up_slack():
    g, jog, _, _ = make_rig(slack_deg={"az": 0.1, "alt": 0.02})
    try:
        cal = calibrate(g)
        for i in (0, 1):
            for j in (0, 1):
                assert cal["J"][i][j] == pytest.approx(J_TRUE[i][j], rel=0.06, abs=80)
        assert 0.04 < cal["slack_deg"]["az"] < 0.1           # half the slack + 25 px
        assert jog.last_dir == {"az": 1, "alt": 1}
    finally:
        g.stop(); jog.close()


def test_tracking_with_slack_holds_target():
    g, jog, sim, sky = make_rig(slack_deg={"az": 0.1, "alt": 0.02})
    try:
        calibrate(g)
        g.track("closed")
        wait_until = time.monotonic() + 15
        while g.status()["phase"] != "holding" and time.monotonic() < wait_until:
            time.sleep(0.05)
        time.sleep(4.0)
        t = g.status()["tracking"]["target"]
        x, y, _ = sky.pixel()
        assert math.hypot(x - t[0], y - t[1]) < 15
    finally:
        g.stop(); jog.close()


# ---- spiral search ----

def test_spiral_stopped_by_stop_stays_put(rig):
    g, jog, sim, _ = rig
    g.spiral(step_deg=0.05, speed_dps=0.1, max_radius_deg=0.5)
    time.sleep(1.2)
    assert g.status()["state"] == "searching" and "leg" in g.status()["phase"]
    assert any(sim.cps.values())
    jog.stop()                                           # the pad's ■
    st = wait_state(g, ("stopped", "failed"), timeout_s=5)
    assert st["state"] == "stopped" and "where you pressed" in st["message"], st
    assert sim.cps == {"az": 0.0, "alt": 0.0}
    pos = dict(jog.pos.degrees)
    time.sleep(0.5)
    assert jog.pos.degrees == pos                        # stayed there


def test_spiral_runs_out_and_returns_to_start(rig):
    g, jog, sim, _ = rig
    start = dict(jog.pos.degrees)
    seen = []
    g.spiral(step_deg=0.05, speed_dps=0.2, max_radius_deg=0.1)
    deadline = time.monotonic() + 30
    while g.status()["state"] == "searching" and time.monotonic() < deadline:
        seen.append(dict(jog.pos.degrees))
        time.sleep(0.05)
    st = g.status()
    assert st["state"] == "stopped" and "back at the start" in st["message"], st
    assert max(abs(p["az"] - start["az"]) for p in seen) > 0.04      # it went out
    for a in AXES:
        assert jog.pos.degrees[a] == pytest.approx(start[a], abs=0.02)


def test_spiral_rejects_bad_values(rig):
    g, _, _, _ = rig
    with pytest.raises(ValueError):
        g.spiral(step_deg=10)
    with pytest.raises(ValueError):
        g.spiral(step_deg=1, max_radius_deg=0.5)


# ---- sky model: open loop, closed-loop feed-forward, lock, rate log, re-acquire ----

def make_sky_rig(tmp_path, params=None):
    """A rig whose fake sky model moves the target at exactly R_TRUE (encoder °/s), with
    the plate scale SCALE, so the model image J equals J_TRUE at alt 40°."""
    p = params or GuideParams(**{**FAST.__dict__, "rate_log_s": 2.0, "sky_rate_dt_s": 1.0})
    g, jog, sim, sky = make_rig(p, save_dir=tmp_path)
    t0 = time.time()
    g.sky = lambda name, t: (100.0 + R_TRUE["az"] * (t - t0), ALT_DEG + R_TRUE["alt"] * (t - t0))
    g.scale = SCALE
    return g, jog, sim, sky


def test_sky_open_loop_holds_target(tmp_path):
    g, jog, sim, sky = make_sky_rig(tmp_path)
    try:
        g.track("sky")
        time.sleep(1.0)
        x0, y0, _ = sky.pixel()
        time.sleep(4.0)
        x1, y1, _ = sky.pixel()
        assert math.hypot(x1 - x0, y1 - y0) < 8                     # ~no drift
        assert g.status()["tracking"]["mode"] == "sky"
    finally:
        g.stop(); jog.close()
    assert list(tmp_path.glob("guide_sky_*.csv")) and (tmp_path / "openloop_runs.jsonl").exists()


def test_closed_loop_sky_feedforward_lock_and_rate_log(tmp_path):
    g, jog, sim, sky = make_sky_rig(tmp_path)
    try:
        calibrate(g)
        g.track("closed")
        time.sleep(6.0)
        st = g.status()
        assert st["tracking"]["feed_forward"] == "sky" and st["phase"] == "holding"
        assert st["lock"] and st["lock"]["same_zero"]
        recs = [json.loads(l) for l in open(tmp_path / "rates_log.jsonl")]
        assert recs and recs[-1]["enc_over_sky"]["az"] == pytest.approx(1.0, abs=0.1)
        assert json.loads((tmp_path / "position.json").read_text())["frame"] == jog.frame_id
    finally:
        g.stop(); jog.close()


def test_reacquire_after_moving_away(tmp_path):
    g, jog, sim, sky = make_sky_rig(tmp_path)
    try:
        calibrate(g)
        g.track("closed")
        time.sleep(4.0)
        assert g.lock is not None
        g.stop()
        for _ in range(4):                                  # slew ~0.08° away in az
            jog.jog("az", 1, 0.1); time.sleep(0.2)
        jog.stop()
        time.sleep(1.0)
        g.reacquire()
        st = wait_state(g, ("tracking", "failed"), timeout_s=30)
        deadline = time.monotonic() + 20
        while g.status()["phase"] != "holding" and time.monotonic() < deadline:
            time.sleep(0.1)
        st = g.status()
        assert st["state"] == "tracking" and st["phase"] == "holding", st
        assert st["tracking"].get("target") is not None
    finally:
        g.stop(); jog.close()
    assert (tmp_path / "reacquire_log.jsonl").exists()


def test_lock_translates_across_encoder_rezero():
    g = Guide.__new__(Guide)
    g.mount = type("M", (), {"frame_id": "new"})()
    g.lock = {"frame": "old", "deg": {"az": 5.0, "alt": -2.0}}
    g.prev_position = {"frame": "old", "deg": {"az": 4.5, "alt": -2.5}}
    assert g._lock_in_frame() == {"az": 0.5, "alt": 0.5}
    g.prev_position = {"frame": "other", "deg": {"az": 0, "alt": 0}}
    with pytest.raises(GuideError, match="re-zeroed"):
        g._lock_in_frame()


def test_target_brightness_compared_per_exposure_and_gain():
    g = Guide.__new__(Guide)
    g.p = FAST
    g.lock = {"flux": 150000.0, "exposure_us": 50000, "gain": 5.0}
    assert g._is_target({"flux": 6000.0, "exposure_us": 10000, "gain": 1.0})     # same object, 10 ms/g1
    assert not g._is_target({"flux": 1000.0, "exposure_us": 10000, "gain": 1.0})  # 6x fainter
    g.lock = {"flux": 150000.0}                                                   # old lock: raw flux
    assert not g._is_target({"flux": 6000.0, "exposure_us": 10000, "gain": 1.0})


def test_status_is_json_with_numpy_sky(tmp_path):
    import numpy as np
    g, jog, sim, sky = make_sky_rig(tmp_path)
    try:
        fake = g.sky
        g.sky = lambda n, t: tuple(np.float64(v) for v in fake(n, t))
        calibrate(g)
        g.track("closed")
        time.sleep(4.0)
        json.dumps(g.status())
    finally:
        g.stop(); jog.close()


def test_predict_other_target_and_center_offset():
    g = Guide.__new__(Guide)
    g.mount = type("M", (), {"frame_id": "f"})()
    g.cal, g.scale = None, None                       # no image model: no pixel correction
    g.lock = {"frame": "f", "deg": {"az": 10.0, "alt": 5.0}, "target": "saturn",
              "sky": [240.0, 35.0], "x": None, "y": None}
    g.sky = lambda name, t: {"saturn": (241.0, 34.5), "betelgeuse": (120.0, 48.0)}[name]
    assert g._predict("saturn", 0) == pytest.approx({"az": 11.0, "alt": 4.5})
    assert g._predict("betelgeuse", 0) == pytest.approx({"az": 10.0 - 120.0, "alt": 18.0})
    # with an image model, a lock off-center shifts the prediction to center the target
    g.cal, g.scale = {"J": J_TRUE}, SCALE
    g.lock.update(x=1295.5 + 100.0, y=971.5)
    p = g._predict("saturn", 0)
    Jm = g._model_J(34.5)
    moved = [Jm[0][0] * (p["az"] - 11.0) + Jm[0][1] * (p["alt"] - 4.5),
             Jm[1][0] * (p["az"] - 11.0) + Jm[1][1] * (p["alt"] - 4.5)]
    assert moved == pytest.approx([-100.0, 0.0], abs=1e-6)



# ---- engagement policy ----

@pytest.mark.parametrize("direction,wait_s", [(1, 6.0), (-1, 10.0)])
def test_nudge_moves_hold_point_without_reversing(rig, direction, wait_s):
    # Forward (+az, the tracking direction) the loop speeds up; backward it can only slow
    # az to its floor and let the sky carry the image, so it takes longer: the price of
    # never reversing.
    g, jog, sim, sky = rig
    calibrate(g)
    g.track("closed")
    deadline = time.monotonic() + 10
    while g.status()["phase"] != "holding" and time.monotonic() < deadline:
        time.sleep(0.05)
    t0 = g.status()["tracking"]["target"]
    n_sent = len(sim.sent)
    for _ in range(10):                                  # 10 heartbeats: 0.02° of az
        g.nudge("az", direction)
        time.sleep(0.2)
    time.sleep(wait_s)
    t1 = g.status()["tracking"]["target"]
    J = g._J_now
    want = [t0[0] + J[0][0] * 0.02 * direction, t0[1] + J[1][0] * 0.02 * direction]
    assert t1 == pytest.approx(want, abs=2.0)            # the hold point moved as asked
    x, y, _ = sky.pixel()
    assert math.hypot(x - t1[0], y - t1[1]) < 20         # and the loop followed it
    assert min(_commanded(sim, "az", n_sent)) > 0         # never reversed or stopped
    g.stop()
    with pytest.raises(GuideError):                       # not holding: the page jogs instead
        g.nudge("az", 1)


def test_closed_loop_never_stops_a_one_way_axis(rig):
    g, jog, sim, sky = rig
    calibrate(g)
    n_sent = len(sim.sent)
    g.track("closed")
    time.sleep(2.0)
    sky.set_drift([d * 0.2 for d in DRIFT])              # the sky slows: the loop must slow down
    time.sleep(4.0)
    for a in AXES:
        cmd = [v / CPD[a] for v in _commanded(sim, a, n_sent)]
        floor = g.p.min_speed_frac * abs(g.cal["rates_dps"][a])
        assert min(cmd) >= floor * 0.99, (a, min(cmd), floor)


def test_sky_open_loop_never_stops_and_reverses_once(tmp_path):
    p = GuideParams(**{**FAST.__dict__, "sky_rate_dt_s": 0.5, "open_loop_poll_s": 0.6})
    g, jog, sim, sky = make_sky_rig(tmp_path, p)
    try:
        t0 = time.time() + 2.0                            # altitude rate changes sign at t0
        g.sky = lambda name, t: (100.0 + 0.003 * (t - t0), 40.0 + 0.0005 * (t - t0) ** 2)
        n_sent = len(sim.sent)
        g.track("sky")
        time.sleep(5.0)
        alt = _commanded(sim, "alt", n_sent)
        assert alt and all(v != 0 for v in alt)            # never stopped
        signs = [v > 0 for v in alt]
        assert sum(1 for a, b in zip(signs, signs[1:]) if a != b) == 1     # one reversal
        assert len(g.status()["tracking"].get("reversals", [])) == 1
    finally:
        g.stop(); jog.close()


# ---- spiral in sky coordinates, stale locks ----

def test_spiral_in_sky_coordinates_follows_the_sky(tmp_path):
    g, jog, sim, sky = make_sky_rig(tmp_path)
    try:
        n_sent = len(sim.sent)
        g.spiral(step_deg=0.05, speed_dps=0.1, max_radius_deg=0.1, target="saturn")
        st = wait_state(g, ("stopped", "failed"), timeout_s=30)
        assert st["state"] == "stopped", st
        # During the first leg (az +), alt runs at the sky's rate, not 0.
        first_az = next(i for i, l in enumerate(sim.sent[n_sent:]) if l.startswith("SPEED az"))
        alt_after = [l for l in sim.sent[n_sent + first_az:] if l.startswith("SPEED alt")]
        assert alt_after and float(alt_after[0].split()[2]) == pytest.approx(R_TRUE["alt"] * CPD["alt"], rel=0.05)
    finally:
        g.stop(); jog.close()


def test_lock_staleness():
    g = Guide.__new__(Guide)
    g.p = FAST
    g.lock = {"t": time.time()}
    g.path_since_lock = 1.0
    assert not g.lock_stale()
    g.path_since_lock = 6.0                               # far travel since the lock
    assert g.lock_stale()
    g.path_since_lock, g.lock = 0.0, {"t": time.time() - 3600}   # old
    assert g.lock_stale()
    g.lock = None
    assert g.lock_stale()


def test_path_since_lock_is_recorded(tmp_path):
    g, jog, sim, sky = make_sky_rig(tmp_path)
    try:
        calibrate(g)
        g.track("closed")
        time.sleep(4.0)
        g.stop()
        assert g.lock is not None
        p0 = g.path_since_lock
        for _ in range(5):                                # 0.1° of az by hand
            jog.jog("az", 1, 0.1); time.sleep(0.2)
        jog.stop(); time.sleep(1.5)
        assert g.path_since_lock - p0 == pytest.approx(0.1, abs=0.03)
        rec = json.loads((tmp_path / "position.json").read_text())
        assert rec["lock_t"] == g.lock["t"] and rec["path_since_lock"] == pytest.approx(g.path_since_lock, abs=0.02)
    finally:
        g.stop(); jog.close()
