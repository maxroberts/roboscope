"""Frame sources for the camera server: the real Pi camera, and a simulated one.

Details:
    The server (`server.py`) talks to a source through these methods:
      - `configure(settings)`: apply a `CameraSettings`, reconfiguring the sensor mode
        if it changed;
      - `capture()`: block for the next `Frame`;
      - `set_idle(bool)`: slow the frame rate while nobody uses the camera (the
        server decides when; see server.py);
      - optional `set_max_fps(fps)`: cap the capture rate below the source's own
        maximum. The server uses it to capture only as fast as a downstream hub
        fetches, because capturing frames nobody uses cost the Zero ~46% of its CPU at
        10 fps (2026-11-26). PicameraSource and SyntheticSource have it.
      - `now_ns()`: the clock that `Frame.start_ns` uses;
      - `info()`: a dict describing the camera;
      - attribute `want_raw` (set by the server's capture loop before each capture): a
        locate or raw download is waiting for a full-size analysis frame. In the fast
        view, sources then deliver raw frames until it clears (see "Views" below).
    Only the server's capture thread calls them, so sources need not be thread-safe.

    Views (`CameraSettings.view`):
      - **"fast"** (default): a colour 640×480 preview, JPEG-compressed by the Zero's
        hardware encoder from the camera's processed (ISP) stream, at `fast_fps` (default
        30). These frames carry `Frame.jpeg` and no analysis image: they are for looking
        only (gamma, auto white balance, sharpening). Exposure and gain still apply.
        Without a raw stream in the camera setup this costs the Zero ~70% CPU at 30 fps;
        with one it maxed out at ~20 fps (hardware_findings.md, 2026-11-27 "hardware
        MJPEG preview"). When `want_raw` is set, the source switches to the raw setup,
        captures, and switches back RAW_HOLD_S after the last request.
      - **"raw"**: linear analysis-grid frames (below), rendered for display by the
        server; the original preview.

    `Frame.image` is on the *analysis grid*: the raw Bayer frame with 2×2 cells summed
    (starfind.bin_bayer), uint16, linear, with the black level still in it. `scale`
    is the number of full-sensor pixels per analysis pixel per axis: 2 for the
    full-resolution mode, 4 for the 2×2-binned sensor mode. Coordinates reported to
    clients are always full-sensor pixels (2592×1944 for the OV5647), so they don't
    depend on the mode.

    - `PicameraSource` (Pi only; imports picamera2 when constructed). Manual exposure
      and gain, with AE off. Raw setup: AWB off, raw unpacked 10-bit Bayer (SGBRG10), so
      no ISP processing affects the numbers. Fast setup: the full-sensor 1296×972 mode
      (the same field of view as the raw binned mode), a 640×480 ISP stream with AWB on,
      hardware MJPEG via picamera2's MJPEGEncoder, no raw stream. The ISP's lens-shading
      tables correct the colour shading measured through the telescope by default
      (`lens_shading`, `flatten_lens_shading`, lens_shading_ng102.json); changing that
      reopens the camera. Measured on the Pi (2026-11-25, picamera2
      from Trixie):
        - the raw buffer is uint8 (h, 2·w); `.view(uint16)` gives (h, w) with values
          right-aligned, 0..1023, so the 2×2-summed clip level is 4092;
        - ExposureTime runs 130 µs to 3.07 s, and AnalogueGain 1 to 63.94, but the
          sensor's gain is only analogue up to ~12; above it it multiplies digitally
          (measured 2026-11-29; hardware_calibration.json max_analogue_gain);
        - new controls appear in metadata 3 frames after set_controls;
        - SensorTimestamp uses CLOCK_BOOTTIME.
    - `SyntheticSource`: one Gaussian star plus background, shot noise and read noise,
      scaled by exposure × gain. Clipped like the real sensor. New settings take effect
      after a frame of latency, like real hardware. In the fast view it JPEG-encodes the
      same image (grayscale, simple stretch) instead of returning it. Used by the tests and for running
      the server and UI on the host (`--source synthetic`).
    - `NoCameraSource`: stands in when the Pi camera can't be opened (none connected,
      ribbon loose). It delivers no frames: `capture()` waits CAMERA_RETRY_S, then
      raises `CameraUnavailable` with the reason, which the server reports as its
      `last_error`. So the server keeps serving everything that doesn't need frames
      (the IMU, status, OS upgrades). It does not retry opening the camera; restart
      the service once one is connected.
    - `RemoteSource`: frames from *another* camera server, fetched from its `/api/raw`
      endpoint. The host Pi (3B+) runs a server with this source (`--source remote`)
      against the camera Zero's server over the USB link. The 3B+ then renders the
      preview, runs locate and serves the UI, and the Zero only captures, bins and sends
      frames. In the fast view it reads the Zero's MJPEG stream and passes the JPEGs on.
      Details are in the class docstring.
"""

import copy
import io
import json
import threading
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .starfind import bin_bayer

MODES = ("binned", "full")
VIEWS = ("fast", "raw")
# Fast view's ISP lens-shading tables (see flatten_lens_shading): "measured" corrects
# the colour shading measured through the telescope (MEASURED_SHADING), "flat" applies
# no correction across the frame, "stock" is the file as shipped (for the module's lens).
LENS_SHADING = ("measured", "flat", "stock")
MEASURED_SHADING = Path(__file__).with_name("lens_shading_ng102.json")
FAST_SIZE = (640, 480)          # fast-view JPEG size (4:3, the whole sensor field)
CAMERA_RETRY_S = 5.0            # NoCameraSource: seconds between its capture failures
RAW_HOLD_S = 1.5                # fast view: stay in the raw setup this long after a request
                                # (the fast stream pauses meanwhile, so keep it short)
