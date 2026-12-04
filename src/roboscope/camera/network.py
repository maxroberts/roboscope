"""Wi-Fi status and switching for the telescope interface's Network panel (hub only).

Details:
    The host Pi (3B+) has two kinds of saved Wi-Fi profile (NetworkManager connections):
    the home network (`wifi-<SSID>`, pinned to 192.168.0.197 by
    hardware/host_pi/provision.sh) and phone hotspots (`hotspot-<SSID>`, 172.20.10.14,
    preferred; scripts/add_wifi_host_pi.sh). The camera server (server.py) serves:
      GET  /api/network         -> `status()`: the active profile, its SSID and the
                                   Pi's Wi-Fi address, every saved profile (kind,
                                   SSID, configured address, priority, whether it is in
                                   the last scan), and the last switch's state;
      POST /api/network/switch  -> `switch(profile)`: start a switch.

    Reading uses plain `nmcli` (any user may read connection and device state).
    Switching runs `sudo -n /usr/local/sbin/roboscope-wifi switch <profile>`
    (hardware/host_pi/rootfs; a sudoers rule from provision.sh allows that one command
    without a password). That helper does the switch in its own systemd unit and, if
    the new network doesn't come up within 30 s, returns to the previous one; it
    records progress in SWITCH_STATE, which `status()` reports as "switch". The page
    that asked usually loses the Pi during a switch, unless the device is also on the
    new network.

    `FakeNetwork` stands in for the synthetic preview (scripts/camera_view.py
    --synthetic) and tests: two profiles, and a switch that completes after a delay.

    Runs on the hub as part of package roboscope_camera's sources: stdlib only. Not
    used on the Zero (its server is started without a network backend).
"""

import json
import logging
import subprocess
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

SWITCH_CMD = ("sudo", "-n", "/usr/local/sbin/roboscope-wifi", "switch")
SWITCH_STATE = Path("/var/lib/roboscope/wifi-switch.json")
WIFI_DEVICE = "wlan0"
HOTSPOT_PREFIX = "hotspot-"      # scripts/add_wifi_host_pi.sh names phone hotspots so


def split_terse(line: str) -> list[str]:
    """Split one line of `nmcli -t` output into fields.

    nmcli's terse mode separates fields with ':' and escapes ':' and '\\' inside values
    with a backslash (an SSID may contain either).
    """
    out, cur, i = [], [], 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if c == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


