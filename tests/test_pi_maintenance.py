"""Tests of the Pis' OS-maintenance check (hardware/*/rootfs/usr/local/lib/roboscope/).

Details:
    maintenance-ok.py is ExecCondition= for the maintenance units on both Pis: exit 0
    lets a run go ahead, 1 skips it while the telescope is in use. Checks:
      - the camera_pi and host_pi copies of the script and the drop-in are identical;
      - against a real CameraServer (synthetic source): exit 0 while it is idle, 1 while
        it is in use, 0 when nothing answers (fail open);
      - asking with /api/status?passive=1 doesn't count as activity (so the check
        doesn't wake the server from idle mode).
    OS upgrades (manual since 2026-11-29, scripts/upgrade_pis.sh):
      - both Pis' 20auto-upgrades turn the automatic update and upgrade off;
      - upgrade-age.py (identical on both Pis) prints the days since the stamp, with a
        WARNING past 30 days or when no upgrade is recorded;
      - server.os_upgrade_days and the status: empty off a Pi; on a "Pi" the days or
        None; the hub's status also carries the upstream Zero's value.
    The page's Upgrade OS button:
      - roboscope-os-upgrade (the root command; identical on both Pis) parses, refuses
        any argument but start/run, and refuses to run as non-root (its real work was
        checked on the Pis);
      - server.os_upgrade_state: {} off a Pi; "none", "running" (live pid),
        "interrupted" (pid gone), "done" with the log tail and days;
      - start_os_upgrade_here maps the command's exits to "started", "already
        running" and failure messages (with a hint when sudo wants a password);
      - /api/os_upgrade: {} and 409 off a Pi; on the hub, GET and POST merge this
        Pi's and the Zero's answers, GET refreshes the Zero's upgrade age in the
        status, and an unreachable Zero is reported as such.
"""

import subprocess
import sys
import time
from pathlib import Path

import pytest

import roboscope.camera.server as server_mod
from roboscope.camera.server import CameraServer
from roboscope.camera.sources import CameraSettings, RemoteSource, SyntheticSource

ROOT = Path(__file__).parents[1] / "hardware"
FILES = ("maintenance-ok.py", "maintenance-dropin.conf", "upgrade-age.py")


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


@pytest.mark.parametrize("pi", ("camera_pi", "host_pi"))
def test_automatic_upgrades_are_off(pi):
    text = (ROOT / pi / "rootfs/etc/apt/apt.conf.d/20auto-upgrades").read_text()
    assert 'Update-Package-Lists "0"' in text and 'Unattended-Upgrade "0"' in text


def upgrade_age(stamp) -> str:
    script = ROOT / "camera_pi/rootfs/usr/local/lib/roboscope/upgrade-age.py"
    return subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                          timeout=20, env={"ROBOSCOPE_UPGRADE_STAMP": str(stamp)},
                          check=True).stdout


def test_upgrade_age_message(tmp_path):
    import os

    stamp = tmp_path / "last-os-upgrade"
    assert upgrade_age(stamp).startswith("WARNING: no OS upgrade recorded")
    stamp.touch()
    os.utime(stamp, (time.time() - 5 * 86400,) * 2)
    assert upgrade_age(stamp).startswith("5 days since the last OS upgrade")
    os.utime(stamp, (time.time() - 45 * 86400,) * 2)
    assert upgrade_age(stamp).startswith("WARNING: 45 days")


def test_os_upgrade_days_in_status(tmp_path, monkeypatch):
    import socket

    monkeypatch.setattr(server_mod, "PI_MODEL", tmp_path / "absent")
    assert server_mod.os_upgrade_days() == {}                 # not a Pi: nothing to say
    model = tmp_path / "model"
    model.write_text("Raspberry Pi 3 Model B Plus Rev 1.3")
    monkeypatch.setattr(server_mod, "PI_MODEL", model)
    host = socket.gethostname()
    assert server_mod.os_upgrade_days(tmp_path / "none") == {host: None}
    stamp = tmp_path / "stamp"
    stamp.touch()
    assert server_mod.os_upgrade_days(stamp) == {host: 0.0}
    # The hub's status adds the upstream's value (here faked as another host's).
    monkeypatch.setattr(server_mod, "os_upgrade_days", lambda: {"zero": 40.0})
    up = CameraServer(SyntheticSource(), "127.0.0.1", 0, CameraSettings(exposure_ms=5.0)).start()
    try:
        remote = RemoteSource(f"http://127.0.0.1:{up.address[1]}")
        remote.info()                          # the hub reads the upstream's value here
        monkeypatch.setattr(server_mod, "os_upgrade_days", lambda: {"hub": 2.0})
        hub = CameraServer(remote, "127.0.0.1", 0, CameraSettings(exposure_ms=5.0)).start()
        try:
            st = hub.status()
            assert st["os_upgrade_days"] == {"hub": 2.0, "zero": 40.0}
            assert st["os_upgrade_warn_days"] == 30
        finally:
            hub.stop()
    finally:
        up.stop()


# ---- the page's OS-upgrade button (roboscope-os-upgrade, server /api/os_upgrade) ----

UPGRADE_CMD = "usr/local/sbin/roboscope-os-upgrade"