# Preview sizes and their reduction of the analysis grid per axis (max-pooled, so stars
# survive). Through the hub, frames arrive from the Zero already reduced, which is what
# lets the preview run faster.
PREVIEW_SIZES = {"full": 1, "half": 2, "quarter": 4}


@dataclass
class CameraSettings:
    """Everything a client can change. Units: ms for exposure, linear analogue gain."""
    mode: str = "binned"                   # "binned" (1296×972 sensor mode) | "full"
    exposure_ms: float = 10.0
    gain: float = 1.0
    stretch: str = "auto"                  # display only: "auto" | "manual"
    black: float = 0.0                     # display only (manual stretch), analysis ADU
    white: float = 4000.0
    crosshair: bool = True                 # display only
    preview_fps: float = 2.0               # cap for the MJPEG stream (Pi CPU)
    preview_width: int = 648               # JPEG width for the stream
    preview_size: str = "full"             # "full" | "half" | "quarter" (PREVIEW_SIZES)
    view: str = "fast"                     # "fast" (colour JPEG) | "raw" (linear); see notes
    fast_fps: float = 30.0                 # fast-view frame rate (camera and stream)
    lens_shading: str = "measured"         # fast view: "measured" | "flat" | "stock" tables

    def updated(self, changes: dict) -> "CameraSettings":
        """A copy with `changes` applied and validated (not clamped; see CameraServer).

        Raises:
            ValueError: unknown key, unparseable value, or an invalid choice/range.
        """
        d = asdict(self)
        for k, v in changes.items():
            if k not in d:
                raise ValueError(f"unknown setting {k!r}")
            d[k] = type(d[k])(v) if not isinstance(d[k], bool) else _as_bool(v)
        s = CameraSettings(**d)
        if s.mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if s.stretch not in ("auto", "manual"):
            raise ValueError("stretch must be 'auto' or 'manual'")
        if s.view not in VIEWS:
            raise ValueError(f"view must be one of {VIEWS}")
        if s.lens_shading not in LENS_SHADING:
            raise ValueError(f"lens_shading must be one of {LENS_SHADING}")
        if not 1 <= s.fast_fps <= 30:
            raise ValueError("fast_fps must be 1-30 (30 measured on the Zero)")
        if s.preview_size not in PREVIEW_SIZES:
            raise ValueError(f"preview_size must be one of {tuple(PREVIEW_SIZES)}")
        # Only reject nonsense here; the server clamps to the camera's actual limits.
        if not (s.exposure_ms > 0 and s.gain > 0):
            raise ValueError("exposure_ms and gain must be > 0")
        if not 0.1 <= s.preview_fps <= 30 or not 64 <= s.preview_width <= 2592:
            raise ValueError("preview_fps or preview_width out of range")
        return s

    def to_dict(self) -> dict:
        return asdict(self)


def _as_bool(v) -> bool:
    if isinstance(v, str):
        return v.lower() in ("1", "true", "yes", "on")
    return bool(v)


@dataclass
class Frame:
    """One captured frame (see module notes).

    Built from either a ready analysis-grid `image`, or a `raw` Bayer array that is
    binned on first access to `.image` and then cached, or (fast view) only `jpeg`, a
    display JPEG with no analysis image (`has_image` is then False). Binning lazily matters on the
    Pi Zero: the capture loop runs continuously, but most frames are never looked at,
    and binning every one kept the CPU saturated (measured 2026-11-25).
    """
    image_: np.ndarray | None
    scale: int                 # full-sensor px per pixel of `image` (per axis; includes reduce)
    seq: int
    start_ns: int              # exposure start, in the source's now_ns() clock
    exposure_us: float         # as reported by the camera for this frame
    gain: float
    saturation: float          # analysis-grid value at/above which pixels are clipped
    wall_time: float = field(default_factory=time.time)
    raw: np.ndarray | None = None
    reduce: int = 1            # extra max-pool factor already applied (1 = full grid)
    jpeg: bytes | None = None  # fast view: the display JPEG (then no image or raw)

    @property
    def has_image(self) -> bool:
        """True if this frame has analysis data (raw view, or a raw frame in the fast view)."""
        return self.image_ is not None or self.raw is not None

    @property
    def image(self) -> np.ndarray:
        """Analysis-grid image (uint16), binned from `raw` on first use."""
        if self.image_ is None:
            self.image_ = bin_bayer(self.raw)   # racing threads at worst bin twice
            self.raw = None
        return self.image_


