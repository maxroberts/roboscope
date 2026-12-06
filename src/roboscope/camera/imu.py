"""Tube IMU (Pololu MinIMU-9 v3 on the camera Zero's I2C): reader, sampler, and hub proxy.

Details:
    The IMU sits on the telescope tube, wired to the camera Zero's I2C pins
    (documentation/wiring_imu_zero.md; plan in documentation/hardware_plan_imu.md),
    so the Zero's camera server samples it and serves `/api/imu`; the hub forwards that (`RemoteImu`), and the page `/imu`
    (static/imu.html) plots it. Like the rest of `roboscope.camera` this file runs on
    the Zero as `roboscope_camera`: stdlib only, no numpy needed.

    Pieces:
      - `I2CDevice`: one 7-bit address on /dev/i2c-N via the `I2C_SLAVE` ioctl; a
        register read is a 1-byte write of the address, then a read.
      - `MinImu9V3`: finds and configures the two chips, reads raw counts. Register
        values follow Pololu's Arduino drivers (lsm303-arduino and l3g-arduino,
        `enableDefault()`, read 2026-11-30 [1][2]):
          - LSM303D (accel + mag, 0x1D, or 0x1E with SA0 low; WHO_AM_I 0x0F = 0x49):
            CTRL2 0x21 = 0x00 (±2 g), CTRL1 0x20 = 0x57 (accel 50 Hz, all axes),
            CTRL5 0x24 = 0x64 (mag high resolution, 6.25 Hz), CTRL6 0x25 = 0x20
            (±4 gauss), CTRL7 0x26 = 0x00 (continuous). Outputs: accel from 0x28, mag
            from 0x08.
          - L3GD20H (gyro, 0x6B, or 0x6A; WHO_AM_I 0x0F = 0xD7): LOW_ODR 0x39 = 0x00,
            CTRL4 0x23 = 0x00 (±245 °/s), CTRL1 0x20 = 0x6F (~189 Hz, 50 Hz
            bandwidth, all axes). Output from 0x28.
        Multi-byte reads set bit 7 of the register address (auto-increment); each
        axis is a little-endian int16, x, y, z.
      - Units: accel in g at 1/16384 g per count, gyro in °/s at 1/114 °/s per count
        (Pololu's READMEs: "16384 corresponds to approximately 1 g" at ±2 g, "114
        corresponds to approximately 1 dps" at ±250 dps). ST's datasheets [3][4] give
        0.061 mg/LSB at ±2 g (16,393 counts per g, so 16384 reads 0.05% high, well
        inside what the accelerometer calibration fixes) and 8.75 mdps/digit at
        ±245 °/s (114.3 per °/s); they also confirm the WHO_AM_I values and I2C
        addresses above. The magnetometer stays in raw counts (0.160 mgauss per count
        at ±4 gauss [3]): it is uncalibrated anyway (hard/soft iron), and a heading doesn't
        depend on its scale. The magnetometer only updates at 6.25 Hz, so at the
        sampling rate it shows steps.
      - Version check: a MinIMU-9 v2 (LSM303DLHC at 0x19/0x1E, L3GD20 WHO_AM_I 0xD4)
        is recognized and refused with a clear error, since its registers differ.
      - `SyntheticImu`: a fake for the tests and `--source synthetic` (a slow wobble
        around a 30° board tilt, plus noise).
      - `ImuSampler`: a thread reading the IMU at `rate_hz` (default 20) into a ring
        buffer (`history_s`, default 120 s). If the IMU can't be opened or a read
        fails, it records the error and retries every RETRY_S, so the page shows
        why and wiring it later needs no restart.
      - `RemoteImu`: the hub's stand-in, forwarding `snapshot()` to the Zero's
        `/api/imu` (with passive=1, so it doesn't wake the Zero's camera from idle).

    `snapshot(after, max_n)` (both sampler and proxy) returns the JSON for /api/imu:
    {"available", "error", "model", "rate_hz", "seq" (latest), "columns", "samples":
    rows of [seq, t (epoch s, Zero clock), ax, ay, az (g), gx, gy, gz (°/s), mx, my,
    mz (counts)]}. All in the *board* frame: how the board sits on the tube is not
    calibrated yet.

    [1] https://github.com/pololu/lsm303-arduino (LSM303.cpp, LSM303.h, README.md)
    [2] https://github.com/pololu/l3g-arduino (L3G.cpp, L3G.h, README.md)
    [3] ST, LSM303D datasheet, DocID023312 Rev 2 (Nov 2013): sensitivity table p. 10,
        I2C addresses p. 22, WHO_AM_I p. 28/31. Local copy
        documentation/LSM303D-datasheet.pdf, from https://www.pololu.com/file/0J703/LSM303D.pdf
    [4] ST, L3GD20H datasheet, DocID023469 Rev 2 (Mar 2013): sensitivity p. 10, I2C
        addresses p. 28, WHO_AM_I p. 34/36. Local copy
        documentation/L3GD20H-datasheet.pdf, from https://www.pololu.com/file/0J731/L3GD20H.pdf
"""

