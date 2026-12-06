"""Tests of the hub's goto: run_goto, MountJog.goto, /api/mount/goto, and HubMount.

Details:
    Uses `SimulatedController` behind a real `MotorController`, so no hardware is
    needed. The simulator has no coast or backlash, so these check the logic, not
    real-world accuracy:
      - run_goto reaches the target within tolerance, and every axis's last motion is in
        the approach direction (+), including after a target that needs a reversal;
      - MountJog.goto: the travel window (anchor at the first goto, refusal outside it,
        re-anchor after a jog), firmware limits set during and lifted after,
        refusals (uncalibrated, already running);
      - a stop or jog from the page cancels a running goto and stops the mount;
      - a firmware event (limit) fails the goto, but a note (bump) doesn't;
      - the HTTP endpoint, CameraClient.mount_goto, and HubMount as
        AlignmentSession's mount.
"""

import json
import threading
import time
import urllib.request

import pytest

from roboscope.align import HubMount, MountAngles
from roboscope.camera.client import CameraClient, CameraError
from roboscope.camera.server import CameraServer
from roboscope.camera.sources import SyntheticSource
from roboscope.mount.controller import ControllerError, MotorController, SimulatedController
from roboscope.mount.goto import GotoParams, run_goto
from roboscope.mount.jog import UNLIMITED_COUNTS, MountJog

CPD = {"az": 3085.0, "alt": 4230.0}
# Faster than the defaults so the tests run in seconds; nudge·lead < tolerance holds.
FAST = GotoParams(slew_dps=2.0, approach_dps=0.5, nudge_dps=0.05,
                  approach_deg={"az": 0.2, "alt": 0.2}, settle_s=0.05)


def last_speeds(sim):
    """The last non-zero SPEED command per axis (counts/s), from what the sim received."""
    out = {}
    for line in sim.sent:
        p = line.split()
        if p[0] == "SPEED" and float(p[2]) != 0:
            out[p[1]] = float(p[2])
    return out


def make_jog(sim=None, **kw):
    sim = sim or SimulatedController()
    jog = MountJog(lambda: MotorController(sim, counts_per_degree=CPD), poll_s=0.05,
                   goto_params=FAST, **kw)
    deadline = time.monotonic() + 5
    while jog.pos is None and time.monotonic() < deadline:
        time.sleep(0.02)
    return jog, sim


def wait_goto(jog, timeout_s=20):
    deadline = time.monotonic() + timeout_s
    while jog.status()["goto"]["state"] == "running":
        assert time.monotonic() < deadline, "goto didn't end"
        time.sleep(0.05)
    return jog.status()["goto"]


@pytest.fixture
def jog():
    j, sim = make_jog()
    yield j, sim
    j.close()


@pytest.mark.parametrize("target", [{"az": 0.6, "alt": 0.4}, {"az": -0.5, "alt": -0.3}])
def test_run_goto_reaches_target_approaching_from_plus(target):
    sim = SimulatedController()
    mc = MotorController(sim, counts_per_degree=CPD)
    try:
        phases = []
        err = run_goto(mc, target, FAST, on_phase=phases.append)
        assert all(abs(e) <= FAST.tolerance_deg for e in err.values()), err
        assert phases[:2] == ["slew", "approach"]
        assert all(v > 0 for v in last_speeds(sim).values())       # final motion is +
        if target["az"] < 0:                                       # needed a reversal
            assert any(line.startswith("SPEED az -") for line in sim.sent)
        assert sim.cps == {"az": 0.0, "alt": 0.0}
    finally:
        mc.close()


def test_bump_note_does_not_fail_run_goto():
    sim = SimulatedController()
    mc = MotorController(sim, counts_per_degree=CPD)
    try:
        threading.Timer(0.2, sim._emit, ["EVT bump alt delta=-30 motor off"]).start()
        err = run_goto(mc, {"az": 0.6, "alt": 0.4}, FAST)
        assert all(abs(e) <= FAST.tolerance_deg for e in err.values()), err
        assert mc.events == ["EVT bump alt delta=-30 motor off"]
    finally:
        mc.close()