class SyntheticSource:
    """Simulated camera with one star (see module notes).

    Args:
        star_xy: star position in full-sensor pixels; change `star_xy` at any time.
        flux_per_ms: star electrons (≈ ADU at gain 1) per ms of exposure.
        fwhm_px: star FWHM in full-sensor pixels.
        sky_per_ms: background per sensor pixel per ms.
    """

    SENSOR = (2592, 1944)
    BLACK = 16 * 4             # 2×2-summed black level, like the OV5647's 16/px
    WHITE = 1023 * 4           # 10-bit clip, summed over 4 px

    def __init__(self, star_xy=(1296.0, 972.0), flux_per_ms=2000.0, fwhm_px=8.0,
                 sky_per_ms=0.05, read_noise=2.0, seed=0):
        self.star_xy, self.flux_per_ms, self.fwhm_px = star_xy, flux_per_ms, fwhm_px
        self.sky_per_ms, self.read_noise = sky_per_ms, read_noise
        self.rng = np.random.default_rng(seed)
        self._settings = CameraSettings()
        self._pending: CameraSettings | None = None
        self._seq = 0
        self._t0 = time.monotonic_ns()
        self._min_period_s = 0.0              # from set_max_fps (0 = uncapped)
        self._last_start = 0.0
        self.want_raw = False                 # set by the server (see module notes)

    def now_ns(self) -> int:
        return time.monotonic_ns() - self._t0

    def set_max_fps(self, fps: float | None) -> None:
        """Cap the frame rate (None: uncapped, as before)."""
        self._min_period_s = 1.0 / fps if fps else 0.0

    def info(self) -> dict:
        return {"model": "synthetic", "sensor_size": list(self.SENSOR),
                "exposure_ms_range": [0.01, 10000], "gain_range": [1.0, 64.0]}

    def configure(self, settings: CameraSettings) -> None:
        self._pending = settings              # takes effect after one more frame

    def set_idle(self, idle: bool) -> None:
        self.idle = idle                      # recorded only; capture speed unchanged

    def capture(self) -> Frame:
        s = self._settings
        scale = 4 if s.mode == "binned" else 2
        w, h = self.SENSOR[0] // scale, self.SENSOR[1] // scale
        wait = self._last_start + self._min_period_s - time.monotonic()
        if wait > 0:                          # set_max_fps cap
            time.sleep(wait)
        self._last_start = time.monotonic()
        start = self.now_ns()
        time.sleep(min(s.exposure_ms / 1000, 2.0) + 0.02)
        sx, sy = self.star_xy
        x, y = (sx + 0.5) / scale - 0.5, (sy + 0.5) / scale - 0.5
        sig = self.fwhm_px / scale / 2.3548
        yy, xx = np.mgrid[:h, :w]
        star = (self.flux_per_ms * s.exposure_ms / (2 * np.pi * sig**2)
                * np.exp(-((xx - x)**2 + (yy - y)**2) / (2 * sig**2)))
        sky = self.sky_per_ms * s.exposure_ms * scale**2
        e = self.rng.poisson(np.maximum(star + sky, 0)).astype(np.float32)
        adu = (e * s.gain + self.BLACK
               + self.rng.normal(0, self.read_noise * scale, (h, w)))
        img = np.clip(adu, 0, self.WHITE).astype(np.uint16)   # like the Pi
        self._seq += 1
        if s.view == "fast" and not self.want_raw:
            frame = Frame(None, scale, self._seq, start, s.exposure_ms * 1000, s.gain,
                          self.WHITE, jpeg=self._jpeg(img))
        else:
            frame = Frame(img, scale, self._seq, start, s.exposure_ms * 1000, s.gain, self.WHITE)
        if self._pending is not None:
            self._settings, self._pending = self._pending, None
        return frame

    def _jpeg(self, img: np.ndarray) -> bytes:
        """Fast-view stand-in: the frame stretched black-level..max to 8 bits, as a grayscale JPEG."""
        import simplejpeg

        top = max(float(img.max()) - self.BLACK, 1.0)
        g = np.clip((img.astype(np.float32) - self.BLACK) * (255.0 / top), 0, 255).astype(np.uint8)
        return simplejpeg.encode_jpeg(np.ascontiguousarray(g[:, :, None]), quality=70,
                                      colorspace="GRAY")

    def close(self) -> None:
        pass


class _JpegSink(io.BufferedIOBase):
    """Receives each JPEG from picamera2's MJPEGEncoder (via FileOutput) for PicameraSource.

    picamera2's FileOutput needs an io.BufferedIOBase and calls write() once per encoded
    frame, from the encoder's thread. The sink keeps only the latest JPEG with a counter
    and its arrival time, and wakes `PicameraSource.capture`.
    """

    def __init__(self):
        super().__init__()
        self.cond = threading.Condition()
        self.seq, self.data, self.t_ns, self.wall = 0, b"", 0, 0.0

    def writable(self) -> bool:
        return True

    def write(self, buf) -> int:
        with self.cond:
            self.data = bytes(buf)
            self.seq += 1
            self.t_ns = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
            self.wall = time.time()
            self.cond.notify_all()
        return len(buf)


