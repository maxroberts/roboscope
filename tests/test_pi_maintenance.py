"""Tests of the Pis' OS-maintenance check (hardware/*/rootfs/usr/local/lib/roboscope/).

Details:
    maintenance-ok.py is ExecCondition= for the maintenance units on both Pis: exit 0
    lets a run go ahead, 1 skips it while the telescope is in use. Checks:
      - the camera_pi and host_pi copies of the script and the drop-in are identical;
      - against a real CameraServer (synthetic source): exit 0 while it is idle, 1 while
        it is in use, 0 when nothing answers (fail open);
      - asking with /api/status?passive=1 doesn't count as activity (so the check
        doesn't wake the server from idle mode).
"""

import subprocess
import sys
import time
from pathlib import Path

import pytest

import roboscope.camera.server as server_mod
from roboscope.camera.server import CameraServer
from roboscope.camera.sources import CameraSettings, SyntheticSource

ROOT = Path(__file__).parents[1] / "hardware"
FILES = ("maintenance-ok.py", "maintenance-dropin.conf")


@pytest.mark.parametrize("name", FILES)
def test_both_pis_get_the_same_file(name):
    a = (ROOT / "camera_pi/rootfs/usr/local/lib/roboscope" / name).read_bytes()
    b = (ROOT / "host_pi/rootfs/usr/local/lib/roboscope" / name).read_bytes()
    assert a == b


def check(url: str) -> int:
    script = ROOT / "camera_pi/rootfs/usr/local/lib/roboscope/maintenance-ok.py"
    return subprocess.run([sys.executable, str(script)], capture_output=True, timeout=20,
                          env={"ROBOSCOPE_STATUS_URL": url}).returncode


def test_check_skips_while_in_use_and_fails_open(monkeypatch):
    monkeypatch.setattr(server_mod, "IDLE_AFTER_S", 0.3)
    srv = CameraServer(SyntheticSource(), "127.0.0.1", 0, CameraSettings(exposure_ms=5.0)).start()
    url = f"http://127.0.0.1:{srv.address[1]}/api/status?passive=1"
    try:
        srv.last_activity = time.monotonic()                   # in use
        deadline = time.monotonic() + 5
        while srv.idle and time.monotonic() < deadline:
            time.sleep(0.05)
        assert check(url) == 1
        srv.last_activity -= 10                                # nobody for a while
        while not srv.idle and time.monotonic() < deadline + 5:
            time.sleep(0.05)
        t_before = srv.last_activity
        assert check(url) == 0
        assert srv.last_activity == t_before                   # passive: no wake-up
    finally:
        srv.stop()
    assert check("http://127.0.0.1:9/api/status?passive=1") == 0   # nothing there