import fcntl
import json
import logging
import math
import os
import random
import struct
import threading
import time
import urllib.request
from collections import deque

log = logging.getLogger(__name__)

I2C_SLAVE = 0x0703               # linux/i2c-dev.h
ACCEL_G_PER_COUNT = 1 / 16384    # ±2 g (Pololu README: 16384 ≈ 1 g)
GYRO_DPS_PER_COUNT = 1 / 114     # ±245 °/s (Pololu README: 114 ≈ 1 dps)
RETRY_S = 5.0
COLUMNS = ["seq", "t", "ax", "ay", "az", "gx", "gy", "gz", "mx", "my", "mz"]


class ImuError(RuntimeError):
    """The IMU isn't there, isn't the expected board, or an I2C transfer failed."""


class I2CDevice:
    """One I2C address on /dev/i2c-`bus` (stdlib only)."""

    def __init__(self, bus: int, addr: int):
        self.addr = addr
        self.fd = os.open(f"/dev/i2c-{bus}", os.O_RDWR)
        try:
            fcntl.ioctl(self.fd, I2C_SLAVE, addr)
        except OSError:
            os.close(self.fd)
            raise

    def read(self, reg: int, n: int = 1) -> bytes:
        """Read `n` bytes from register `reg` (bit 7 set by the caller for auto-increment)."""
        os.write(self.fd, bytes([reg]))
        data = os.read(self.fd, n)
        if len(data) != n:
            raise ImuError(f"short read from 0x{self.addr:02x}")
        return data

    def write(self, reg: int, value: int) -> None:
        os.write(self.fd, bytes([reg, value]))

    def close(self) -> None:
        os.close(self.fd)


def _who_am_i(bus: int, addr: int) -> int | None:
    """The WHO_AM_I (0x0F) byte at `addr`, or None if nothing answers there."""
    try:
        d = I2CDevice(bus, addr)
    except OSError:
        return None
    try:
        return d.read(0x0F)[0]
    except OSError:                       # no ACK: no device at this address
        return None
    finally:
        d.close()


class MinImu9V3:
    """Pololu MinIMU-9 v3: LSM303D + L3GD20H on one I2C bus (see module notes).

    Raises:
        ImuError: /dev/i2c-`bus` missing (I2C not enabled), no chips found, or a v2
            board (different registers) found instead.
    """

    model = "Pololu MinIMU-9 v3 (LSM303D + L3GD20H)"

    def __init__(self, bus: int = 1):
        if not os.path.exists(f"/dev/i2c-{bus}"):
            raise ImuError(f"no /dev/i2c-{bus}: I2C is not enabled (dtparam=i2c_arm=on)")
        acc = next((a for a in (0x1D, 0x1E) if _who_am_i(bus, a) == 0x49), None)
        gyr = next((a for a in (0x6B, 0x6A) if _who_am_i(bus, a) == 0xD7), None)
        if acc is None or gyr is None:
            if _who_am_i(bus, 0x6B) == 0xD4 or _who_am_i(bus, 0x6A) == 0xD4:
                raise ImuError("found a MinIMU-9 v2 (L3GD20), not a v3; not supported yet")
            missing = [n for n, a in (("LSM303D", acc), ("L3GD20H", gyr)) if a is None]
            raise ImuError(f"IMU not found on I2C bus {bus}: no {', '.join(missing)} "
                           f"(check wiring and power)")
        self.model = f"{self.model}, LSM303D 0x{acc:02x}, L3GD20H 0x{gyr:02x}"
        self.acc, self.gyr = I2CDevice(bus, acc), I2CDevice(bus, gyr)
        for reg, val in ((0x21, 0x00), (0x20, 0x57), (0x24, 0x64), (0x25, 0x20), (0x26, 0x00)):
            self.acc.write(reg, val)
        for reg, val in ((0x39, 0x00), (0x23, 0x00), (0x20, 0x6F)):
            self.gyr.write(reg, val)

    def read_raw(self) -> tuple:
        """((ax, ay, az), (gx, gy, gz), (mx, my, mz)) in raw counts."""
        a = struct.unpack("<hhh", self.acc.read(0x28 | 0x80, 6))
        m = struct.unpack("<hhh", self.acc.read(0x08 | 0x80, 6))
        g = struct.unpack("<hhh", self.gyr.read(0x28 | 0x80, 6))
        return a, g, m

    def read(self) -> tuple:
        """(accel g ×3, gyro °/s ×3, mag counts ×3) as one flat tuple."""
        a, g, m = self.read_raw()
        return (*(v * ACCEL_G_PER_COUNT for v in a), *(v * GYRO_DPS_PER_COUNT for v in g),
                *(float(v) for v in m))

    def close(self) -> None:
        self.acc.close()
        self.gyr.close()