def flatten_lens_shading(tuning: dict, shape: dict | None = None) -> dict:
    """A copy of a libcamera Raspberry Pi tuning dict with our own lens-shading tables.

    Why: the stock tables in the sensor's tuning file (e.g. ov5647.json) correct the
    camera module's own lens, which is gone at the telescope's prime focus (they mainly
    brighten the edges). The colour cast seen in the fast view (green centre, magenta
    edges) is a different, fixed pattern already present in the raw data: red and blue
    rise ~1.3-1.4x relative to green from centre to edge (measured 2026-11-29,
    hardware_findings.md). Used by PicameraSource for `lens_shading` "flat" (shape
    None) and "measured" (shape from MEASURED_SHADING, made by
    scripts/flat_field_fit.py).

    What changes:
      - rpi.alsc: each colour table (calibrations_Cr / calibrations_Cb, one per colour
        temperature) becomes its own mean, times `shape["cr"]` / `shape["cb"]` if given
        (correction factors, one per table cell; the measured ones are 1 at the frame
        centre and lower towards the edges). The same shape is used at every colour
        temperature (it was measured in one light);
      - rpi.alsc: luminance_lut is set to 1.0 everywhere (no edge brightening), and
        n_iter = 0 (the adaptive correction, which would re-learn a pattern from the
        image, is off);
      - with a shape only, rpi.awb: the ct_curve's r and b are multiplied by the boost
        libcamera gives the frame centre (`_centre_boost`). Why: libcamera divides each
        colour table by its own minimum, per channel (alsc.cpp compensateLambdasForCal,
        read 2026-11-29), so a table's level is lost: the measured shape (lowest at the
        edges) raises red and blue in the centre by centre/min instead of lowering them
        at the edges. AWB only moves along its colour-temperature curve, so it can't
        undo that, and the whole frame turned purple (2026-11-29). Scaling the curve
        tells AWB that grey now reads that much redder and bluer. Flat tables need no
        change (libcamera makes them all 1 either way).
    Everything else in the file is kept.

    Args:
        tuning: a version-2 tuning dict ({"version": 2.0, "algorithms": [{name: {...}}]}),
            e.g. from `Picamera2.load_tuning_file`. Not modified.
        shape: None (flat), or {"cr": [...], "cb": [...]} with one factor per table cell
            in the tables' order (row-major, 16x12 = 192 for the OV5647 file).
    Raises:
        ValueError: the tuning has no "rpi.alsc" algorithm, or a shape's length doesn't
            match the tables.
    """
    t = copy.deepcopy(tuning)
    for algo in t.get("algorithms", []):
        alsc = algo.get("rpi.alsc")
        if alsc is None:
            continue
        alsc["n_iter"] = 0
        for key, name in (("calibrations_Cr", "cr"), ("calibrations_Cb", "cb")):
            for cal in alsc.get(key, []):
                n = len(cal["table"])
                mean = sum(cal["table"]) / n
                factors = shape[name] if shape else [1.0] * n
                if len(factors) != n:
                    raise ValueError(f"shape {name} has {len(factors)} cells, table has {n}")
                cal["table"] = [round(mean * f, 4) for f in factors]
        if "luminance_lut" in alsc:
            alsc["luminance_lut"] = [1.0] * len(alsc["luminance_lut"])
        if shape:
            _scale_awb_curve(t, _centre_boost(shape["cr"]), _centre_boost(shape["cb"]))
        return t
    raise ValueError("tuning has no rpi.alsc algorithm")


def _centre_boost(factors: list) -> float:
    """Gain libcamera applies at the frame centre after dividing a table by its minimum.

    The centre is the mean of the 4 central cells for a 16x12 table (192 values, row-
    major), else the mean of all cells (small test tables).
    """
    if len(factors) == 192:
        centre = sum(factors[r * 16 + c] for r in (5, 6) for c in (7, 8)) / 4
    else:
        centre = sum(factors) / len(factors)
    return centre / min(factors)


def _scale_awb_curve(tuning: dict, r_scale: float, b_scale: float) -> None:
    """Multiply r and b of the rpi.awb ct_curve ([ct, r, b, ct, r, b, ...]) in place."""
    for algo in tuning.get("algorithms", []):
        awb = algo.get("rpi.awb")
        if awb and "ct_curve" in awb:
            c = awb["ct_curve"]
            for i in range(0, len(c), 3):
                c[i + 1] = round(c[i + 1] * r_scale, 5)
                c[i + 2] = round(c[i + 2] * b_scale, 5)


class CameraUnavailable(RuntimeError):
    """No camera to capture from (raised by `NoCameraSource.capture`)."""


class NoCameraSource:
    """Placeholder source for a server with no working camera (see module notes).

    `server.main()` uses it when `PicameraSource()` fails, so a Zero without a camera
    still serves the tube IMU. `info()` reports the OV5647's geometry (the page and
    clients expect a sensor size) plus `error`, the reason the camera failed to open.

    Args:
        reason: why the camera couldn't be opened, shown in errors and `info()`.
    """

    SENSOR = (2592, 1944)                 # the OV5647's, as PicameraSource reports

    def __init__(self, reason: str):
        self.reason = reason
        self.want_raw = False
        self._t0 = time.monotonic_ns()

    def now_ns(self) -> int:
        return time.monotonic_ns() - self._t0

    def info(self) -> dict:
        return {"model": "none", "error": self.reason, "sensor_size": list(self.SENSOR),
                "exposure_ms_range": list(PicameraSource.EXPOSURE_MS_RANGE),
                "gain_range": list(PicameraSource.GAIN_RANGE)}

    def configure(self, settings: CameraSettings) -> None:
        pass                              # nothing to apply

    def set_idle(self, idle: bool) -> None:
        pass

    def capture(self) -> Frame:
        """Wait CAMERA_RETRY_S (so the capture loop doesn't spin), then raise."""
        time.sleep(CAMERA_RETRY_S)
        raise CameraUnavailable(f"no camera: {self.reason}")

    def close(self) -> None:
        pass


