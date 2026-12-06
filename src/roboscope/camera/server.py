"""Camera server: owns the camera, streams it to a browser, and answers roboscope's requests.

Details:
    The same server runs in three roles, chosen by `--source`:
      - **Camera Zero, `--source pi`** (`roboscope-camera` system service): owns the
        camera. Binds 0.0.0.0, but its systemd unit filters IP traffic so only the Zero
        itself (SSH tunnels) and the host Pi's USB address (10.12.194.2) get through.
      - **Host Pi (3B+), `--source remote`** (`roboscope-camera` user service): the
        *hub*. It gets frames from the Zero over the USB link (`sources.RemoteSource`),
        runs locate and serves the UI on all the 3B+'s IPv4 addresses (its unit's
        `--host 0.0.0.0`; port 80 is redirected to it, so browsers open
        http://roboscope.local/). This is what roboscope and viewers use, so no viewer
        depends on the Zero's Wi-Fi or CPU for previews.
    Two views (`CameraSettings.view`; sources.py "Views"):
      - **"fast"** (default): the Zero's hardware-encoded colour JPEGs (640×480, up to
        `fast_fps`, default 30), read by the hub from the Zero's `/stream` and passed
        through to viewers unchanged. No stretch or preview_size applies. A locate or
        raw download makes the Zero switch to raw frames briefly; the stream skips
        those (it pauses for the switch and RAW_HOLD_S, ~2 s).
      - **"raw"**: linear frames from the Zero's `/api/raw`, reduced and stretched for
        display here (`render_preview`), at most preview_fps.
      - **Any machine, `--source synthetic`:** for development and the tests.
    With `--mount DEVICE` (the hub: the Uno at /dev/ttyACM0; or `sim`), the page also
    steers the mount: hold-to-move buttons through /api/mount*, handled by
    roboscope.mount.jog.MountJog (dead man's switch, speed cap; see there). The same
    object runs scripted gotos (/api/mount/goto, used by align.HubMount): backlash-
    consistent, inside a travel window around where the page last steered, and
    cancelled by any manual command. `main()` also builds a
    roboscope.mount.guide.Guide on that mount and this server's `locate`
    (`self.guide`): camera-based calibration and tracking, /api/guide*, the page's
    Tracking panel. While calibration or tracking runs, the guide switches the view to
    raw (locate is ~3× faster there) and restores it afterwards.
    The tube IMU (`--imu auto`, the default; `make_imu`): on the Zero an
    `imu.ImuSampler` reads the MinIMU-9 on I2C bus 1 at 20 Hz (retrying, with the
    reason shown, while it's missing); the hub forwards to the Zero (`imu.RemoteImu`);
    `--source synthetic` simulates one. Served on /api/imu and plotted by the /imu page
    (static/imu.html).
    If the Pi camera fails to open, `main()` serves without it (`NoCameraSource`): no
    frames, "no camera: ..." as `last_error`, everything else (IMU, status, OS
    upgrades) as usual. Restart the service after connecting a camera.
    At startup with `--source remote`, `main()` waits for the Zero to answer
    (`wait_for_upstream`) before it opens the mount, because opening the port resets the
    Uno and a crash-looping hub reset it repeatedly while the motor boards booted.
    Clients reach the hub (or any of these) locally or through an SSH tunnel
    (`client.connect`, `scripts/camera_view.py`). The 3B+'s hub also listens on its
    networks (its unit passes `--host 0.0.0.0`, and port 80 is redirected to it), so
    browsers open http://roboscope.local/ directly: no login there, by the user's
    choice (2026-12-04); elsewhere SSH keys are the only access control.
    With `--network auto` (the hub's unit), the page's Network panel shows the 3B+'s
    Wi-Fi and switches between its saved networks (network.WifiNetwork, through the
    passwordless roboscope-wifi helper); `--network sim` fakes that (FakeNetwork);
    off by default.

    Threads:
      - Capture thread: the only code that touches the source. It applies pending
        settings, then captures continuously, publishing each `Frame` as `latest`
        under a Condition. A long exposure blocks it, so a settings change takes
        effect after the frame in progress.
      - Idle mode, to spare the Pi Zero. With no HTTP request for IDLE_AFTER_S (30 s)
        and no open stream, the source drops to its idle frame rate
        (`set_idle(True)`, 1 fps on the Pi). Any request switches it back. The first
        locate after idling can take a few seconds longer while frames already in
        flight at the slow rate drain (controls take effect ~3 frames later: 3 s+ at
        1 fps).
      - Demand-matched capture. A hub fetching `/api/raw` sends its rate (`fps=`).
        While that's recent (DEMAND_TTL_S) and nobody streams from this server
        directly, the capture rate is capped at DEMAND_HEADROOM (1.1) × that rate via
        the source's `set_max_fps`. Capturing 10 fps that nobody used cost the Zero
        ~46% of its CPU. The trade-off is that a locate waits up to one (slower) frame
        period for a fresh frame.
      - HTTP threads (ThreadingHTTPServer): one per request. MJPEG streams share one
        JPEG per frame (cached by sequence number) and are capped at preview_fps.
        A stream notices a departed client when a write fails, or, while no frames
        come (no camera), by polling its socket for EOF every STREAM_POLL_S (5 s; `_client_gone`).
        Without that poll each hub reconnect stranded a thread, and the Zero ran out
        of threads after ~6 h without a camera (2026-12-01).

    HTTP API (JSON unless noted):
      GET  /                     the browser UI (static/index.html)
      GET  /m                    the phone version of it (static/mobile.html; phones
                                 opening "/" are sent here)
      GET  /common.js            code shared by both pages (static/common.js)
      GET  /stream               multipart MJPEG preview (fast view: the camera's JPEGs;
                                 raw view: stretched here; no overlays). Each part
                                 carries X-Seq, X-Wall-Time (capture time, camera Pi's
                                 clock), X-Start-Ns, X-Exposure-Us, X-Gain
      GET  /snapshot.jpg         one preview JPEG of the latest frame
      GET  /stream?type=octet    the same bytes labelled application/octet-stream (the
                                 page's fetch() reader uses it)
      POST /api/client_log       {"message", "agent"}: a browser error, written to this
                                 server's log (rate-limited per message)
      GET  /api/jpeg             fast view: the next JPEG after `after` (query: after,
                                 timeout_s, passive=1), with the /stream part headers
      GET  /api/status           camera info, settings, capture fps, frame stats,
                                 last_error (only while captures are failing),
                                 os_upgrade_days (per Pi, from upgrade_pis.sh).
                                 passive=1: doesn't count as activity (the Pis'
                                 maintenance check uses it, so asking doesn't wake
                                 the server from idle mode)
      GET  /api/settings         current CameraSettings
      POST /api/settings         JSON object of changes → new settings (400 if invalid)
      GET  /imu                  the IMU page (static/imu.html): live plots of /api/imu
      GET  /api/imu              tube IMU samples (only with an IMU; else 404). Query:
                                 after=<seq> (newer samples only; default the last
                                 10 s), max=<n>, passive=1. See imu.py for the JSON.
      GET  /api/mount            mount status (only with --mount; else 404)
      POST /api/mount/jog        {"axis": "az"|"alt", "direction": ±1, "speed": deg/s}:
                                 move for MountJog.HOLD_S more; repeat while held
      POST /api/mount/stop       {"axis": optional}: stop now
      POST /api/mount/calibrate  encoder LED calibration (~9 s, motors turn slightly)
      POST /api/mount/clear_events  hide the firmware events so far from /api/mount's
                                 "events" (the page's Clear messages) → mount status
      GET  /api/guide            camera calibration and tracking status (only with
                                 --mount; roboscope.mount.guide.Guide.status)
      POST /api/guide/calibrate  start a calibration on the centred target (~15 s,
                                 ~0.05° per axis in +); 409 if refused
      POST /api/guide/track      {"mode": "closed"|"open"|"sky", "target": optional
                                 body name}: start tracking (409 before a calibration,
                                 or without a sky model for "sky"; 400 for bad input)
      POST /api/guide/reacquire  {"target": optional planet or catalog star}: find the
                                 lock's target again, or another target, from the last
                                 lock and the sky model (goto, spiral, closed loop); 409
                                 if impossible (e.g. outside the goto window), 400 for
                                 an unknown target
      POST /api/guide/spiral     {"step_deg", "speed_dps", "max_radius_deg", "target"}
                                 (defaults 1, 0.15, 4, none): spiral search from here,
                                 in sky coordinates when a target is named; ■ stops it
      POST /api/guide/nudge      {"axis", "direction": ±1}: while closed loop holds,
                                 move its hold point one pad heartbeat's worth (the page's
                                 pad uses this instead of /api/mount/jog then); 409 if
                                 not holding
      POST /api/guide/stop       stop calibration, tracking or a spiral search
      POST /api/mount/goto       {"az": deg, "alt": deg, "approach": optional {"az": ±1,
                                 "alt": ±1}, the final move's direction per axis,
                                 default + on both} (mount degrees): start a goto
                                 in the background → mount status; poll GET
                                 /api/mount's "goto" for the outcome. 400 if outside
                                 the travel window. A jog, stop or calibrate cancels it.
                                 Mount refusals and faults → 409 with "error".
      GET  /api/network          Wi-Fi: active profile, SSID, address, saved profiles,
                                 last switch (network.py); {"available": false}
                                 without --network
      POST /api/network/switch   {"profile": name}: switch Wi-Fi in the background,
                                 back to the previous network if it doesn't come up
                                 → {"started": name}; 400 unknown or already active,
                                 409 refused (e.g. a switch already running)
      GET  /api/os_upgrade       {hostname: OS-upgrade state, log tail, days} for this
                                 Pi and (hub) the Zero; {} off a Pi (os_upgrade_state)
      POST /api/os_upgrade       start the OS upgrade on this Pi and (hub) the Zero, via
                                 the passwordless roboscope-os-upgrade command →
                                 {hostname: "started" | "already running" | "failed
                                 to start: ..."}; 409 off a Pi
      GET  /api/locate           star centroid in a *fresh* frame (one whose exposure
                                 started after the request, with the current exposure
                                 and gain). Query: k_sigma, min_snr, timeout_s.
      GET  /api/frame.npy        fresh analysis-grid frame as .npy (uint16), with
                                 X-Scale/X-Exposure-Us/X-Gain/X-Seq/X-Start-Ns headers
      GET  /api/raw              the next frame after `after` (query: after,
                                 timeout_s, passive=1, reduce=1|2|4, fps=<the fetcher's
                                 rate, for demand-matched capture>), raw little-endian
                                 uint16 bytes with X-Seq/X-Scale/X-Reduce/X-Start-Ns/
                                 X-Exposure-Us/X-Gain/X-Saturation/X-Wall-Time/X-Shape
                                 headers. reduce=k max-pools k×k analysis pixels
                                 (stars survive) and multiplies X-Scale by k. This is the
                                 feed for a downstream RemoteSource; with passive=1 the
                                 request doesn't count as activity for idle mode.
    Every response carries X-Now-Ns, the source's clock (the one Frame.start_ns uses).
    Camera settings persist across restarts on the Pis (`--settings-file`, default
    ~/.local/state/roboscope/camera_settings.json): loaded at start, saved on every
    change. Before 2026-12-06 a hub restart reset them to 10 ms × gain 1, which broke a
    re-acquire on the first night.
    /api/locate returns {"found": bool, "x", "y" (full-sensor px), and the StarFix
    fields, "frame": {seq, exposure_us, gain, start_ns, wall_time, scale, sensor_w,
    sensor_h}}. Coordinates are full-sensor pixel centres (x right,
    y down, raw sensor orientation; no flips applied).

    Streaming follows depth_camera's MjpegServer (depth_camera.common.mjpeg, on its
    GitHub main): stdlib ThreadingHTTPServer, `/` page, `/stream` as
    multipart/x-mixed-replace with boundary `frame`, one JPEG per frame shared by all
    viewers, loopback by default, port 0 for a free port, JPEG `--quality`. It differs
    deliberately in three ways:
      - (Raw view) JPEGs are made only while someone is watching, at most preview_fps, instead of
        on every publish. On the Pi Zero an encode costs ~200 ms, so encoding every
        frame would burn CPU with nobody watching.
      - simplejpeg instead of OpenCV, which is a heavy install on ARMv6.
      - A settings panel instead of forwarding keys and mouse events to the program.

    Display (raw view; preview only, never the data):
      - max-pooled down to preview_width, so small stars survive;
      - stretched to 8 bits, either "auto" (0.5th–99.95th percentile of a 1-in-16
        subsample) or "manual" (black/white in analysis ADU), via a lookup table for
        uint16 frames.
    Logging: the server logs to stderr (the systemd journal on the Pis; on the hub,
    `journalctl --user -u roboscope-camera`). Besides capture failures and refused
    POSTs, it logs each stream's opening and closing (client, frames, duration, why),
    and errors the page reports through /api/client_log.
    Overlays are drawn by the page, not into the image: it reads /stream itself (fetch,
    not <img>), so it knows each frame's X-Seq and X-Wall-Time and draws the frame
    stamp, the crosshair and the box around the last located star (status.last_fix)
    at screen resolution. Until 2026-11-27 they were drawn into the reduced image and
    came out blocky when the browser enlarged it.
"""

