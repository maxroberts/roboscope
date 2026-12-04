"""Tests of the Network panel's back end: camera/network.py, its endpoints, roboscope-wifi.

Details:
    - `split_terse` undoes nmcli's terse escaping (':' and '\\' in SSIDs).
    - `WifiNetwork.status()` against canned nmcli output (a home and a hotspot profile,
      on home): kinds, SSIDs, configured addresses, priorities, active and in-range
      flags, the current address and the switch state file; nmcli failing is reported
      in "error", not raised.
    - `WifiNetwork.switch()` maps the helper's exits: 0 started, 3/4 ValueError, others
      RuntimeError (with a provisioning hint when sudo wants a password).
    - `FakeNetwork` switches after its delay, or reverts when the target is out of range.
    - Over HTTP with a CameraServer (synthetic source): /api/network says unavailable
      without a backend; with FakeNetwork, GET shows it and POST /api/network/switch
      starts a switch (400 for an unknown or the active profile, 409 while one runs).
    - The root helper hardware/host_pi/rootfs/usr/local/sbin/roboscope-wifi with a fake
      nmcli (its test mode): refuses bad usage, unknown and active profiles; a switch
      that comes up ends "done"; one that fails returns to the previous profile
      ("reverted"). These need flock (util-linux), so they are skipped on macOS; run
      them on the 3B+ (`.venv/bin/python -m pytest tests/test_camera_network.py`).
"""

import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from roboscope.camera.network import FakeNetwork, WifiNetwork, split_terse
from roboscope.camera.server import CameraServer
from roboscope.camera.sources import SyntheticSource

HELPER = Path(__file__).parents[1] / "hardware/host_pi/rootfs/usr/local/sbin/roboscope-wifi"

NMCLI = {
    ("-t", "-f", "NAME,TYPE,AUTOCONNECT-PRIORITY", "connection", "show"):
        "wifi-home:802-11-wireless:0\nroboscope-camlink:802-3-ethernet:0\n"
        "hotspot-Max's\\: iPhone:802-11-wireless:10\n",
    ("-g", "802-11-wireless.ssid,ipv4.addresses", "connection", "show", "wifi-home"):
        "home-net\n192.168.0.197/24\n",
    ("-g", "802-11-wireless.ssid,ipv4.addresses", "connection", "show", "hotspot-Max's: iPhone"):
        "Max's\\: iPhone\n172.20.10.14/28\n",
    ("-t", "-f", "GENERAL.CONNECTION,IP4.ADDRESS", "device", "show", "wlan0"):
        "GENERAL.CONNECTION:wifi-home\nIP4.ADDRESS[1]:192.168.0.197/24\n",
    ("-t", "-f", "SSID", "device", "wifi", "list", "--rescan", "no"): "home-net\nneighbour\n",
}


def fake_run(table, switch_rc=0, switch_err=""):
    """A subprocess.run stand-in answering nmcli from `table` and the switch helper."""
    calls = []

    def run(argv, **kw):
        calls.append(tuple(argv))
        if argv[0] == "nmcli":
            out = table.get(tuple(argv[1:]))
            return SimpleNamespace(returncode=0 if out is not None else 1,
                                   stdout=out or "", stderr="" if out is not None else "no such")
        return SimpleNamespace(returncode=switch_rc, stdout="", stderr=switch_err)
    run.calls = calls
    return run


def test_split_terse():
    assert split_terse("a:b") == ["a", "b"]
    assert split_terse("Max's\\: iPhone:802-11-wireless:10") == ["Max's: iPhone", "802-11-wireless", "10"]
    assert split_terse("back\\\\slash:x") == ["back\\slash", "x"]


def test_wifi_status(tmp_path):
    state = tmp_path / "wifi-switch.json"
    state.write_text(json.dumps({"state": "done", "target": "wifi-home"}))
    st = WifiNetwork(run=fake_run(NMCLI), state=state).status()
    assert st["available"] and "error" not in st
    assert st["current"] == {"profile": "wifi-home", "ssid": "home-net", "kind": "home",
                             "address": "192.168.0.197"}
    home, hot = st["profiles"]
    assert home == {"profile": "wifi-home", "ssid": "home-net", "address": "192.168.0.197",
                    "kind": "home", "priority": 0, "active": True, "in_range": True}
    assert hot == {"profile": "hotspot-Max's: iPhone", "ssid": "Max's: iPhone",
                   "address": "172.20.10.14", "kind": "hotspot", "priority": 10,
                   "active": False, "in_range": False}
    assert st["switch"] == {"state": "done", "target": "wifi-home"}


def test_wifi_status_reports_nmcli_failure(tmp_path):
    st = WifiNetwork(run=fake_run({}), state=tmp_path / "none.json").status()
    assert st["available"] and "nmcli" in st["error"] and st["switch"] is None


def test_wifi_switch_exit_codes(tmp_path):
    run = fake_run(NMCLI)
    assert WifiNetwork(run=run).switch("hotspot-x") == {"started": "hotspot-x"}
    assert run.calls[-1] == ("sudo", "-n", "/usr/local/sbin/roboscope-wifi", "switch", "hotspot-x")
    for rc in (3, 4):
        with pytest.raises(ValueError, match="nope"):
            WifiNetwork(run=fake_run(NMCLI, rc, "nope")).switch("x")
    with pytest.raises(RuntimeError, match="already running"):
        WifiNetwork(run=fake_run(NMCLI, 2, "a network switch is already running")).switch("x")
    with pytest.raises(RuntimeError, match="re-run scripts/deploy_host_pi.sh"):
        WifiNetwork(run=fake_run(NMCLI, 1, "sudo: a password is required")).switch("x")