class PicameraSource:
    """The Pi camera through picamera2, with a raw setup and a fast (hardware MJPEG) setup.

    The two camera setups (see module notes, "Views"):
      - raw: still configuration, raw SGBRG10 at RAW_SIZES[mode], an unused small main
        stream, AWB off. `capture()` returns raw Bayer frames (binned lazily).
      - fast: video configuration, the 1296×972 sensor mode forced (full field), a
        FAST_SIZE YUV420 main stream with AWB on, hardware-encoded by MJPEGEncoder into a
        `_JpegSink`; no raw stream. `capture()` returns the next JPEG as a Frame with
        `jpeg` set. Exposure and gain come from the settings; the frame's exposure,
        gain and start time are the commanded values and the JPEG's arrival time, not
        per-frame metadata (good enough for display; never used for measurement).
    Lens shading (`settings.lens_shading`, fast view only; raw frames bypass it): the
    ISP's tuning is fixed when the camera is opened, so a change closes the camera and
    opens it again (`_open`) with the stock tuning file ("stock"), or a copy made by
    `flatten_lens_shading`: "measured" (the default; corrects the fixed colour shading
    measured through the telescope, MEASURED_SHADING) or "flat" (no correction across
    the frame).
    In the fast view, `want_raw` (set by the server) switches to the raw binned setup
    until RAW_HOLD_S after the last request, then back. A switch stops and restarts the
    camera, and new controls apply ~3 frames later, so the first raw frame after a
    switch takes a few frame times (locate waits for a fresh, matching frame anyway).
    """

    RAW_SIZES = {"binned": (1296, 972), "full": (2592, 1944)}

    def __init__(self):
        self.cam = None
        self._shading = None                  # lens_shading the camera was opened with
        self._setup = None                    # ("raw", mode) | ("fast", "binned")
        self._settings: CameraSettings | None = None
        self._idle = False
        self._max_fps: float | None = None    # from set_max_fps (None: no extra cap)
        self._seq = 0
        self._sink = _JpegSink()
        self._sink_seq = 0                    # last JPEG returned by capture()
        self._raw_until = 0.0                 # fast view: stay raw until (monotonic)
        self.want_raw = False                 # set by the server (see module notes)
        self.white = 1023 * 4                 # 10-bit clip × 4 pixels per 2×2 cell
        self._model = None                    # sensor model, e.g. "ov5647" (from _open)
        # Open with the stock tuning first: that is how the model (which names the tuning
        # file to flatten) is learned. configure() then reopens for "flat".
        self._open("stock")

    def _open(self, shading: str) -> None:
        """(Re)open the camera with the tuning for `shading` (LENS_SHADING; class notes).

        Stops and closes an open camera first and leaves no setup configured
        (`_setup = None`), so the next `configure` or `capture` switches into one.
        Takes about a second on the Zero, so only `configure` calls it, on a change
        (and __init__, once, with "stock").

        libcamera reads the tuning (from the LIBCAMERA_RPI_TUNING_FILE environment
        variable that Picamera2(tuning=...) sets) when picamera2 starts its camera
        manager. So nothing here may touch the manager before Picamera2(tuning=...):
        calling Picamera2.global_camera_info() first made every open use the stock file
        (found on the Zero, 2026-11-29; hardware_findings.md). The model therefore comes
        from the previous open's camera_properties.
        """
        from picamera2 import Picamera2       # Pi only

        if self.cam is not None:
            self._stop()
            self.cam.close()
            self._setup = None
        tuning = None                         # None: the sensor's stock tuning file
        if shading in ("flat", "measured"):
            shape = json.loads(MEASURED_SHADING.read_text()) if shading == "measured" else None
            tuning = flatten_lens_shading(Picamera2.load_tuning_file(f"{self._model}.json"),
                                          shape)
        self.cam = Picamera2(tuning=tuning)
        self.props = self.cam.camera_properties
        self._model = self.props["Model"]
        self._shading = shading

    def _stop(self) -> None:
        """Stop the camera (and the encoder, in the fast setup), if started."""
        if self._setup is not None and self._setup[0] == "fast":
            self.cam.stop_recording()
        else:
            self.cam.stop()

    def now_ns(self) -> int:
        return time.clock_gettime_ns(time.CLOCK_BOOTTIME)

    # OV5647 limits measured from an unconfigured Picamera2's camera_controls on the Pi
    # (2026-11-25). Once configured, camera_controls reports limits tied to the current
    # FrameDurationLimits (it showed 66 ms / gain 16), which configure() changes on every
    # exposure, so those values can't be used for clamping.
    EXPOSURE_MS_RANGE = (0.13, 3066.985)
    GAIN_RANGE = (1.0, 63.9375)
    MIN_FRAME_US = 100_000              # raw setup: ≤ 10 fps; see _apply_controls()
    IDLE_FRAME_US = 1_000_000           # 1 fps while nobody is using the camera

    def info(self) -> dict:
        size = max(m["size"] for m in self.cam.sensor_modes)
        return {"model": self.props.get("Model"), "sensor_size": list(size),
                "exposure_ms_range": list(self.EXPOSURE_MS_RANGE),
                "gain_range": list(self.GAIN_RANGE)}

    def configure(self, settings: CameraSettings) -> None:
        self._settings = settings
        if settings.lens_shading != self._shading:
            self._open(settings.lens_shading)
        want = ("fast", "binned") if settings.view == "fast" else ("raw", settings.mode)
        if want != self._setup:
            self._switch(want)
        self._apply_controls()

    def _switch(self, setup: tuple) -> None:
        """Stop the camera (and encoder) and start it in `setup` (see the class notes)."""
        from picamera2.encoders import MJPEGEncoder, Quality
        from picamera2.outputs import FileOutput

        if self._setup is not None:
            self._stop()
        if setup[0] == "fast":
            cfg = self.cam.create_video_configuration(
                main={"size": FAST_SIZE, "format": "YUV420"},
                sensor={"output_size": self.RAW_SIZES["binned"], "bit_depth": 10},
                buffer_count=4)
            self.cam.configure(cfg)
            self._setup = setup
            self._apply_controls()
            self.cam.start_recording(MJPEGEncoder(), FileOutput(self._sink),
                                     quality=Quality.MEDIUM)
        else:
            cfg = self.cam.create_still_configuration(
                main={"size": (320, 240), "format": "YUV420"},   # unused but required
                raw={"size": self.RAW_SIZES[setup[1]], "format": "SGBRG10"},
                buffer_count=2)
            self.cam.configure(cfg)
            self._setup = setup
            self.cam.start()

    def set_max_fps(self, fps: float | None) -> None:
        """Cap the capture rate at `fps` (None: no extra cap).

        Takes effect like other controls, about 3 frames later. Only re-applies the
        controls when the cap actually changes.
        """
        if fps != self._max_fps:
            self._max_fps = fps
            if self._settings is not None:
                self._apply_controls()

    def set_idle(self, idle: bool) -> None:
        """Idle: stretch the frame period to IDLE_FRAME_US (exposure unchanged)."""
        self._idle = idle
        if self._settings is not None:
            self._apply_controls()

    def _apply_controls(self) -> None:
        settings = self._settings
        fast = self._setup is not None and self._setup[0] == "fast"
        exp_us = int(settings.exposure_ms * 1000)
        # Frame period: the exposure, but never shorter than the setup's floor: raw
        # MIN_FRAME_US (uncapped, the binned mode ran at ~15 fps and the Zero's CPU was
        # saturated by capture alone, which slowed every locate); fast 1/fast_fps.
        # IDLE_FRAME_US when idle; set_max_fps can slow it further.
        floor = int(1e6 / settings.fast_fps) if fast else self.MIN_FRAME_US
        if self._idle:
            floor = self.IDLE_FRAME_US
        elif self._max_fps:
            floor = max(floor, int(1e6 / self._max_fps))
        period = max(exp_us, floor)
        self.cam.set_controls({
            "AeEnable": False, "AwbEnable": fast,
            "ExposureTime": exp_us, "AnalogueGain": float(settings.gain),
            "FrameDurationLimits": (period, period + (0 if fast else 20_000))})

    def capture(self) -> Frame:
        s = self._settings
        if s.view == "fast":                  # raw frames only while someone needs them
            now = time.monotonic()
            if self.want_raw:
                self._raw_until = now + RAW_HOLD_S
            want = ("raw", "binned") if now < self._raw_until else ("fast", "binned")
            if want != self._setup:
                self._switch(want)
                self._apply_controls()
        if self._setup[0] == "fast":
            return self._capture_jpeg()
        req = self.cam.capture_request()
        try:
            md = req.get_metadata()
            raw = req.make_array("raw")
        finally:
            req.release()
        w = self.RAW_SIZES[self._setup[1]][0]
        self._seq += 1
        exp_us = float(md.get("ExposureTime", 0))
        # SensorTimestamp is CLOCK_BOOTTIME ns (checked on the Pi, 2026-11-25). Whether it
        # marks exposure start or readout start wasn't determined, so subtract the
        # exposure: this never calls a frame fresher than it is, and at worst a fresh
        # frame waits one more frame time.
        start = int(md["SensorTimestamp"]) - int(exp_us * 1000)
        return Frame(None, 2 if self._setup[1] == "full" else 4, self._seq, start, exp_us,
                     float(md.get("AnalogueGain", 0)), self.white,
                     raw=raw.view(np.uint16)[:, :w])     # binned lazily, see Frame

    def _capture_jpeg(self) -> Frame:
        """The next JPEG from the encoder (blocks up to 3 frame periods + 5 s)."""
        s = self._settings
        timeout = 3 * max(s.exposure_ms / 1000, 1 / s.fast_fps, 1.0 if self._idle else 0) + 5
        with self._sink.cond:
            if not self._sink.cond.wait_for(lambda: self._sink.seq > self._sink_seq, timeout):
                raise TimeoutError("no JPEG from the encoder")
            self._sink_seq = self._sink.seq
            data, t_ns, wall = self._sink.data, self._sink.t_ns, self._sink.wall
        self._seq += 1
        exp_us = s.exposure_ms * 1000
        return Frame(None, 4, self._seq, t_ns - int(exp_us * 1000), exp_us, s.gain, self.white,
                     wall_time=wall, jpeg=data)

    def close(self) -> None:
        self._stop()
        self.cam.close()