import argparse
import io
import json
import logging
import os
import select
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

from .client import PORT
from .sources import PREVIEW_SIZES, CameraSettings, CameraUnavailable, Frame
from .starfind import find_star, frame_stats, to_sensor_px

log = logging.getLogger("roboscope.camera.server")
IDLE_AFTER_S = 30.0                 # no requests or viewers for this long → idle mode
# Demand-matched capture: a downstream hub sends its fetch rate with /api/raw (`fps=`).
# While that is recent and nobody streams from this server directly, the capture rate
# is capped at DEMAND_HEADROOM × that rate (slightly faster, so each fetch finds a new
# frame), instead of the source's maximum.
DEMAND_TTL_S = 5.0
DEMAND_HEADROOM = 1.1
STATIC = Path(__file__).with_name("static")


RAW_REDUCE = (1, 2, 4)              # allowed /api/raw size reductions (per axis)
STREAM_POLL_S = 5.0                 # /stream: longest wait for a frame before checking the client
CLIENT_LOG_REPEAT_S = 60.0          # client_log: log the same browser message at most this often


def max_pool(img: np.ndarray, k: int) -> np.ndarray:
    """Max over k×k blocks (edge rows/columns that don't fill a block are dropped).

    Used to shrink frames for the preview (here and in render_preview), because the
    maximum keeps a small star visible where an average or a subsample could lose it.
    Powers of 2 are done by repeated halving with element-wise np.maximum on strided
    rows and columns: on the Pi Zero a k=2 pool took 72 ms the reshape-and-max way
    (2026-11-26). Other k use reshape-and-max.
    """
    if k == 1:
        return img
    h, w = (img.shape[0] // k) * k, (img.shape[1] // k) * k
    img = img[:h, :w]
    if k & (k - 1) == 0:                                   # power of 2
        while k > 1:
            img = np.maximum(img[0::2], img[1::2])
            img = np.maximum(img[:, 0::2], img[:, 1::2])
            k //= 2
        return img
    return img.reshape(h // k, k, w // k, k).max(axis=(1, 3))


def _encode_jpeg(gray: np.ndarray, quality: int = 70) -> bytes:
    """uint8 H×W → JPEG bytes (simplejpeg: from apt on the camera Pi, a main dependency elsewhere)."""
    import simplejpeg

    return simplejpeg.encode_jpeg(np.ascontiguousarray(gray[:, :, None]),
                                  quality=quality, colorspace="GRAY")


def render_preview(frame: Frame, s: CameraSettings) -> np.ndarray:
    """Raw-view display image (uint8) for the browser: reduced and stretched, no overlays.

    See module notes ("Display"). Overlays (crosshair, star box, frame stamp) are drawn
    by the page on top of the image, so they stay sharp at any preview size.
    """
    img = frame.image
    # Total reduction asked for by preview_size, less what the source already applied
    # (the hub's frames arrive reduced), and at least enough to fit preview_width.
    k = max(1, PREVIEW_SIZES[s.preview_size] // frame.reduce,
            int(np.ceil(img.shape[1] / s.preview_width)))
    img = max_pool(img, k)                                 # keep small stars
    if s.stretch == "auto":
        # From a 1-in-16 subsample: stars mostly fall outside it and display clipped to
        # white, which is fine for a preview. One hot pixel can't set the white point.
        lo, hi = np.percentile(img[::4, ::4], [0.5, 99.95])
    else:
        lo, hi = s.black, s.white
    hi = max(hi, lo + 1.0)
    if img.dtype == np.uint16:
        # Lookup table: one fancy-index instead of float maths on every pixel (~6× faster
        # on the Pi Zero).
        lut = np.clip((np.arange(65536, dtype=np.float32) - lo) * (255.0 / (hi - lo)),
                      0, 255).astype(np.uint8)
        out = lut[img]
    else:
        out = np.clip((img - lo) * (255.0 / (hi - lo)), 0, 255).astype(np.uint8)
    return out


class CameraServer:
    """Capture loop + HTTP server around one frame source (see module notes)."""

    def _load_settings(self) -> "CameraSettings | None":
        """The saved settings from `settings_file`, or None (missing, unreadable, invalid)."""
        if self.settings_file is None or not self.settings_file.exists():
            return None
        try:
            s = CameraSettings().updated(json.loads(self.settings_file.read_text()))
            log.info("camera settings loaded from %s", self.settings_file)
            return s
        except Exception as e:                       # bad file: defaults, but say so
            log.warning("ignoring saved camera settings %s: %s", self.settings_file, e)
            return None

    def _save_settings(self) -> None:
        """Write the current settings to `settings_file` (atomic replace; best effort)."""
        if self.settings_file is None:
            return
        try:
            self.settings_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.settings_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.settings.to_dict()))
            tmp.replace(self.settings_file)
        except OSError as e:
            log.warning("could not save camera settings to %s: %s", self.settings_file, e)

    def __init__(self, source, host: str = "127.0.0.1", port: int = PORT,
                 settings: CameraSettings | None = None, quality: int = 70, mount=None,
                 imu=None, network=None, settings_file: str | Path | None = None):
        self.source = source
        # Optional Wi-Fi status and switching (network.WifiNetwork on the hub,
        # FakeNetwork in the synthetic preview): serves /api/network*. None by default.
        self.network = network
        # Optional tube IMU (imu.ImuSampler on the Zero, imu.RemoteImu on the hub):
        # serves /api/imu for the /imu page. None by default.
        self.imu = imu
        # Optional mount steering (roboscope.mount.jog.MountJog on the hub): serves
        # /api/mount*. None on the Zero and by default.
        self.mount = mount
        # Camera-based calibration and tracking (roboscope.mount.guide.Guide, built by
        # main() on top of `mount` and this server's locate): serves /api/guide*.
        self.guide = None
        self._last_post_error, self._last_post_error_t = "", 0.0   # log rate limit
        self._client_msgs: dict[str, tuple[float, int]] = {}    # client_log rate limit
        self.quality = quality                # preview JPEG quality, 0–100
        self.info = source.info()
        # Settings survive restarts when `settings_file` is given (main(): the Pis): the
        # last applied settings are loaded here and saved on every change. A missing or
        # unreadable file falls back to the defaults (logged).
        self.settings_file = Path(settings_file) if settings_file else None
        self.settings = settings or self._load_settings() or CameraSettings()
        self._pending: CameraSettings | None = self.settings
        self.latest: Frame | None = None
        self.cond = threading.Condition()
        self.running = False
        self.fps = 0.0
        # The latest capture failure, shown in /api/status and on the page. Cleared by
        # the next successful capture, so it describes a current problem, not an old one
        # (every failure is also in the log, with its traceback).
        self.last_error = ""
        self.last_fix: dict | None = None
        self._jpeg_cache: tuple[int, bytes] = (-1, b"")
        self.last_activity = time.monotonic()  # any HTTP request
        self.streams = 0                       # open MJPEG viewers
        self.idle = False
        self._raw_waiters = 0                  # requests waiting for a raw, full-size frame
        self._demand = (0.0, 0.0)              # (fps, monotonic expiry) from /api/raw
        self._capture_cap: float | None = None # current set_max_fps value
        self.httpd = ThreadingHTTPServer((host, port), _make_handler(self))
        self.httpd.daemon_threads = True
        self.address = self.httpd.server_address

    # -- lifecycle -------------------------------------------------------------------

    def start(self) -> "CameraServer":
        self.running = True
        threading.Thread(target=self._capture_loop, name="capture", daemon=True).start()
        threading.Thread(target=self.httpd.serve_forever, name="http", daemon=True).start()
        log.info("serving on http://%s:%d", *self.address)
        return self

    def stop(self) -> None:
        self.running = False
        self.httpd.shutdown()
        self.httpd.server_close()
        with self.cond:
            self.cond.notify_all()

    def _capture_loop(self) -> None:
        last = time.monotonic()
        while self.running:
            try:
                if self._pending is not None:
                    pending, self._pending = self._pending, None
                    self.source.configure(pending)
                idle = (self.streams == 0
                        and time.monotonic() - self.last_activity > IDLE_AFTER_S)
                if idle != self.idle:
                    self.idle = idle
                    self.source.set_idle(idle)
                    log.info("idle mode %s", "on" if idle else "off")
                if hasattr(self.source, "want_raw"):      # someone needs a raw frame
                    self.source.want_raw = self._raw_waiters > 0
                if hasattr(self.source, "set_max_fps"):   # demand-matched capture
                    fps, until = self._demand
                    cap = (max(1.0, fps * DEMAND_HEADROOM)
                           if fps and time.monotonic() < until and self.streams == 0 else None)
                    if cap != self._capture_cap:
                        self._capture_cap = cap
                        self.source.set_max_fps(cap)
                        log.info("capture rate cap %s", f"{cap:.1f} fps" if cap else "off")
                frame = self.source.capture()
            except CameraUnavailable as e:             # NoCameraSource: expected, quiet
                if self.last_error != str(e):
                    log.warning("%s", e)
                self.last_error = str(e)
                continue
            except Exception as e:                     # keep serving; report in status
                self.last_error = f"{type(e).__name__}: {e}"
                log.exception("capture failed")
                time.sleep(1.0)
                continue
            self.last_error = ""                       # recovered: drop the stale message
            now = time.monotonic()
            self.fps = 0.8 * self.fps + 0.2 / max(now - last, 1e-6)
            last = now
            with self.cond:
                self.latest = frame
                self.cond.notify_all()
        self.source.close()
        if self.mount is not None:
            self.mount.close()
        if self.imu is not None:
            self.imu.close()

    # -- settings and frames ------------------------------------------------------

    def update_settings(self, changes: dict) -> CameraSettings:
        """Validate, clamp to the camera's limits, and queue for capture.

        Exposure and gain are clamped to the camera's range. If the source has
        `max_preview_fps(size)` (RemoteSource: the measured limit of the Zero's feed),
        preview_fps is clamped to it for the chosen preview size.
        """
        new = self.settings.updated(changes)
        e_lo, e_hi = self.info.get("exposure_ms_range", [0.01, 10000])
        g_lo, g_hi = self.info.get("gain_range", [1.0, 64.0])
        new = new.updated({"exposure_ms": min(max(new.exposure_ms, e_lo), e_hi),
                           "gain": min(max(new.gain, g_lo), g_hi)})
        if hasattr(self.source, "max_preview_fps"):
            cap = self.source.max_preview_fps(new.preview_size)
            new = new.updated({"preview_fps": min(new.preview_fps, cap)})
        self.settings = new
        self._pending = new
        self._save_settings()
        return new

    def _matches_settings(self, f: Frame) -> bool:
        want_us = self.settings.exposure_ms * 1000
        return (abs(f.exposure_us - want_us) <= max(0.05 * want_us, 100.0)
                and abs(f.gain - self.settings.gain) <= 0.05 * self.settings.gain + 0.05)

    def wait_fresh(self, timeout_s: float, full: bool = False) -> Frame:
        """A frame whose exposure started after this call, taken with current settings.

        Only frames with analysis data count (`has_image`; fast-view JPEG frames don't).
        With `full`, only a frame at the full analysis grid (`reduce == 1`) counts, and
        while this waits the capture loop sets the source's `want_raw`: the hub then
        fetches full-size raw frames, and in the fast view the camera switches to its
        raw setup. locate and the raw download use this.

        Raises:
            TimeoutError: none arrived within timeout_s.
        """
        t_req = self.source.now_ns()
        deadline = time.monotonic() + timeout_s
        with self.cond:
            if full:
                self._raw_waiters += 1
            try:
                while True:
                    f = self.latest
                    if (f is not None and f.has_image and f.start_ns >= t_req
                            and self._matches_settings(f) and (not full or f.reduce == 1)):
                        return f
                    left = deadline - time.monotonic()
                    if left <= 0 or not self.running:
                        raise TimeoutError("no fresh frame")
                    self.cond.wait(left)
            finally:
                if full:
                    self._raw_waiters -= 1

    def wait_next(self, after_seq: int, timeout_s: float, kind: str = "any") -> Frame | None:
        """The latest frame once one newer than `after_seq` arrives (or the latest on timeout).

        `kind` "image" waits for a frame with analysis data and meanwhile sets
        `want_raw` (via _raw_waiters), so a fast-view camera switches to raw frames;
        "jpeg" waits for a fast-view JPEG frame; "any" takes any frame. Callers check the
        returned frame's seq (and kind) themselves.
        """
        def ok(f):
            return (f is not None and f.seq > after_seq
                    and (kind == "any" or (f.has_image if kind == "image" else f.jpeg is not None)))
        with self.cond:
            if kind == "image":
                self._raw_waiters += 1
            try:
                self.cond.wait_for(lambda: ok(self.latest) or not self.running, timeout_s)
                return self.latest
            finally:
                if kind == "image":
                    self._raw_waiters -= 1

    def locate(self, k_sigma: float = 5.0, min_snr: float = 7.0,
               timeout_s: float | None = None) -> dict:
        # +10 s covers waking from idle (frames in flight at the idle period).
        timeout_s = timeout_s or 3 * self.settings.exposure_ms / 1000 + 10.0
        f = self.wait_fresh(timeout_s, full=True)
        fix = find_star(f.image, k_sigma=k_sigma, min_snr=min_snr,
                        saturation=f.saturation)
        meta = {"seq": f.seq, "exposure_us": f.exposure_us, "gain": f.gain,
                "start_ns": f.start_ns, "wall_time": f.wall_time, "scale": f.scale,
                "sensor_w": f.image.shape[1] * f.scale, "sensor_h": f.image.shape[0] * f.scale}
        if fix is None:
            out = {"found": False, "frame": meta}
        else:
            x, y = to_sensor_px(fix.x, fix.y, f.scale)
            out = {"found": True, **fix.to_dict(), "x": x, "y": y, "frame": meta}
        self.last_fix = out
        return out

    def preview_jpeg(self, frame: Frame) -> bytes:
        """The display JPEG for `frame`: its own JPEG (fast view), else rendered and cached."""
        if frame.jpeg is not None:
            return frame.jpeg
        seq, data = self._jpeg_cache
        if seq != frame.seq:
            data = _encode_jpeg(render_preview(frame, self.settings), self.quality)
            self._jpeg_cache = (frame.seq, data)
        return data

    def client_log(self, message: str, agent: str, addr: str) -> None:
        """Write a browser-reported error (POST /api/client_log) to this server's log.

        The page sends its stream failures and script errors here, so they end up in
        the hub's journal next to the server's own messages. A message repeated within
        CLIENT_LOG_REPEAT_S is counted, not logged again (the page retries every 2 s).
        """
        now = time.monotonic()
        last, n = self._client_msgs.get(message, (0.0, 0))
        if now - last < CLIENT_LOG_REPEAT_S:
            self._client_msgs[message] = (last, n + 1)
            return
        more = f" (repeated {n} more times)" if n else ""
        log.warning("browser %s [%s]: %s%s", addr, agent, message, more)
        self._client_msgs[message] = (now, 0)

    def status(self) -> dict:
        f = self.latest
        frame = None
        if f is not None:
            frame = {"seq": f.seq, "age_s": round(time.time() - f.wall_time, 2),
                     "exposure_us": f.exposure_us, "gain": round(f.gain, 3),
                     "kind": "image" if f.has_image else "jpeg"}
            if f.has_image:                        # stats need analysis data
                bg, noise = frame_stats(f.image)
                frame.update({"scale": f.scale, "reduce": f.reduce,
                              "shape": list(f.image.shape),
                              "background": round(bg, 1), "noise": round(noise, 2),
                              "max": float(f.image.max()),
                              "saturated_fraction": float((f.image >= f.saturation).mean())})
            else:
                frame["jpeg_bytes"] = len(f.jpeg)
        return {"info": self.info, "settings": self.settings.to_dict(),
                "fps": round(self.fps, 2), "idle": self.idle, "frame": frame, "last_error": self.last_error,
                "mount": self.mount is not None, "guide": self.guide is not None,
                "imu": self.imu is not None,
                "temperature_c": _cpu_temp(), "last_fix": self.last_fix,
                # this machine's (and on the hub, the Zero's) days since the last OS
                # upgrade; the page warns past os_upgrade_warn_days
                "os_upgrade_days": {**os_upgrade_days(),
                                    **self.info.get("upstream_os_upgrade_days", {})},
                "os_upgrade_warn_days": OS_UPGRADE_WARN_DAYS,
                # per preview size, when the source limits it (the hub); else null
                "max_preview_fps": ({k: self.source.max_preview_fps(k) for k in PREVIEW_SIZES}
                                    if hasattr(self.source, "max_preview_fps") else None)}

    def os_upgrade(self) -> dict:
        """GET /api/os_upgrade: {hostname: state} for this Pi and, on the hub, the Zero.

        See os_upgrade_state. The Zero's part comes from its own /api/os_upgrade
        (RemoteSource.os_upgrade, which also refreshes the Zero's upgrade age in
        status()); if it can't be reached, its entry is {"state": "unreachable"}.
        """
        out = os_upgrade_state()
        if hasattr(self.source, "os_upgrade"):
            try:
                out.update(self.source.os_upgrade())
            except (OSError, ValueError) as e:
                out[self._upstream_name()] = {"state": "unreachable", "error": str(e)}
        return out

    def start_os_upgrade(self) -> dict:
        """POST /api/os_upgrade: start the OS upgrade here and, on the hub, on the Zero.

        Returns {hostname: "started" | "already running" | "failed to start: ..."}.
        Both are started at once (each Pi downloads over its own network); progress is
        read with os_upgrade(). Raises RuntimeError off a Pi with no upstream (nothing
        to upgrade).
        """
        out = {socket.gethostname(): start_os_upgrade_here()} if _on_pi() else {}
        if hasattr(self.source, "start_os_upgrade"):
            try:
                out.update(self.source.start_os_upgrade())
            except (OSError, ValueError) as e:
                out[self._upstream_name()] = f"failed to start: {e}"
        if not out:
            raise RuntimeError("not on a Raspberry Pi: no OS to upgrade")
        log.info("OS upgrade requested: %s", out)
        return out

    def _upstream_name(self) -> str:
        """The upstream Pi's hostname, as its status reported it, else "camera Pi"."""
        return next(iter(self.info.get("upstream_os_upgrade_days", {})), "camera Pi")