class WifiNetwork:
    """The real backend, on the 3B+: nmcli for status, roboscope-wifi for switching.

    Args:
        run: subprocess.run or a stand-in (tests), called as run(argv, capture_output=
            True, text=True, timeout=...).
        state: the switch helper's state file.
    """

    def __init__(self, run=subprocess.run, state: Path = SWITCH_STATE,
                 device: str = WIFI_DEVICE):
        self._run, self.state, self.device = run, state, device

    def _nmcli(self, *args: str) -> list[str]:
        """Lines of `nmcli <args>`; raises RuntimeError if it fails."""
        r = self._run(("nmcli", *args), capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            raise RuntimeError(f"nmcli {' '.join(args)}: {(r.stderr or r.stdout).strip()}")
        return [ln for ln in r.stdout.splitlines() if ln]

    def status(self) -> dict:
        """GET /api/network: see the module notes. Never raises; errors go in "error"."""
        try:
            profiles = []
            for line in self._nmcli("-t", "-f", "NAME,TYPE,AUTOCONNECT-PRIORITY",
                                    "connection", "show"):
                name, kind, prio = (split_terse(line) + ["", "", ""])[:3]
                if kind != "802-11-wireless":
                    continue
                # -g prints one value per line, ':' and '\\' escaped as in terse mode.
                ssid, addr = [":".join(split_terse(v)) for v in (self._nmcli(
                    "-g", "802-11-wireless.ssid,ipv4.addresses", "connection", "show",
                    name) + ["", ""])[:2]]
                profiles.append({
                    "profile": name, "ssid": ssid, "address": addr.split("/")[0] or None,
                    "kind": "hotspot" if name.startswith(HOTSPOT_PREFIX) else "home",
                    "priority": int(prio) if prio.lstrip("-").isdigit() else 0})
            dev = dict(split_terse(ln)[:2] for ln in self._nmcli(
                "-t", "-f", "GENERAL.CONNECTION,IP4.ADDRESS", "device", "show", self.device))
            active = dev.get("GENERAL.CONNECTION") or None
            visible = {split_terse(ln)[0] for ln in self._nmcli(
                "-t", "-f", "SSID", "device", "wifi", "list", "--rescan", "no")}
            for p in profiles:
                p["active"] = p["profile"] == active
                p["in_range"] = p["ssid"] in visible
            cur = next((p for p in profiles if p["active"]), None)
            return {"available": True, "profiles": profiles,
                    "current": {"profile": active, "ssid": cur["ssid"] if cur else None,
                                "kind": cur["kind"] if cur else None,
                                "address": (dev.get("IP4.ADDRESS[1]") or "").split("/")[0] or None},
                    "switch": self._switch_state()}
        except Exception as e:                 # nmcli missing or failing: show, don't crash
            return {"available": True, "error": f"{type(e).__name__}: {e}",
                    "profiles": [], "current": None, "switch": self._switch_state()}

    def _switch_state(self) -> dict | None:
        """The helper's last switch (its STATE file), or None if none has run."""
        try:
            return json.loads(self.state.read_text())
        except (OSError, ValueError):
            return None

    def switch(self, profile: str) -> dict:
        """POST /api/network/switch: start switching to saved Wi-Fi `profile`.

        Returns {"started": profile}. Raises ValueError for an unknown profile or the
        one already active (exit 3 or 4 from the helper), RuntimeError otherwise (e.g.
        a switch already running, or no sudoers rule because provisioning hasn't been
        re-run).
        """
        r = self._run((*SWITCH_CMD, profile), capture_output=True, text=True, timeout=15)
        msg = (r.stderr or r.stdout).strip()
        if r.returncode == 0:
            log.info("network switch to %r started", profile)
            return {"started": profile}
        if r.returncode in (3, 4):
            raise ValueError(msg)
        if "password is required" in msg:
            msg += " (no sudoers rule: re-run scripts/deploy_host_pi.sh to provision)"
        raise RuntimeError(msg or f"roboscope-wifi exit {r.returncode}")


class FakeNetwork:
    """A pretend 3B+ network for the synthetic preview and tests (see module notes).

    Profiles "wifi-home" (192.168.0.197) and "hotspot-Phone" (172.20.10.14, preferred);
    starts on home. A switch reports "switching" for `delay_s`, then "done", or
    "reverted" if the target is set out of range (`in_range`).
    """

    def __init__(self, delay_s: float = 3.0):
        self.delay_s = delay_s
        self.in_range = {"wifi-home": True, "hotspot-Phone": True}
        self._p = {"wifi-home": ("home", "192.168.0.197", 0, "Home"),
                   "hotspot-Phone": ("hotspot", "172.20.10.14", 10, "Phone")}
        self.active = "wifi-home"
        self.state: dict | None = None
        self._lock = threading.Lock()

    def status(self) -> dict:
        with self._lock:
            profiles = [{"profile": n, "ssid": s, "address": a, "kind": k, "priority": pr,
                         "active": n == self.active, "in_range": self.in_range[n]}
                        for n, (k, a, pr, s) in self._p.items()]
            cur = self._p[self.active]
            return {"available": True, "profiles": profiles,
                    "current": {"profile": self.active, "ssid": cur[3], "kind": cur[0],
                                "address": cur[1]},
                    "switch": dict(self.state) if self.state else None}

    def switch(self, profile: str) -> dict:
        with self._lock:
            if profile not in self._p:
                raise ValueError(f"no saved Wi-Fi network '{profile}'")
            if profile == self.active:
                raise ValueError(f"already on '{profile}'")
            if self.state and self.state["state"] == "switching":
                raise RuntimeError("a network switch is already running")
            prev, now = self.active, time.time()
            self.state = {"state": "switching", "target": profile, "previous": prev,
                          "started": now, "finished": None,
                          "message": f"switching from '{prev}' to '{profile}'"}
        threading.Timer(self.delay_s, self._finish, (profile, prev)).start()
        return {"started": profile}

    def _finish(self, profile: str, prev: str) -> None:
        with self._lock:
            ok = self.in_range[profile]
            if ok:
                self.active = profile
            self.state.update(
                state="done" if ok else "reverted", finished=time.time(),
                message=f"on '{profile}'" if ok else f"'{profile}' didn't come up; back on '{prev}'")
