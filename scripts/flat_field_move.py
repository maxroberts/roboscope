"""Flat-field calibration, mount side: move to an offset from the start. MOVES THE MOUNT.

Summary:
    Runs ON THE 3B+, through the camera hub's mount API (/api/mount/jog, the page's
    steering tool); called once per position by scripts/flat_field_run.sh. Offsets are
    small (the default grid spans +-0.3 deg az, +-0.2 deg alt).

Details:
    The start position is recorded in /tmp/ff_start.json on the first call (the run
    script deletes it first). Jogs one axis at a time at SPEED (0.02 deg/s within 0.03
    deg of the goal, so coast doesn't overshoot), with 0.2 s heartbeats; the hub stops
    an axis 0.6 s after the last one, so if this script dies the mount stops. Stops
    within TOL of the goal, then waits SETTLE.
    Safety: refuses goals more than GUARD_DEG from the start, and stops both axes and
    exits non-zero if either axis is ever further than that. The hub's steering tool
    has the firmware soft limits lifted (user's choice for the page), so this guard is
    what bounds the motion; it is far inside the 10 deg test-motion rule.

Usage (on the 3B+): python3 flat_field_move.py DAZ DALT   (degrees from the start)
"""
import json
import os
import sys
import time
import urllib.request

B = "http://127.0.0.1:47623"
SPEED, TOL, SETTLE, GUARD_DEG = 0.1, 0.006, 1.5, 0.5
START = "/tmp/ff_start.json"


def req(path, body=None):
    """GET (body None) or POST JSON to the hub; returns the decoded JSON reply."""
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(B + path, data, {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=10))


def pos():
    """Current mount position {"az", "alt"} in mount degrees."""
    return req("/api/mount")["degrees"]


if not os.path.exists(START):
    json.dump(pos(), open(START, "w"))
start = json.load(open(START))
goal = {"az": start["az"] + float(sys.argv[1]), "alt": start["alt"] + float(sys.argv[2])}
if any(abs(goal[a] - start[a]) > GUARD_DEG for a in goal):
    sys.exit(f"goal {goal} beyond the guard")
try:
    for axis in ("az", "alt"):
        while True:
            p = pos()
            if any(abs(p[a] - start[a]) > GUARD_DEG for a in p):
                raise RuntimeError(f"guard tripped at {p}")
            err = goal[axis] - p[axis]
            if abs(err) <= TOL:
                break
            # Slow down near the goal so coast doesn't overshoot.
            speed = SPEED if abs(err) > 0.03 else 0.02
            req("/api/mount/jog", {"axis": axis, "direction": 1 if err > 0 else -1,
                                   "speed": speed})
            time.sleep(0.2)
        req("/api/mount/stop", {"axis": axis})
        time.sleep(0.5)
finally:
    req("/api/mount/stop", {})
time.sleep(SETTLE)
p = pos()
print(f"at {p} (offset az {p['az'] - start['az']:+.3f} alt {p['alt'] - start['alt']:+.3f})")