OS_UPGRADE_STAMP = Path("/var/lib/roboscope/last-os-upgrade")   # touched by upgrade_pis.sh
OS_UPGRADE_WARN_DAYS = 30           # the page warns past this (as upgrade-age.py does)
PI_MODEL = Path("/proc/device-tree/model")       # says "Raspberry Pi ..." on a Pi


def os_upgrade_days(stamp: Path = OS_UPGRADE_STAMP) -> dict:
    """{hostname: days since the last OS upgrade, or None if none recorded}; {} off a Pi.

    Automatic upgrades are off on both Pis; scripts/upgrade_pis.sh upgrades them and
    touches `stamp`. CameraServer.status() reports this so the page can remind the user
    (with the Zero's value added on the hub; see RemoteSource.info). Off a Raspberry Pi
    (e.g. the synthetic source on the Mac) there is nothing to upgrade, so it is empty.
    """
    if not _on_pi():
        return {}
    try:
        days = round((time.time() - stamp.stat().st_mtime) / 86400, 1)
    except OSError:
        days = None
    return {socket.gethostname(): days}


def _on_pi() -> bool:
    """True on a Raspberry Pi (PI_MODEL names one), where there is an OS to upgrade."""
    try:
        return "Raspberry Pi" in PI_MODEL.read_text()
    except OSError:
        return False


