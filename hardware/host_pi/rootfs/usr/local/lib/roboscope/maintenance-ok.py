"""roboscope: may OS maintenance run now? Exit 0 = yes, 1 = skip this run (telescope in use).

Deployed from the roboscope repo (hardware/camera_pi/rootfs and hardware/host_pi/rootfs,
identical copies; tests/test_pi_maintenance.py checks they match). Edit it there, not on
the Pi.

Used as ExecCondition= by the maintenance units (apt-daily, apt-daily-upgrade, man-db,
e2scrub_all, fstrim, dpkg-db-backup, logrotate) through the drop-in
maintenance-dropin.conf, which provision.sh links into each unit's .d folder. systemd
skips the run (not a failure) when this exits 1-254; the unit's timer fires again at
its next time (daily for most).

It asks the local camera server (the Zero's camera server, or the hub on the 3B+) for
/api/status?passive=1 (passive: the question itself doesn't count as activity, so it
doesn't wake the server from idle mode). The telescope counts as in use while the
server is not idle, i.e. it had a request or an open stream in the last 30 s. If the
server doesn't answer, maintenance runs (fail open, so updates are never stuck off).
A browser tab left streaming all day therefore postpones maintenance all day.
"""
import json
import os
import sys
import urllib.request

# ROBOSCOPE_STATUS_URL overrides it (used by the tests).
URL = os.environ.get("ROBOSCOPE_STATUS_URL", "http://127.0.0.1:47623/api/status?passive=1")

try:
    with urllib.request.urlopen(URL, timeout=5) as r:
        idle = json.load(r).get("idle")
except Exception as e:                       # server down or not ours: don't block updates
    print(f"roboscope: camera server not answering ({e}); maintenance runs", file=sys.stderr)
    sys.exit(0)
if idle is False:
    print("roboscope: telescope in use (camera server not idle); skipping this run",
          file=sys.stderr)
    sys.exit(1)
sys.exit(0)
