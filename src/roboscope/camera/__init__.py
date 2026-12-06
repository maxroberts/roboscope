"""Camera: the camera server (on both Pis), its client, and star finding.

Details:
    The narrow camera (Pi Zero W + OV5647 at the focuser) is served in two layers, both
    by `server.py`:
      - **Camera Zero** (`--source pi`, system service `roboscope-camera`): owns the
        camera. In the default **fast view** it streams colour JPEGs made by the
        camera's hardware encoder (640×480, up to 30 fps, ~20 KB each; `/stream`), with
        the sensor's fixed colour shading corrected by measured tables by default
        (`lens_shading`; sources.flatten_lens_shading, lens_shading_ng102.json); in
        the **raw view**, and briefly in the fast view whenever a locate or raw download
        needs one, it captures linear raw frames, bins them and offers them on
        `/api/raw`. It listens on
        0.0.0.0, but a systemd IP filter admits only the Zero itself and the host Pi's
        USB address.
      - **Host Pi, 3B+** (`--source remote`, user service `roboscope-camera`): the
        *hub*. In the fast view `sources.RemoteSource` reads the Zero's JPEG stream and
        passes the JPEGs to viewers unchanged (measured 2026-11-27: 29.6 fps, frames
        ~16 ms old at the hub). In the raw view it fetches frames over the USB link at
        the preview's size and rate. `preview_size` is full, half or quarter (the Zero
        max-pools before sending), and `preview_fps` is capped per size at the measured
        limits: 6, 7 and 8 fps. The Zero captures only ~1.1× as fast as the hub fetches
        (demand-matched capture). Locate and raw downloads always fetch full-size frames.
        The hub renders the raw-view preview, runs locate and serves the UI on all the
        3B+'s addresses (http://roboscope.local/, port 80 redirected to 47623). The page draws the stream into a canvas with its own overlays
        (crosshair, star box, frame stamp and age), a "true colour" toggle, display-only
        orientation (shown rotated 180° by default, with horizontal/vertical flips on
        top) and the lens-shading choice.
        With `--mount /dev/ttyACM0` the UI also steers the mount
        (`roboscope.mount.jog`, imported only then, so the Zero never needs it), and
        its Tracking panel runs calibration, tracking, re-acquire/find and spiral
        searches (`roboscope.mount.guide`, built on the hub's own locate and, with
        data/site.json, a sky model). On the Pis the camera settings persist across
        restarts (~/.local/state/roboscope/camera_settings.json).
        The UI is two pages sharing `static/common.js`: the full page `/`
        (`static/index.html`) and the phone page `/m` (`static/mobile.html`), where
        phones are sent. With `--network auto` (the hub) the UI's Network panel shows the 3B+'s Wi-Fi
        and switches between its saved networks (`network.py`; nmcli, plus the
        passwordless roboscope-wifi helper, which returns to the previous network if
        the new one doesn't come up).
      - **Tube IMU** (Pololu MinIMU-9 v3 on the Zero's I2C; `imu.py`): the Zero's
        server samples it at 20 Hz into a 120 s buffer and serves `/api/imu`; the hub
        forwards it; the page `/imu` (`static/imu.html`) plots accelerometer, gyro and
        magnetometer with elevation, roll and a rough heading. Board frame,
        uncalibrated.
    Clients:
      - `client.py`: `connect()` returns a `CameraClient` for the hub, directly on the
        3B+ and through an SSH tunnel to `roboscope.local` elsewhere.
        `CameraClient.locate()` is the finder that `align.AlignmentSession` expects:
        full-sensor (x, y) pixels of the star in a frame taken after the call, or None.
      - Browsers: http://roboscope.local/ directly (phones get `/m`).
        `scripts/camera_view.py` and `scripts/camera_view_via_host.sh` (plain ssh) are
        the older route, kept for networks the Mac reaches only by SSH: the same tunnel
        plus a browser, shared on the LAN by default (no login).
    Modules:
      - `starfind`: numpy-only star detection and centroid (on the hub, and on the Zero
        for its own locate).
      - `sources`: `CameraSettings`, `Frame`, `PicameraSource` (picamera2, raw 10-bit
        Bayer, manual exposure; Zero only), `SyntheticSource` (simulated star, for tests
        and running the UI anywhere), `RemoteSource` (frames from another server) and
        `NoCameraSource` (no frames; lets a Zero without a camera still serve the IMU;
        server streams then end when their client leaves, via a socket check).
      - `server`: capture thread + HTTP API + MJPEG preview.
      - `imu`: the IMU reader (stdlib I2C), `ImuSampler`, `SyntheticImu`, `RemoteImu`.
      - `client`: `CameraClient` (camera, mount and IMU calls), `SshTunnel`, `connect`.
      - `network`: the Network panel's back end (`WifiNetwork` on the 3B+: nmcli and the
        roboscope-wifi helper; `FakeNetwork` for the synthetic preview and tests).
      - `static/`: the pages (`index.html` full, `mobile.html` phone, `imu.html` plots)
        and their shared `common.js`.

    Deployment:
      - `scripts/deploy_camera_pi.sh` copies this directory to the Zero as
        /opt/roboscope/roboscope_camera. Every module uses relative imports only and
        needs only numpy and the stdlib (plus picamera2/simplejpeg there), so this
        package must not import anything else from roboscope.
      - `scripts/deploy_host_pi.sh` puts the whole repo on the 3B+ and restarts the hub.

    Data conventions:
      - Frames are linear raw counts with 2×2 Bayer cells summed (no ISP processing).
      - Positions are full-sensor pixel centres (2592×1944; x right, y down) in raw
        sensor orientation, whatever the sensor mode.

    Measured (2026-11-26, binned mode, hub pulling 4 fps, one viewer):
      - **Zero:** capture is capped at 10 fps. The server process used 65% of the CPU
        (24% idle). Each frame shipped costs about what rendering a preview frame used
        to.
      - **Zero idle:** with no hub activity for 30 s the hub fetches passively, the Zero
        drops to 1 fps, and its server uses ~12% CPU.
      - **3B+:** the hub uses ~10% CPU.
      - **From the Mac through a tunnel to the hub:** round trip 30 ms, preview 2 fps,
        frame age at the hub 0.2–0.45 s, locate ~0.5 s, raw frame 0.4–0.6 s.
      - **Before the hub** (preview rendered on the Zero, viewers tunnelled to it), the
        Zero's server used 51% with one viewer. But any viewer over the Zero's Wi-Fi saw
        1.6 s average pings until its power save was turned off.
"""

from .client import CameraClient, CameraError, SshTunnel, connect
from .starfind import StarFix, bin_bayer, find_star

__all__ = ["CameraClient", "CameraError", "SshTunnel", "StarFix", "bin_bayer", "connect",
           "find_star"]
