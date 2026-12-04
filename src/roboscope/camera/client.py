"""Client for the camera server, plus the SSH tunnel that reaches it.

Details:
    The camera is served in two layers (see `server.py`):
      - The camera Zero runs the server that owns the camera.
      - The host Pi (3B+, hostname `roboscope`) runs a second server, the *hub*. It
        gets frames from the Zero over the USB link (`sources.RemoteSource`), renders
        the preview, runs locate and serves the UI.
    The Zero's server answers only itself and the hub (USB link). The hub listens on
    all the 3B+'s addresses (since 2026-12-04; port 80 is redirected to it), so
    browsers open http://roboscope.local/ directly. This client still reaches the hub
    locally on the 3B+ or through an SSH tunnel elsewhere, which works on any network
    the Mac can SSH to.

    `connect()` with no host returns a client for the hub:
      - on the 3B+ itself (hostname HOST_PI), straight to http://127.0.0.1:PORT;
      - anywhere else, through an SSH local port forward to DEFAULT_HOST
        (`ssh -L <port>:127.0.0.1:47623 max@roboscope.local`, key auth, BatchMode). So
        viewers need an SSH key on the 3B+ only, and nothing depends on the Zero's
        Wi-Fi.
    `SshTunnel(bind="0.0.0.0")` shares the forward with the LAN (scripts/camera_view.py
    does by default; `lan_address()` gives the URL's address); `connect()` keeps it on
    loopback.
    `connect(host="roboscopeCam.local")` (or "10.12.194.1" over USB) still reaches the
    Zero's own server directly, which helps with debugging. `CameraClient(base_url)` also
    works directly, e.g. against a local `--source synthetic` server in the tests.

    `CameraClient.locate()` matches the finder interface `align.AlignmentSession` expects:
    full-sensor pixel (x, y) of the star in a fresh frame, or None. `find_star()` returns
    the whole server result (flux, SNR, saturation, frame metadata).
    `imu()` returns tube IMU samples (board frame; camera/imu.py). With a hub run with
    `--mount`, `mount()`, `mount_goto()` and `mount_stop()` reach
    the mount: `mount_goto` starts a goto and (by default) polls until it ends, raising
    CameraError unless it finished. `align.HubMount` wraps them as the mount interface
    `AlignmentSession` expects.
    Only stdlib + numpy, so it also imports cleanly on the Pis.
"""

import io
import json
import socket
import subprocess
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode

import numpy as np

HOST_PI = "roboscope"                    # hostname of the host Pi, which runs the hub
DEFAULT_HOST = "roboscope.local"         # the hub, as other machines reach it (mDNS)
CAMERA_PI_HOST = "roboscopeCam.local"    # the Zero's own server, over its Wi-Fi
USB_HOST = "10.12.194.1"                 # the Zero's end of the USB link (hub's upstream)
DEFAULT_USER = "max"
# One fixed, uncommon port (unassigned, checked free on the Mac and the Pi, 2026-11-25),
# used on both ends: the servers' port and the tunnel's local end, so a tunnelled page
# has the same port as the hub (on the 3B+, port 80 also leads to it). 8080 clashes with
# other local services.
PORT = 47623


class CameraError(RuntimeError):
    """The server returned an error, or couldn't be reached."""