class RemoteSource:
    """Frames from another camera server (normally the Zero's, over USB); see module notes.

    Args:
        base_url: the upstream server, e.g. "http://10.12.194.1:47623".
        idle_pull_s: seconds between fetches while idle.
        timeout_s: HTTP timeout on top of 3 × the exposure.

    How it works:
        - `capture()` asks `/api/raw?after=<last upstream seq>&reduce=k` for the next
          frame the upstream captured, so frames are skipped rather than repeated.
          - The size k comes from the server's `preview_size`.
          - Fetches are paced to its `preview_fps`, which the server caps at
            `max_preview_fps(size)` (MAX_PREVIEW_FPS, measured on the Zero).
          - Each active fetch also sends `fps=<preview_fps>`, so the upstream caps its
            capture rate to match (demand-matched capture, server.py).
        - **Fast view** (`view == "fast"`): it keeps one MJPEG stream open to the
          upstream's `/stream` and returns each part as a Frame with `jpeg` (no image),
          so the hub passes the Zero's JPEGs through without decoding. Each part's
          headers carry the frame's sequence number, start time, exposure, gain and
          wall time. While idle it closes the stream and fetches single JPEGs from
          `/api/jpeg` with `passive=1` every idle_pull_s, so the Zero can idle too.
          Stream parts don't update the clock offset (see now_ns below): a part may sit
          in buffers before it is read, which would make the bound unsafe.
        - **Full frames on demand:** while the server sets `want_raw` (a locate or a raw
          download is waiting for a fresh full-resolution frame), fetches are raw
          `/api/raw` at full size (k=1) and unpaced, in either view (the Zero then
          switches to its raw setup by itself). So star positions keep full accuracy
          whatever the preview size or view.
        - Frames get this source's own sequence numbers (1, 2, 3, …), because the
          upstream's restart from 1 whenever its server restarts. That would stall
          `wait_next` and MJPEG viewers here.
        - After any failed fetch, it forgets the upstream sequence number, so the next
          fetch takes the upstream's latest frame. A restarted upstream (new numbering)
          or a dropped link then recovers by itself. Found 2026-11-26: the hub kept
          asking for frames after the old number and got only timeouts. It also sends
          its sensor settings again before the next fetch, because a restarted upstream
          comes back with defaults, and locate would wait for frames matching this
          server's settings.
        - While idle, it fetches with `passive=1`, which doesn't count as activity
          upstream, so the Zero can drop to its own idle frame rate.
        - `configure()` forwards only the sensor settings (mode, exposure_ms, gain, view,
          fast_fps, lens_shading) to the upstream's `/api/settings`. Display settings stay with this
          server.
        - `os_upgrade()` / `start_os_upgrade()` pass the page's OS-upgrade requests on
          to the upstream's /api/os_upgrade (server.CameraServer.os_upgrade), so one
          button upgrades both Pis.
        - `now_ns()` estimates the upstream's clock (which `Frame.start_ns` uses) from
          the `X-Now-Ns` header of each response, as a safe upper bound:
          upstream_now - local_send_time. A frame is therefore never judged fresher
          than it is; at worst, a locate waits for one more frame.
        - The upstream's settings can also be changed directly (by a client tunnelled
          to the Zero). The next `configure()` here overwrites them, but until then
          this server's settings and the frames can disagree, and locate would wait
          until they match.

    Raises (from capture/configure/info): OSError, urllib errors, or ValueError on a
    malformed response. The server's capture loop logs them and retries after 1 s.
    """

    SENSOR_KEYS = ("mode", "exposure_ms", "gain", "view", "fast_fps", "lens_shading")
    # Highest preview rate per preview size that the Zero sustains while feeding this
    # source over USB (binned mode), with demand-matched capture. Measured 2026-11-26
    # from the 3B+, each rate in isolation and twice (hardware_findings.md, "preview size
    # and fps limits" and "demand-matched capture"). Rule: delivered at 97% or better
    # of target with at least 10% of the Zero's CPU idle in both repeats. One half/7
    # repeat fell short while the Zero woke from idle mode, with 27% CPU free, so it is
    # counted as a wake-up delay, not a capacity limit. The next rate up failed: full 7
    # (6-8% idle), half 8 (9% idle once), quarter 9 (8% idle).
    MAX_PREVIEW_FPS = {"full": 6.0, "half": 7.0, "quarter": 8.0}

    def __init__(self, base_url: str, idle_pull_s: float = 1.0, timeout_s: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.idle_pull_s, self.timeout_s = idle_pull_s, timeout_s
        self.want_raw = False                 # set by the server's capture loop
        self._stream = None                   # open upstream /stream response (fast view)
        self._seq = 0                         # this source's frame numbers
        self._up_seq = -1                     # last upstream seq fetched (-1: take latest)
        self._idle = False
        self._last_pull = 0.0
        self._exposure_ms = 10.0
        self._settings: CameraSettings | None = None   # last sensor settings sent
        self._resend = False                  # send them again before the next fetch
        self._offset_ns: int | None = None    # upstream clock - local monotonic (bound)
        self._info: dict | None = None

    def _get(self, path: str, timeout_s: float):
        t_send = time.monotonic_ns()
        r = urllib.request.urlopen(self.base_url + path, timeout=timeout_s)
        now = r.headers.get("X-Now-Ns")
        if now is not None:                   # tightest upper bound seen so far
            off = int(now) - t_send
            self._offset_ns = off if self._offset_ns is None else min(self._offset_ns, off)
        return r

    def now_ns(self) -> int:
        if self._offset_ns is None:
            self._get("/api/status", self.timeout_s).close()
        return time.monotonic_ns() + self._offset_ns

    def info(self) -> dict:
        if self._info is None:
            with self._get("/api/status", self.timeout_s) as r:
                up = json.load(r)
            # The upstream's OS-upgrade age rides along for this server's status (as of
            # this first fetch; see server.os_upgrade_days).
            self._info = {**up["info"], "via": self.base_url,
                          "upstream_os_upgrade_days": up.get("os_upgrade_days", {})}
        return self._info

    def os_upgrade(self) -> dict:
        """The upstream's OS-upgrade state ({hostname: state}, its GET /api/os_upgrade).

        Asked with passive=1 (doesn't wake the Zero from idle mode). Also refreshes the
        upstream's upgrade age that info() carries (fetched only once otherwise), in
        place, so the server's status shows it without a restart.
        """
        with self._get("/api/os_upgrade?passive=1", self.timeout_s) as r:
            up = json.load(r)
        if self._info is not None:
            self._info["upstream_os_upgrade_days"] = {h: s.get("days") for h, s in up.items()}
        return up

    def start_os_upgrade(self) -> dict:
        """Start the upstream's OS upgrade (its POST /api/os_upgrade); {hostname: result}.

        Raises urllib's HTTPError (an OSError) if the upstream refuses, e.g. 409 when it
        isn't a Pi.
        """
        req = urllib.request.Request(self.base_url + "/api/os_upgrade", data=b"{}",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
            return json.load(r)

    def max_preview_fps(self, preview_size: str) -> float:
        """The server's cap on preview_fps for this preview size (see MAX_PREVIEW_FPS)."""
        return self.MAX_PREVIEW_FPS[preview_size]

    def configure(self, settings: CameraSettings) -> None:
        body = json.dumps({k: getattr(settings, k) for k in self.SENSOR_KEYS}).encode()
        req = urllib.request.Request(self.base_url + "/api/settings", data=body,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=self.timeout_s).close()
        self._settings, self._resend = settings, False
        self._exposure_ms = settings.exposure_ms

    def set_idle(self, idle: bool) -> None:
        self._idle = idle

    def capture(self) -> Frame:
        s = self._settings or CameraSettings()
        if s.view == "fast" and not self.want_raw:
            return self._capture_fast(s)
        self._close_stream()
        full = self.want_raw
        if not full:                          # a waiting locate isn't held back by pacing
            period = self.idle_pull_s if self._idle else 1.0 / s.preview_fps
            wait = self._last_pull + period - time.monotonic()
            if wait > 0:
                time.sleep(wait)
        self._last_pull = time.monotonic()
        k = 1 if full else PREVIEW_SIZES[s.preview_size]
        wait_s = 3 * self._exposure_ms / 1000 + 5
        # fps: our fetch rate, so the upstream captures only about that fast.
        q = (f"/api/raw?after={self._up_seq}&timeout_s={wait_s:g}&reduce={k}"
             + ("&passive=1" if self._idle else f"&fps={s.preview_fps:g}"))
        try:
            if self._resend and self._settings is not None:
                self.configure(self._settings)
            with self._get(q, wait_s + self.timeout_s) as r:
                h = r.headers
                body = r.read()
            shape = tuple(int(v) for v in h["X-Shape"].split(","))
            image = np.frombuffer(body, dtype="<u2").reshape(shape)
            self._up_seq = int(h["X-Seq"])
        except Exception:
            self._up_seq = -1                 # upstream restarted or link dropped
            self._resend = True
            raise
        self._seq += 1
        return Frame(image, int(h["X-Scale"]), self._seq, int(h["X-Start-Ns"]),
                     float(h["X-Exposure-Us"]), float(h["X-Gain"]), float(h["X-Saturation"]),
                     wall_time=float(h["X-Wall-Time"]), reduce=int(h.get("X-Reduce", 1)))

    def _capture_fast(self, s: CameraSettings) -> Frame:
        """Next fast-view JPEG: from the open stream, or (idle) one passive /api/jpeg fetch."""
        wait_s = 3 * max(s.exposure_ms / 1000, 1 / s.fast_fps) + 5
        try:
            if self._resend and self._settings is not None:
                self.configure(self._settings)
            if self._idle:
                self._close_stream()
                wait = self._last_pull + self.idle_pull_s - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self._last_pull = time.monotonic()
                q = f"/api/jpeg?after={self._up_seq}&timeout_s={wait_s:g}&passive=1"
                with self._get(q, wait_s + self.timeout_s) as r:
                    h = {k.lower(): v for k, v in r.headers.items()}
                    data = r.read()
            else:
                if self._stream is None:
                    self._stream = urllib.request.urlopen(self.base_url + "/stream",
                                                          timeout=wait_s + self.timeout_s)
                h, data = self._read_part()
            self._up_seq = int(h["x-seq"])
        except Exception:
            self._close_stream()
            self._up_seq = -1                 # upstream restarted or link dropped
            self._resend = True
            raise
        self._seq += 1
        return Frame(None, 4, self._seq, int(h["x-start-ns"]), float(h["x-exposure-us"]),
                     float(h["x-gain"]), 4092.0, wall_time=float(h["x-wall-time"]), jpeg=data)

    def _read_part(self) -> tuple[dict, bytes]:
        """One multipart part from the open stream: (lower-cased headers, body)."""
        h = {}
        while True:
            line = self._stream.readline()
            if not line:
                raise ConnectionError("upstream stream ended")
            line = line.strip()
            if not line:
                if h:                         # blank line after the part headers
                    break
                continue                      # the CRLF that ends the previous part
            if line.startswith(b"--"):        # boundary
                continue
            k, _, v = line.decode("latin-1").partition(":")
            h[k.strip().lower()] = v.strip()
        return h, self._stream.read(int(h["content-length"]))

    def _close_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.close()
            except OSError:
                pass
            self._stream = None

    def close(self) -> None:
        self._close_stream()