class SyntheticImu:
    """A fake IMU: the board's +x tilted ~30° up, wobbling slowly, with sensor noise."""

    model = "synthetic IMU"

    def __init__(self, seed: int = 1):
        self.rng = random.Random(seed)
        self.t0 = time.monotonic()

    def read(self) -> tuple:
        t = time.monotonic() - self.t0
        pitch = math.radians(30 + 2 * math.sin(t / 7))
        roll = math.radians(1.5 * math.sin(t / 11))
        n = self.rng.gauss
        # Gravity reaction in the board frame (x up by `pitch`, rolled by `roll`).
        a = (math.sin(pitch), math.cos(pitch) * math.sin(roll), math.cos(pitch) * math.cos(roll))
        dp = 2 / 7 * math.cos(t / 7)                       # pitch rate, °/s
        g = (n(0, 0.05), dp + n(0, 0.05), n(0, 0.05))
        m = (1800 + n(0, 6), -400 + n(0, 6), -2600 + n(0, 6))
        return (*(v + n(0, 0.002) for v in a), *g, *m)

    def close(self) -> None:
        pass


class ImuSampler:
    """Samples an IMU in a thread into a ring buffer; serves /api/imu snapshots.

    Args:
        open_imu: returns a reader with `read()` and `close()` and a `model`
            (MinImu9V3, SyntheticImu); called again after a failure.
        rate_hz: sampling rate.
        history_s: how much the ring buffer keeps.
    """

    def __init__(self, open_imu, rate_hz: float = 20.0, history_s: float = 120.0):
        self._open = open_imu
        self.rate_hz = rate_hz
        self.buf: deque = deque(maxlen=int(rate_hz * history_s))
        self.seq = 0
        self.error = "starting"
        self.model = ""
        self._lock = threading.Lock()
        self.running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="imu")
        self._thread.start()

    def _loop(self) -> None:
        imu, period = None, 1 / self.rate_hz
        t_next = time.monotonic()
        while self.running:
            if imu is None:
                try:
                    imu = self._open()
                    self.model, self.error = imu.model, ""
                    log.info("IMU: %s", imu.model)
                except Exception as e:                 # ImuError, OSError
                    msg = f"{type(e).__name__}: {e}"
                    if msg != self.error:
                        log.warning("IMU: %s", msg)
                    self.error = msg
                    time.sleep(RETRY_S)
                    t_next = time.monotonic()
                    continue
            try:
                row = imu.read()
            except Exception as e:
                self.error = f"read failed: {type(e).__name__}: {e}"
                log.warning("IMU %s; reopening", self.error)
                try:
                    imu.close()
                except Exception:
                    pass
                imu = None
                continue
            with self._lock:
                self.seq += 1
                self.buf.append([self.seq, round(time.time(), 3), *(round(v, 5) for v in row)])
            t_next += period
            delay = t_next - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                t_next = time.monotonic()             # fell behind: don't burst
        if imu is not None:
            imu.close()

    def snapshot(self, after: int | None = None, max_n: int = 2400) -> dict:
        """Samples newer than `after` (default: the last 10 s), newest last; see notes."""
        with self._lock:
            if after is None:
                rows = list(self.buf)[-int(self.rate_hz * 10):]
            else:
                rows = [r for r in self.buf if r[0] > after]
            seq = self.seq
        return {"available": not self.error, "error": self.error, "model": self.model,
                "rate_hz": self.rate_hz, "seq": seq, "columns": COLUMNS,
                "samples": rows[-max_n:]}

    def close(self) -> None:
        self.running = False
        self._thread.join(timeout=2)


class RemoteImu:
    """The hub's IMU: forwards snapshots to the upstream camera server's /api/imu."""

    def __init__(self, base_url: str, timeout_s: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def snapshot(self, after: int | None = None, max_n: int = 2400) -> dict:
        q = f"passive=1&max={max_n}" + ("" if after is None else f"&after={after}")
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/imu?{q}",
                                        timeout=self.timeout_s) as r:
                return json.loads(r.read())
        except Exception as e:                         # Zero down, or an old server
            return {"available": False, "error": f"camera Pi: {type(e).__name__}: {e}",
                    "model": "", "rate_hz": None, "seq": after or 0, "columns": COLUMNS,
                    "samples": []}

    def close(self) -> None:
        pass