class SshTunnel:
    """SSH local port forward to the server's loopback port; a context manager.

    `bind` is the local address the forward listens on: "127.0.0.1" (default) for this
    machine only, "0.0.0.0" to share it with the LAN (scripts/camera_view.py does that
    by default; anyone on the LAN can then use the page, including the Mount panel).

    Raises:
        CameraError: the tunnel didn't come up within `timeout_s` (wrong host, no key,
            or the forward failed).
    """

    def __init__(self, host: str = DEFAULT_HOST, user: str = DEFAULT_USER,
                 remote_port: int = PORT, local_port: int = PORT,
                 timeout_s: float = 15.0, bind: str = "127.0.0.1"):
        self.local_port = local_port or _free_port()
        # Remote `cat` reads our stdin pipe. If this process dies (even SIGKILL, or a
        # `uv run` wrapper that doesn't forward SIGTERM), the pipe closes, cat exits
        # and so does ssh, so the tunnel can't outlive its owner. `-N` would leave it
        # orphaned.
        self.proc = subprocess.Popen(
            ["ssh", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
             "-o", "ServerAliveInterval=10",
             "-L", f"{bind}:{self.local_port}:127.0.0.1:{remote_port}", f"{user}@{host}",
             "cat >/dev/null"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise CameraError(f"ssh tunnel exited: {self.proc.stderr.read().decode().strip()}")
            try:
                socket.create_connection(("127.0.0.1", self.local_port), 0.5).close()
                return
            except OSError:
                time.sleep(0.2)
        self.close()
        raise CameraError("ssh tunnel did not come up")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(5)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def lan_address() -> str | None:
    """This machine's LAN IPv4 address (the default route's interface), or None.

    Connecting a UDP socket only picks the outgoing interface; it sends no packets.
    Used by scripts/camera_view.py to print a URL that works from other machines.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
        return None if ip.startswith("127.") or ip == "0.0.0.0" else ip
    except OSError:
        return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CameraClient:
    """Calls the camera server's HTTP API (see server.py for the endpoints)."""

    def __init__(self, base_url: str, tunnel: SshTunnel | None = None,
                 timeout_s: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.tunnel = tunnel
        self.timeout_s = timeout_s

    def _req(self, path: str, body: dict | None = None, timeout_s: float | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            return urllib.request.urlopen(req, timeout=timeout_s or self.timeout_s)
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error", "")
            except ValueError:
                msg = ""
            raise CameraError(f"{path}: HTTP {e.code} {msg}") from None
        except urllib.error.URLError as e:
            raise CameraError(f"{path}: {e.reason}") from None

    def _json(self, path: str, body: dict | None = None, timeout_s: float | None = None):
        with self._req(path, body, timeout_s) as r:
            return json.loads(r.read())

    def status(self) -> dict:
        return self._json("/api/status")

    def settings(self) -> dict:
        return self._json("/api/settings")

    def set(self, **changes) -> dict:
        """Change settings (exposure_ms, gain, mode, …); returns the new settings."""
        return self._json("/api/settings", changes)

    def find_star(self, k_sigma: float = 5.0, min_snr: float = 7.0) -> dict:
        """Full locate result from a fresh frame (see server.py); 'found' may be False."""
        exp_s = self.settings()["exposure_ms"] / 1000
        q = urlencode({"k_sigma": k_sigma, "min_snr": min_snr})
        return self._json(f"/api/locate?{q}", timeout_s=3 * exp_s + 15)

    def locate(self) -> tuple[float, float] | None:
        """Full-sensor pixel of the star in a fresh frame, or None (AlignmentSession finder)."""
        r = self.find_star()
        return (r["x"], r["y"]) if r["found"] else None

    def frame(self) -> tuple[np.ndarray, dict]:
        """A fresh analysis-grid frame (uint16) and its metadata (scale, exposure, …)."""
        exp_s = self.settings()["exposure_ms"] / 1000
        with self._req("/api/frame.npy", timeout_s=3 * exp_s + 30) as r:
            img = np.load(io.BytesIO(r.read()))
            h = r.headers
            meta = {"scale": int(h["X-Scale"]), "exposure_us": float(h["X-Exposure-Us"]),
                    "gain": float(h["X-Gain"]), "seq": int(h["X-Seq"]),
                    "start_ns": int(h["X-Start-Ns"])}
        return img, meta

    def imu(self, after: int | None = None) -> dict:
        """Tube IMU samples from /api/imu (see camera/imu.py for the JSON): newer than
        `after`, or the last 10 s. Passive, so it doesn't wake the camera from idle."""
        q = "passive=1" + ("" if after is None else f"&after={after}")
        return self._json(f"/api/imu?{q}")

    def mount(self) -> dict:
        """Mount status from the hub (see MountJog.status); CameraError if no mount."""
        return self._json("/api/mount")

    def mount_stop(self) -> dict:
        """Stop both axes now (also cancels a running goto)."""
        return self._json("/api/mount/stop", {})

    def mount_goto(self, az_deg: float, alt_deg: float, wait: bool = True,
                   timeout_s: float = 120.0, poll_s: float = 0.2) -> dict:
        """Go to mount angles (degrees from the controller's zero); see MountJog.goto.

        With `wait` (default), polls until the goto ends and returns its "goto" record
        (with "error_deg", final position − target). Without, returns the status at
        once.

        Raises:
            CameraError: refused (outside the travel window: HTTP 400; not calibrated,
                busy, ...: 409), or it ended "failed" or "cancelled", or didn't end
                within `timeout_s` (the mount is then stopped).
        """
        s = self._json("/api/mount/goto", {"az": az_deg, "alt": alt_deg})
        if not wait:
            return s
        deadline = time.monotonic() + timeout_s
        while True:
            g = self.mount()["goto"]
            if g["state"] != "running":
                break
            if time.monotonic() > deadline:
                self.mount_stop()
                raise CameraError(f"goto to ({az_deg}, {alt_deg}) didn't end in {timeout_s} s; stopped")
            time.sleep(poll_s)
        if g["state"] != "done":
            raise CameraError(f"goto {g['state']}: {g.get('message', '')}")
        return g

    def close(self) -> None:
        if self.tunnel:
            self.tunnel.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def connect(host: str | None = None, user: str = DEFAULT_USER,
            remote_port: int = PORT, local_port: int = 0) -> CameraClient:
    """A client for the camera hub (or the server on `host`); see module notes.

    `host` None (the default): on the host Pi, connect directly to the local hub with
    no tunnel; elsewhere, tunnel to DEFAULT_HOST. Any other `host` gets a tunnel to that
    machine's server. `local_port` 0 (the default here) picks a free port for the
    tunnel, so scripts can run alongside an open browser view, which holds PORT.
    """
    if host is None and socket.gethostname() == HOST_PI:
        return CameraClient(f"http://127.0.0.1:{remote_port}")
    t = SshTunnel(host or DEFAULT_HOST, user, remote_port, local_port)
    return CameraClient(f"http://127.0.0.1:{t.local_port}", tunnel=t)