# The OS upgrade the page's button starts (POST /api/os_upgrade). The command is the one
# thing the login user may run as root without a password (sudoers rule from the Pis'
# provision.sh); it starts the upgrade as its own systemd unit and returns at once
# (hardware/*/rootfs/usr/local/sbin/roboscope-os-upgrade, which writes STATE and LOG).
OS_UPGRADE_CMD = ("sudo", "-n", "/usr/local/sbin/roboscope-os-upgrade", "start")
OS_UPGRADE_STATE = Path("/var/lib/roboscope/os-upgrade.json")
OS_UPGRADE_LOG = Path("/var/log/roboscope-os-upgrade.log")
OS_UPGRADE_LOG_LINES = 12           # log lines sent to the page


def os_upgrade_state(state: Path = OS_UPGRADE_STATE, log_file: Path = OS_UPGRADE_LOG,
                     stamp: Path = OS_UPGRADE_STAMP) -> dict:
    """{hostname: this Pi's OS-upgrade state} for GET /api/os_upgrade; {} off a Pi.

    The state is roboscope-os-upgrade's STATE file ("state": "running", "done" or
    "failed", "pid", "started", "finished", "reboot_needed"), or {"state": "none"} if
    no upgrade has run through it. "running" with its pid gone becomes "interrupted"
    (the Pi lost power or rebooted mid-upgrade). Added: "log" (the last
    OS_UPGRADE_LOG_LINES lines of its log) and "days" (as os_upgrade_days).
    """
    if not _on_pi():
        return {}
    try:
        st = json.loads(state.read_text())
    except (OSError, ValueError):
        st = {"state": "none"}
    if st.get("state") == "running" and not _pid_alive(st.get("pid")):
        st["state"] = "interrupted"
    try:
        st["log"] = log_file.read_text(errors="replace").splitlines()[-OS_UPGRADE_LOG_LINES:]
    except OSError:
        st["log"] = []
    st["days"] = next(iter(os_upgrade_days(stamp).values()), None)
    return {socket.gethostname(): st}