def test_upgrade_command_same_on_both_pis_and_refuses_other_arguments():
    a = ROOT / "camera_pi/rootfs" / UPGRADE_CMD
    assert a.read_bytes() == (ROOT / "host_pi/rootfs" / UPGRADE_CMD).read_bytes()
    subprocess.run(["bash", "-n", str(a)], check=True)
    # sudo lets the user pass any arguments: only start and run are accepted.
    for args in ([], ["--help"], ["run; rm -rf /"]):
        assert subprocess.run(["bash", str(a), *args], capture_output=True).returncode == 64
    if subprocess.run(["id", "-u"], capture_output=True, text=True).stdout.strip() != "0":
        assert subprocess.run(["bash", str(a), "start"], capture_output=True).returncode == 1


def fake_pi(tmp_path, monkeypatch):
    model = tmp_path / "model"
    model.write_text("Raspberry Pi 3 Model B Plus Rev 1.3")
    monkeypatch.setattr(server_mod, "PI_MODEL", model)


def test_os_upgrade_state(tmp_path, monkeypatch):
    import json
    import os
    import socket

    state, log_file, stamp = tmp_path / "state.json", tmp_path / "log", tmp_path / "stamp"
    monkeypatch.setattr(server_mod, "PI_MODEL", tmp_path / "absent")
    assert server_mod.os_upgrade_state(state, log_file, stamp) == {}      # not a Pi
    fake_pi(tmp_path, monkeypatch)
    host = socket.gethostname()
    assert server_mod.os_upgrade_state(state, log_file, stamp) == {
        host: {"state": "none", "log": [], "days": None}}
    log_file.write_text("".join(f"line {i}\n" for i in range(20)))
    state.write_text(json.dumps({"state": "running", "pid": os.getpid(), "started": 1,
                                 "finished": None, "reboot_needed": False}))
    st = server_mod.os_upgrade_state(state, log_file, stamp)[host]
    assert st["state"] == "running" and st["log"] == [f"line {i}" for i in range(8, 20)]
    state.write_text(json.dumps({"state": "running", "pid": 2 ** 22 + 1, "started": 1}))
    assert server_mod.os_upgrade_state(state, log_file, stamp)[host]["state"] == "interrupted"
    stamp.touch()
    state.write_text(json.dumps({"state": "done", "pid": 1, "started": 1, "finished": 2,
                                 "reboot_needed": True}))
    st = server_mod.os_upgrade_state(state, log_file, stamp)[host]
    assert st["state"] == "done" and st["reboot_needed"] and st["days"] == 0.0


@pytest.mark.parametrize("cmd, result", [
    (("true",), "started"),
    (("sh", "-c", "exit 2"), "already running"),
    (("sh", "-c", "echo 'sudo: a password is required' >&2; exit 1"),
     "failed to start: sudo: a password is required (no sudoers rule"),
    (("/nonexistent/cmd",), "failed to start: "),
])
def test_start_os_upgrade_here(monkeypatch, cmd, result):
    monkeypatch.setattr(server_mod, "OS_UPGRADE_CMD", cmd)
    assert server_mod.start_os_upgrade_here().startswith(result)


def http(url: str, post: bool = False):
    import json
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, data=b"{}" if post else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def test_os_upgrade_api_off_a_pi(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "PI_MODEL", tmp_path / "absent")
    srv = CameraServer(SyntheticSource(), "127.0.0.1", 0, CameraSettings(exposure_ms=5.0)).start()
    try:
        base = f"http://127.0.0.1:{srv.address[1]}/api/os_upgrade"
        assert http(base) == (200, {})
        code, body = http(base, post=True)
        assert code == 409 and "not on a Raspberry Pi" in body["error"]
    finally:
        srv.stop()


def test_hub_forwards_os_upgrade_to_the_zero(tmp_path, monkeypatch):
    fake_pi(tmp_path, monkeypatch)
    monkeypatch.setattr(server_mod, "os_upgrade_days", lambda: {"zero": None})
    up = CameraServer(SyntheticSource(), "127.0.0.1", 0, CameraSettings(exposure_ms=5.0)).start()
    # Both servers share this module, so the Zero's side is faked on its instance.
    up.os_upgrade = lambda: {"zero": {"state": "running", "days": 0.0, "log": ["x"]}}
    up.start_os_upgrade = lambda: {"zero": "started"}
    hub = None
    try:
        remote = RemoteSource(f"http://127.0.0.1:{up.address[1]}")
        remote.info()
        monkeypatch.setattr(server_mod, "os_upgrade_days", lambda: {"hub": 3.0})
        monkeypatch.setattr(server_mod, "os_upgrade_state",
                            lambda: {"hub": {"state": "done", "days": 3.0, "log": []}})
        monkeypatch.setattr(server_mod, "start_os_upgrade_here", lambda: "already running")
        hub = CameraServer(remote, "127.0.0.1", 0, CameraSettings(exposure_ms=5.0)).start()
        base = f"http://127.0.0.1:{hub.address[1]}/api/os_upgrade"
        assert hub.status()["os_upgrade_days"] == {"hub": 3.0, "zero": None}
        import socket
        assert http(base, post=True) == (
            200, {socket.gethostname(): "already running", "zero": "started"})
        code, st = http(base)
        assert code == 200 and st["hub"]["state"] == "done" and st["zero"]["state"] == "running"
        # Reading it refreshed the Zero's upgrade age in the status (was None).
        assert hub.status()["os_upgrade_days"] == {"hub": 3.0, "zero": 0.0}
        up.stop()
        up = None
        code, st = http(base)                 # Zero gone: reported, not an error
        assert code == 200 and st["zero"]["state"] == "unreachable"
    finally:
        if hub:
            hub.stop()
        if up:
            up.stop()