def test_fake_network_switch_and_revert():
    n = FakeNetwork(delay_s=0.1)
    assert n.status()["current"]["profile"] == "wifi-home"
    n.switch("hotspot-Phone")
    assert n.status()["switch"]["state"] == "switching"
    with pytest.raises(RuntimeError):
        n.switch("hotspot-Phone")
    time.sleep(0.3)
    st = n.status()
    assert st["switch"]["state"] == "done" and st["current"]["profile"] == "hotspot-Phone"
    n.in_range["wifi-home"] = False
    n.switch("wifi-home")
    time.sleep(0.3)
    st = n.status()
    assert st["switch"]["state"] == "reverted" and st["current"]["profile"] == "hotspot-Phone"


def _req(base, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_network_endpoints():
    srv = CameraServer(SyntheticSource(), "127.0.0.1", 0).start()
    try:
        base = f"http://127.0.0.1:{srv.address[1]}"
        assert _req(base, "/api/network") == (200, {"available": False})
        assert _req(base, "/api/network/switch", {"profile": "x"})[0] == 404
    finally:
        srv.stop()
    srv = CameraServer(SyntheticSource(), "127.0.0.1", 0, network=FakeNetwork(delay_s=0.2)).start()
    try:
        base = f"http://127.0.0.1:{srv.address[1]}"
        code, st = _req(base, "/api/network")
        assert code == 200 and st["current"]["profile"] == "wifi-home" and len(st["profiles"]) == 2
        assert _req(base, "/api/network/switch", {"profile": "nope"})[0] == 400
        assert _req(base, "/api/network/switch", {"profile": "wifi-home"})[0] == 400
        assert _req(base, "/api/network/switch", {"profile": "hotspot-Phone"}) == \
            (200, {"started": "hotspot-Phone"})
        assert _req(base, "/api/network/switch", {"profile": "hotspot-Phone"})[0] == 409
        time.sleep(0.5)
        assert _req(base, "/api/network")[1]["current"]["profile"] == "hotspot-Phone"
    finally:
        srv.stop()


# ---- the root helper, with a fake nmcli ----

needs_flock = pytest.mark.skipif(shutil.which("flock") is None,
                                 reason="flock (util-linux) not installed; run on the Pi")


@pytest.fixture
def helper_env(tmp_path):
    """A fake nmcli: profiles wifi-home (active) and hotspot-Phone; `up` of a profile
    listed in $tmp/fail fails; every `up` is logged to $tmp/ups."""
    nm = tmp_path / "nmcli"
    nm.write_text(f"""#!/bin/bash
T={tmp_path}
case "$*" in
  "-t -f NAME,TYPE connection show")
    printf 'wifi-home:802-11-wireless\\nhotspot-Phone:802-11-wireless\\ncamlink:802-3-ethernet\\n' ;;
  "-t -f NAME,TYPE,DEVICE connection show --active")
    printf '%s:802-11-wireless:wlan0\\n' "$(cat $T/active)" ;;
  *"connection up "*)
    p="$*"; p="${{p##*connection up }}"; echo "$p" >> $T/ups
    if grep -qxF "$p" $T/fail 2>/dev/null; then
      printf 'Error: no network\nHint: use journalctl\n' >&2; exit 4; fi
    echo "$p" > $T/active ;;
  *) echo "unexpected: $*" >&2; exit 9 ;;
esac
""")
    nm.chmod(0o755)
    (tmp_path / "active").write_text("wifi-home\n")
    env = {"PATH": "/usr/bin:/bin", "ROBOSCOPE_NMCLI": str(nm), "ROBOSCOPE_WIFI_TEST": "1",
           "ROBOSCOPE_WIFI_SETTLE_S": "0", "ROBOSCOPE_WIFI_STATE": str(tmp_path / "state.json")}
    run = lambda *a: subprocess.run(["bash", str(HELPER), *a], env=env, capture_output=True,
                                    text=True, timeout=30)
    return SimpleNamespace(dir=tmp_path, run=run,
                           state=lambda: json.loads((tmp_path / "state.json").read_text()))


def test_helper_refuses_bad_usage():
    for args in ([], ["start", "x"], ["switch"], ["switch", "a", "b"]):
        r = subprocess.run(["bash", str(HELPER), *args], capture_output=True, text=True)
        assert r.returncode == 64, args


@needs_flock
def test_helper_unknown_and_active_profile(helper_env):
    assert helper_env.run("switch", "nope").returncode == 3
    assert helper_env.run("switch", "wifi-home").returncode == 4


@needs_flock
def test_helper_switch_done(helper_env):
    r = helper_env.run("switch", "hotspot-Phone")
    assert r.returncode == 0, r.stderr
    st = helper_env.state()
    assert st["state"] == "done" and st["target"] == "hotspot-Phone" and st["previous"] == "wifi-home"
    assert (helper_env.dir / "active").read_text().strip() == "hotspot-Phone"


@needs_flock
def test_helper_switch_reverts(helper_env):
    (helper_env.dir / "fail").write_text("hotspot-Phone\n")
    r = helper_env.run("switch", "hotspot-Phone")
    assert r.returncode == 5, r.stderr
    st = helper_env.state()
    assert st["state"] == "reverted" and "back on 'wifi-home'" in st["message"]
    assert "(no network)" in st["message"]                 # nmcli's Error line, not a Hint
    assert (helper_env.dir / "ups").read_text().split("\n")[:2] == ["hotspot-Phone", "wifi-home"]
    assert (helper_env.dir / "active").read_text().strip() == "wifi-home"