def _pid_alive(pid) -> bool:
    """Whether process `pid` exists (it's root's, so "not permitted" also means alive)."""
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except (OSError, TypeError, ValueError, OverflowError):
        return False
    return True


def start_os_upgrade_here() -> str:
    """Start this Pi's OS upgrade (OS_UPGRADE_CMD); returns what happened, as text.

    "started" or "already running"; otherwise a failure message (e.g. no sudoers rule
    yet: provisioning hasn't been re-run since the button was added). Never raises for
    those, so the hub can still try the Zero.
    """
    try:
        r = subprocess.run(OS_UPGRADE_CMD, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"failed to start: {e}"
    if r.returncode == 0:
        return "started"
    if r.returncode == 2:
        return "already running"
    msg = (r.stderr or r.stdout).strip() or f"exit {r.returncode}"
    if "password is required" in msg:
        msg += " (no sudoers rule: re-run this Pi's deploy script to provision it)"
    return f"failed to start: {msg}"


def _cpu_temp() -> float | None:
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        return None


def _client_gone(sock: socket.socket) -> bool:
    """True if the peer has closed `sock` (or it is broken); never blocks.

    Used by the /stream handler while no frames arrive: it writes nothing then, so a
    failed write can't tell it the client left. A closed peer makes the socket readable
    with zero bytes; a live client sends nothing after its request, so it is not
    readable (any bytes it did send are only peeked, not consumed).
    """
    try:
        readable, _, _ = select.select([sock], [], [], 0)
        return bool(readable) and sock.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True


def _frame_headers(f: Frame) -> dict:
    """Headers that identify a frame: on /stream parts and /api/jpeg responses."""
    return {"X-Seq": f.seq, "X-Wall-Time": repr(f.wall_time), "X-Start-Ns": f.start_ns,
            "X-Exposure-Us": f.exposure_us, "X-Gain": f.gain}


def _make_handler(srv: CameraServer):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):            # route to logging, quietly
            log.debug("%s " + fmt, self.address_string(), *args)

        def _send(self, code: int, body: bytes, ctype: str, headers: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            # The source's clock (Frame.start_ns), so a RemoteSource downstream can
            # judge frame freshness in this server's terms.
            self.send_header("X-Now-Ns", str(srv.source.now_ns()))
            for k, v in (headers or {}).items():
                self.send_header(k, str(v))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj).encode(), "application/json")

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            if q.get("passive") != "1":                    # passive=1: doesn't count as
                srv.last_activity = time.monotonic()      # activity (see idle mode)
            try:
                if url.path in ("/", "/index.html"):
                    self._send(200, (STATIC / "index.html").read_bytes(),
                               "text/html; charset=utf-8")
                elif url.path in ("/m", "/m/", "/mobile.html"):
                    self._send(200, (STATIC / "mobile.html").read_bytes(),
                               "text/html; charset=utf-8")
                elif url.path == "/common.js":
                    self._send(200, (STATIC / "common.js").read_bytes(),
                               "text/javascript; charset=utf-8")
                elif url.path in ("/imu", "/imu.html"):
                    self._send(200, (STATIC / "imu.html").read_bytes(),
                               "text/html; charset=utf-8")
                elif url.path == "/api/imu" and srv.imu is not None:
                    self._json(srv.imu.snapshot(int(q["after"]) if "after" in q else None,
                                                int(q.get("max", 2400))))
                elif url.path == "/api/status":
                    self._json(srv.status())
                elif url.path == "/api/settings":
                    self._json(srv.settings.to_dict())
                elif url.path == "/api/locate":
                    self._json(srv.locate(float(q.get("k_sigma", 5.0)),
                                          float(q.get("min_snr", 7.0)),
                                          float(q["timeout_s"]) if "timeout_s" in q else None))
                elif url.path == "/api/frame.npy":
                    timeout = float(q.get("timeout_s", 3 * srv.settings.exposure_ms / 1000 + 5))
                    f = srv.wait_fresh(timeout, full=True)
                    buf = io.BytesIO()
                    np.save(buf, np.clip(f.image, 0, 65535).astype(np.uint16))
                    self._send(200, buf.getvalue(), "application/octet-stream",
                               {"X-Scale": f.scale, "X-Exposure-Us": f.exposure_us,
                                "X-Gain": f.gain, "X-Seq": f.seq, "X-Start-Ns": f.start_ns,
                                "Content-Disposition":
                                    f'attachment; filename="frame_{f.seq}.npy"'})
                elif url.path == "/api/raw":
                    # Next frame after `after` (RemoteSource's feed): analysis-grid
                    # uint16, little-endian, C order, no header in the body.
                    after = int(q.get("after", -1))
                    timeout = float(q.get("timeout_s", 3 * srv.settings.exposure_ms / 1000 + 5))
                    if "fps" in q:                 # the fetcher's rate: capture to match
                        srv._demand = (float(q["fps"]), time.monotonic() + DEMAND_TTL_S)
                    f = srv.wait_next(after, timeout, kind="image")
                    if f is None or f.seq <= after or not f.has_image:
                        raise TimeoutError("no new frame")
                    k = int(q.get("reduce", 1))
                    if k not in RAW_REDUCE:
                        raise ValueError(f"reduce must be one of {RAW_REDUCE}")
                    img = np.ascontiguousarray(max_pool(f.image, k), dtype="<u2")
                    self._send(200, img.tobytes(), "application/octet-stream",
                               {"X-Seq": f.seq, "X-Scale": f.scale * k, "X-Reduce": f.reduce * k,
                                "X-Start-Ns": f.start_ns,
                                "X-Exposure-Us": f.exposure_us, "X-Gain": f.gain,
                                "X-Saturation": f.saturation, "X-Wall-Time": repr(f.wall_time),
                                "X-Shape": f"{img.shape[0]},{img.shape[1]}"})
                elif url.path == "/api/jpeg":
                    # Next fast-view JPEG after `after` (RemoteSource's idle poll).
                    after = int(q.get("after", -1))
                    f = srv.wait_next(after, float(q.get("timeout_s", 10)), kind="jpeg")
                    if f is None or f.seq <= after or f.jpeg is None:
                        raise TimeoutError("no new JPEG (is the view 'fast'?)")
                    self._send(200, f.jpeg, "image/jpeg", _frame_headers(f))
                elif url.path == "/snapshot.jpg":
                    f = srv.latest or srv.wait_next(-1, 10)
                    if f is None:
                        raise TimeoutError("no frame yet")
                    self._send(200, srv.preview_jpeg(f), "image/jpeg")
                elif url.path == "/stream":
                    self._stream(q.get("type") == "octet")
                elif url.path == "/api/mount" and srv.mount is not None:
                    self._json(srv.mount.status())
                elif url.path == "/api/guide" and srv.guide is not None:
                    self._json(srv.guide.status())
                elif url.path == "/api/os_upgrade":
                    self._json(srv.os_upgrade())
                elif url.path == "/api/network":
                    self._json(srv.network.status() if srv.network is not None
                               else {"available": False})
                else:
                    self._json({"error": "not found"}, 404)
            except TimeoutError as e:
                self._json({"error": str(e)}, 504)
            except (ValueError, KeyError) as e:
                self._json({"error": str(e)}, 400)

        def do_POST(self):
            srv.last_activity = time.monotonic()
            path = urlparse(self.path).path
            m = srv.mount
            body = None
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected a JSON object")
                if path == "/api/settings":
                    self._json(srv.update_settings(body).to_dict())
                elif path == "/api/client_log":
                    srv.client_log(str(body.get("message", ""))[:500],
                                   str(body.get("agent", ""))[:120], self.client_address[0])
                    self._json({"ok": True})
                elif path == "/api/mount/jog" and m is not None:
                    self._json(m.jog(str(body.get("axis")), int(body.get("direction", 0)),
                                     float(body.get("speed", 0))))
                elif path == "/api/mount/stop" and m is not None:
                    self._json(m.stop(body.get("axis")))
                elif path == "/api/mount/calibrate" and m is not None:
                    self._json(m.calibrate())
                elif path == "/api/mount/clear_events" and m is not None:
                    self._json(m.clear_events())
                elif path == "/api/mount/goto" and m is not None:
                    self._json(m.goto(float(body["az"]), float(body["alt"]),
                                      body.get("approach")))
                elif path == "/api/guide/calibrate" and srv.guide is not None:
                    self._json(srv.guide.calibrate())
                elif path == "/api/guide/track" and srv.guide is not None:
                    self._json(srv.guide.track(str(body.get("mode", "closed")),
                                               body.get("target")))
                elif path == "/api/guide/reacquire" and srv.guide is not None:
                    self._json(srv.guide.reacquire(body.get("target")))
                elif path == "/api/guide/spiral" and srv.guide is not None:
                    self._json(srv.guide.spiral(float(body.get("step_deg", 1.0)),
                                                float(body.get("speed_dps", 0.15)),
                                                float(body.get("max_radius_deg", 4.0)),
                                                body.get("target") or None))
                elif path == "/api/guide/nudge" and srv.guide is not None:
                    self._json(srv.guide.nudge(str(body.get("axis")), int(body.get("direction", 0))))
                elif path == "/api/guide/stop" and srv.guide is not None:
                    self._json(srv.guide.stop())
                elif path == "/api/os_upgrade":
                    self._json(srv.start_os_upgrade())
                elif path == "/api/network/switch" and srv.network is not None:
                    self._json(srv.network.switch(str(body["profile"])))
                else:
                    self._json({"error": "not found"}, 404)
            except (ValueError, TypeError, KeyError) as e:
                log.warning("POST %s %s rejected: %s", path, body, e)
                self._json({"error": str(e)}, 400)
            except Exception as e:     # mount refusals (ControllerError) and port faults
                # Logged (at most once per message per 10 s: a held button repeats every
                # 200 ms), since the page is otherwise the only place these show.
                msg = f"{type(e).__name__}: {e}"
                if srv._last_post_error != msg or time.monotonic() - srv._last_post_error_t > 10:
                    log.warning("POST %s refused: %s", path, msg)
                    srv._last_post_error, srv._last_post_error_t = msg, time.monotonic()
                self._json({"error": msg}, 409)

        def _stream(self, octet: bool = False):
            """Multipart JPEG stream until the client leaves (see the module's API list).

            `octet` labels it application/octet-stream instead of multipart/x-mixed-
            replace (same bytes): for the page's fetch() reader, because browsers may
            treat the multipart type specially. Opening and closing are logged (who,
            frames sent, duration, why it ended).
            """
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream" if octet
                             else "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            seq, t_last, sent, t0, why = -1, 0.0, 0, time.monotonic(), "server stopped"
            client = f"{self.client_address[0]} {self.headers.get('User-Agent', '?')[:80]}"
            log.info("stream opened (%s): %s", "octet" if octet else "multipart", client)
            srv.streams += 1                               # GIL makes += safe enough
            try:
                while srv.running:
                    f = srv.wait_next(seq, STREAM_POLL_S)
                    if f is None or f.seq == seq:
                        if _client_gone(self.connection):   # no frames: no write to fail
                            why = "client went away (seen while no frames came)"
                            break
                        continue
                    fast = srv.settings.view == "fast"
                    if fast and f.jpeg is None:
                        # A raw frame taken for a locate in the fast view: skip it rather
                        # than render it (keeps the stream colour, spares the Zero's CPU).
                        seq = f.seq
                        continue
                    rate = srv.settings.fast_fps if fast else srv.settings.preview_fps
                    wait = 1.0 / rate - (time.monotonic() - t_last)
                    if wait > 0:
                        time.sleep(wait)
                        f = srv.latest
                        if fast and f.jpeg is None:
                            continue
                    seq, t_last = f.seq, time.monotonic()
                    jpg = srv.preview_jpeg(f)
                    # The X- headers identify the frame (browsers' <img> ignores them):
                    # the page draws its stamp from them, and a RemoteSource builds its
                    # Frame from them.
                    head = "".join(f"{k}: {v}\r\n" for k, v in _frame_headers(f).items())
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n"
                                     + f"{head}Content-Length: {len(jpg)}\r\n\r\n".encode()
                                     + jpg + b"\r\n")
                    sent += 1
            except (BrokenPipeError, ConnectionResetError) as e:
                why = f"client went away ({type(e).__name__})"
            except Exception as e:                         # a bug: log it, don't hide it
                why = f"error {type(e).__name__}: {e}"
                log.exception("stream failed")
            finally:
                srv.streams -= 1
                srv.last_activity = time.monotonic()
                log.info("stream closed after %d frames, %.1f s: %s (%s)",
                         sent, time.monotonic() - t0, why, client)

    return Handler