def test_goto_window_and_limits(jog):
    j, sim = jog
    j.goto(0.5, 0.3)
    assert j.anchor == {"az": 0.0, "alt": 0.0}
    lim = round(j.limit_deg * CPD["az"])
    assert sim.lim["az"] == (-lim, lim)                          # firmware window during
    g = wait_goto(j)
    assert g["state"] == "done" and abs(g["error_deg"]["az"]) <= FAST.tolerance_deg
    assert sim.lim["az"] == (-UNLIMITED_COUNTS, UNLIMITED_COUNTS)   # lifted after
    usable = j.limit_deg - 1.0
    with pytest.raises(ValueError, match="window"):
        j.goto(usable + 0.1, 0)                                  # target outside
    with pytest.raises(ValueError, match="approach start"):
        j.goto(-usable + 0.1, 0)                                 # its pre-point outside
    assert j.anchor == {"az": 0.0, "alt": 0.0}                   # anchor kept


def test_jog_reanchors_and_cancels(jog):
    j, sim = jog
    j.goto(2.0, 0.0)
    time.sleep(0.3)
    j.jog("alt", 1, 0.2)                                         # manual move wins
    assert j.status()["goto"]["state"] in ("running", "cancelled")
    assert sim.cps["az"] == 0
    g = wait_goto(j)
    assert g["state"] == "cancelled" and "jog" in g["message"]
    assert j.anchor is None                                      # next goto re-anchors
    assert sim.lim["az"] == (-UNLIMITED_COUNTS, UNLIMITED_COUNTS)
    j.stop()


def test_stop_cancels_goto(jog):
    j, sim = jog
    j.goto(2.0, 1.0)
    time.sleep(0.3)
    j.stop()
    assert sim.cps == {"az": 0.0, "alt": 0.0}
    n = len(sim.sent)
    g = wait_goto(j)
    assert g["state"] == "cancelled"
    time.sleep(0.2)
    assert not any(l.startswith("SPEED") for l in sim.sent[n:])  # nothing more sent


def test_goto_refusals():
    j, sim = make_jog(SimulatedController(calibrated=False))
    try:
        with pytest.raises(ControllerError, match="not calibrated"):
            j.goto(0.5, 0)
        j.calibrate()
        j.goto(1.0, 0)
        with pytest.raises(ControllerError, match="already running"):
            j.goto(0.5, 0)
        with pytest.raises(ValueError):
            j.goto(float("nan"), 0)
        wait_goto(j)
    finally:
        j.close()


def test_firmware_event_fails_goto(jog):
    j, sim = jog
    j.goto(1.0, 0.0)
    time.sleep(0.2)
    sim.lim["az"] = (-100, round(0.3 * CPD["az"]))             # a limit the goto hits
    g = wait_goto(j)
    assert g["state"] == "failed" and "limit" in g["message"]
    assert sim.cps == {"az": 0.0, "alt": 0.0}


def test_http_client_and_hub_mount():
    j, sim = make_jog()
    srv = CameraServer(SyntheticSource(), "127.0.0.1", 0, mount=j).start()
    client = CameraClient(f"http://127.0.0.1:{srv.address[1]}")
    try:
        g = client.mount_goto(0.4, 0.2)
        assert g["state"] == "done"
        with pytest.raises(CameraError, match="HTTP 400"):
            client.mount_goto(50, 0)
        r = urllib.request.Request(client.base_url + "/api/mount/goto", json.dumps({"az": 1}).encode(),
                                   {"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as e:       # missing "alt"
            urllib.request.urlopen(r)
        assert e.value.code == 400
        m = HubMount(client)
        m.goto(MountAngles(-0.3, 0.5))
        p = m.position()
        assert p.az_deg == pytest.approx(-0.3, abs=FAST.tolerance_deg)
        assert p.alt_deg == pytest.approx(0.5, abs=FAST.tolerance_deg)
    finally:
        srv.stop()


def test_goto_approach_direction_per_axis(jog):
    # Engagement policy: a goto can finish each axis in the target's tracking direction.
    j, sim = jog
    j.goto(0.5, -0.3, approach={"az": 1, "alt": -1})
    g = wait_goto(j)
    assert g["state"] == "done", g
    sp = last_speeds(sim)
    assert sp["az"] > 0 and sp["alt"] < 0                      # final motion per axis
    assert j.last_dir == {"az": 1, "alt": -1}
    with pytest.raises(ValueError):
        j.goto(0.1, 0.1, approach={"az": 2})