def make_mount(device: str):
    """A MountJog for `device` (a serial port, or "sim" for SimulatedController).

    Imports roboscope.mount (absolute, and pyserial) only here, so the camera package
    still runs on the Zero, where it is installed alone as `roboscope_camera` and never
    gets --mount. Counts per degree and the goto travel window
    (mount.test_motion_limit_deg) come from config/hardware_calibration.json.
    """
    from roboscope.calibration import HardwareCalibration
    from roboscope.mount.controller import MotorController, SimulatedController
    from roboscope.mount.jog import DEFAULT_LIMIT_DEG, MountJog

    cal = HardwareCalibration.load()
    cpd = cal.counts_per_degree()
    limit = cal.get("mount", "test_motion_limit_deg").value or DEFAULT_LIMIT_DEG
    if device == "sim":
        return MountJog(lambda: MotorController(SimulatedController(), counts_per_degree=cpd),
                        limit_deg=limit)
    return MountJog(lambda: MotorController.open(device, counts_per_degree=cpd),
                    limit_deg=limit)


def make_imu(source: str, remote_url: str):
    """The IMU for this server's role: the real MinIMU-9 on the Zero (`pi`), the
    upstream's forwarded (`remote`, the hub), or a simulated one (`synthetic`).

    On the Zero the sampler keeps retrying if the IMU is missing, so the page shows the
    reason (I2C off, not wired) and wiring it later needs no restart.
    """
    from .imu import ImuSampler, MinImu9V3, RemoteImu, SyntheticImu

    if source == "remote":
        return RemoteImu(remote_url)
    if source == "pi":
        return ImuSampler(MinImu9V3)
    return ImuSampler(SyntheticImu)


def wait_for_upstream(source, retry_s: float = 3.0) -> None:
    """Block until a RemoteSource's upstream (the Zero) answers `/api/status`.

    Used by `main()` on the hub so that a Zero that is still booting makes the hub wait,
    rather than exit and be restarted by systemd (and reopen the Uno's port) every few
    seconds. Logs the first failure and every tenth after it; never gives up.
    """
    n = 0
    while True:
        try:
            source.info()
            if n:
                log.info("upstream %s answered after %d tries", source.base_url, n + 1)
            return
        except (OSError, ValueError) as e:
            if n % 10 == 0:
                log.warning("waiting for upstream %s: %s", source.base_url, e)
            n += 1
            time.sleep(retry_s)


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--source", choices=("pi", "synthetic", "remote"), default="pi")
    p.add_argument("--remote-url", default="http://10.12.194.1:47623",
                   help="upstream camera server for --source remote (default: the Zero over USB)")
    p.add_argument("--host", default="127.0.0.1",
                   help="bind address (default loopback; reach it via an SSH tunnel; "
                        "the 3B+'s hub uses 0.0.0.0 to serve the network directly)")
    p.add_argument("--port", type=int, default=PORT, help="0 picks a free port")
    p.add_argument("--quality", type=int, default=70,
                   help="preview JPEG quality, 0-100 (lower: less Pi CPU and Wi-Fi)")
    p.add_argument("--mount", metavar="DEVICE",
                   help="also steer the mount from the page: the Uno's serial port "
                        "(hub only, e.g. /dev/ttyACM0), or 'sim' for a simulated mount")
    p.add_argument("--imu", choices=("auto", "off"), default="auto",
                   help="tube IMU: 'auto' samples the MinIMU-9 on I2C bus 1 (--source "
                        "pi), forwards the upstream's (remote) or simulates one "
                        "(synthetic); 'off' for none")
    p.add_argument("--network", choices=("off", "auto", "sim"), default="off",
                   help="Wi-Fi status and switching on the page: 'auto' on the 3B+ "
                        "(nmcli + the roboscope-wifi helper), 'sim' fakes it, 'off'")
    p.add_argument("--settings-file", default=None,
                   help="where camera settings are kept across restarts (default: "
                        "~/.local/state/roboscope/camera_settings.json for --source pi "
                        "and remote; none for synthetic; 'none' to disable)")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)
    if a.settings_file is None and a.source in ("pi", "remote"):
        a.settings_file = str(Path.home() / ".local/state/roboscope/camera_settings.json")
    if a.settings_file == "none":
        a.settings_file = None
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    from .sources import NoCameraSource, PicameraSource, RemoteSource, SyntheticSource

    if a.source == "pi":
        try:
            source = PicameraSource()
        except Exception as e:     # no camera, loose ribbon: still serve the IMU and status
            log.error("camera not available, serving without it: %s", e)
            source = NoCameraSource(f"{type(e).__name__}: {e}")
    elif a.source == "remote":
        source = RemoteSource(a.remote_url)
    else:
        source = SyntheticSource()
    if a.source == "remote":
        wait_for_upstream(source)
    # The mount is opened only once the camera is reachable. Opening the port resets the
    # Uno, and before this ordering the hub crash-looped while the Zero booted, resetting
    # the Uno ~8 times as the motor boards came up (hardware_findings.md, 2026-11-27).
    mount = make_mount(a.mount) if a.mount else None
    from .network import FakeNetwork, WifiNetwork
    network = {"auto": WifiNetwork, "sim": FakeNetwork}.get(a.network)
    srv = CameraServer(source, a.host, a.port, quality=a.quality, mount=mount,
                       imu=make_imu(a.source, a.remote_url) if a.imu == "auto" else None,
                       network=network() if network else None,
                       settings_file=a.settings_file)
    if mount is not None:
        from roboscope.mount.guide import make_guide
        srv.guide = make_guide(mount, srv.locate,
                               view=(lambda: srv.settings.view,
                                     lambda v: srv.update_settings({"view": v})))
    srv.start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()


if __name__ == "__main__":
    main()
