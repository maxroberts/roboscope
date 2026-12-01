"""Tests of the tube IMU code (roboscope.camera.imu) and its /api/imu and /imu endpoints.

Details:
    No hardware: `MinImu9V3` runs against a fake I2C bus (FakeBus) that answers the two
    chips' WHO_AM_I and output registers, so the tests check:
      - the configuration writes match Pololu's enableDefault() values (module notes);
      - decoding: little-endian int16 per axis, 16384 counts = 1 g, 114 counts = 1 °/s,
        magnetometer in counts, auto-increment bit set on the reads;
      - clear errors for I2C off, nothing wired, and a v2 board;
    and with `SyntheticImu`:
      - the sampler's snapshot (columns, `after` filtering, error reporting and retry);
      - the camera server's /api/imu, /imu page and status flag, and 404 without an IMU;
      - the hub's RemoteImu forwarding (Zero → hub in one process), and its error when
        the upstream is down;
      - a server with no camera (NoCameraSource) still serving the IMU, with "no
        camera: ..." as its last_error, and ending a /stream when its client leaves
        even though no frame is ever written.
"""

import json
import struct
import time
import urllib.error
import urllib.request

import pytest

from roboscope.camera import imu
from roboscope.camera.client import CameraClient
from roboscope.camera.server import CameraServer
from roboscope.camera.sources import SyntheticSource


class FakeBus:
    """Answers WHO_AM_I and output registers per address; records writes."""

    def __init__(self, who: dict, outputs: dict):
        self.who, self.outputs, self.writes, self.reads = who, outputs, [], []

    def device(self, bus, addr):
        fake = self

        class Dev:
            def __init__(self):
                if addr not in fake.who:
                    raise OSError("no ACK")
                self.addr = addr

            def read(self, reg, n=1):
                fake.reads.append((addr, reg, n))
                if reg == 0x0F:
                    return bytes([fake.who[addr]])
                return fake.outputs[(addr, reg)]

            def write(self, reg, value):
                fake.writes.append((addr, reg, value))

            def close(self):
                pass
        return Dev()


def install(monkeypatch, bus: FakeBus):
    monkeypatch.setattr(imu.os.path, "exists", lambda p: True)
    monkeypatch.setattr(imu, "I2CDevice", bus.device)

    def who(b, addr):
        try:
            return bus.device(b, addr).read(0x0F)[0]
        except OSError:
            return None
    monkeypatch.setattr(imu, "_who_am_i", who)


V3_OUT = {(0x1D, 0xA8): struct.pack("<hhh", 16384, -8192, 0),        # accel 1, -0.5, 0 g
          (0x1D, 0x88): struct.pack("<hhh", 1000, -2000, 300),        # mag counts
          (0x6B, 0xA8): struct.pack("<hhh", 114, -228, 0)}            # gyro 1, -2, 0 °/s


def test_minimu_v3_configures_and_decodes(monkeypatch):
    bus = FakeBus({0x1D: 0x49, 0x6B: 0xD7}, V3_OUT)
    install(monkeypatch, bus)
    m = imu.MinImu9V3()
    assert "0x1d" in m.model and "0x6b" in m.model
    # Pololu enableDefault() values, in order (LSM303D, then L3GD20H).
    assert bus.writes == [(0x1D, 0x21, 0x00), (0x1D, 0x20, 0x57), (0x1D, 0x24, 0x64),
                          (0x1D, 0x25, 0x20), (0x1D, 0x26, 0x00),
                          (0x6B, 0x39, 0x00), (0x6B, 0x23, 0x00), (0x6B, 0x20, 0x6F)]
    assert m.read() == pytest.approx((1.0, -0.5, 0.0, 1.0, -2.0, 0.0, 1000.0, -2000.0, 300.0))
    assert {(a, r) for a, r, _ in bus.reads if r != 0x0F} == {(0x1D, 0xA8), (0x1D, 0x88), (0x6B, 0xA8)}


def test_minimu_errors(monkeypatch):
    install(monkeypatch, FakeBus({0x1D: 0x49}, {}))                   # gyro missing
    with pytest.raises(imu.ImuError, match="no L3GD20H"):
        imu.MinImu9V3()
    install(monkeypatch, FakeBus({0x19: 0x33, 0x1E: 0x3C, 0x6B: 0xD4}, {}))   # a v2
    with pytest.raises(imu.ImuError, match="v2"):
        imu.MinImu9V3()
    monkeypatch.setattr(imu.os.path, "exists", lambda p: False)
    with pytest.raises(imu.ImuError, match="I2C is not enabled"):
        imu.MinImu9V3()


def wait_samples(sampler, n=5, timeout_s=5):
    deadline = time.monotonic() + timeout_s
    while sampler.seq < n:
        assert time.monotonic() < deadline, sampler.error
        time.sleep(0.02)


def test_sampler_snapshot_and_errors(monkeypatch):
    s = imu.ImuSampler(imu.SyntheticImu, rate_hz=50)
    try:
        wait_samples(s, 10)
        snap = s.snapshot()
        assert snap["available"] and snap["columns"] == imu.COLUMNS
        assert all(len(r) == len(imu.COLUMNS) for r in snap["samples"])
        ax, ay, az = snap["samples"][-1][2:5]
        assert (ax * ax + ay * ay + az * az) ** 0.5 == pytest.approx(1.0, abs=0.02)
        newer = s.snapshot(after=snap["seq"] - 3)["samples"]
        assert [r[0] for r in newer][:3] == [snap["seq"] - 2, snap["seq"] - 1, snap["seq"]]
    finally:
        s.close()

    def missing():
        raise imu.ImuError("IMU not found on I2C bus 1: no LSM303D, L3GD20H")
    monkeypatch.setattr(imu, "RETRY_S", 0.05)
    s = imu.ImuSampler(missing, rate_hz=50)
    try:
        time.sleep(0.1)
        snap = s.snapshot()
        assert not snap["available"] and "not found" in snap["error"] and snap["samples"] == []
    finally:
        s.close()


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read()


def test_server_imu_endpoints_and_hub_forwarding():
    sampler = imu.ImuSampler(imu.SyntheticImu, rate_hz=50)
    zero = CameraServer(SyntheticSource(), "127.0.0.1", 0, imu=sampler).start()
    zurl = f"http://127.0.0.1:{zero.address[1]}"
    hub = CameraServer(SyntheticSource(), "127.0.0.1", 0, imu=imu.RemoteImu(zurl)).start()
    hurl = f"http://127.0.0.1:{hub.address[1]}"
    try:
        wait_samples(sampler, 10)
        assert json.loads(get(zurl + "/api/status")[1])["imu"] is True
        code, page = get(hurl + "/imu")
        assert code == 200 and b"Tube IMU" in page
        j = json.loads(get(hurl + "/api/imu?after=0&passive=1")[1])
        assert j["available"] and len(j["samples"]) >= 10 and j["model"] == "synthetic IMU"
        later = json.loads(get(hurl + f"/api/imu?after={j['seq']}")[1])
        assert all(r[0] > j["seq"] for r in later["samples"])
        assert CameraClient(hurl).imu()["model"] == "synthetic IMU"
    finally:
        hub.stop()
        zero.stop()
    # Upstream gone: the hub reports it rather than failing.
    down = imu.RemoteImu(zurl, timeout_s=1).snapshot()
    assert not down["available"] and "camera Pi" in down["error"]


def test_server_without_imu_has_no_imu_api():
    srv = CameraServer(SyntheticSource(), "127.0.0.1", 0).start()
    base = f"http://127.0.0.1:{srv.address[1]}"
    try:
        assert json.loads(get(base + "/api/status")[1])["imu"] is False
        with pytest.raises(urllib.error.HTTPError) as e:
            get(base + "/api/imu")
        assert e.value.code == 404
    finally:
        srv.stop()


def test_server_without_camera_still_serves_imu(monkeypatch):
    """A Zero with no camera (NoCameraSource) keeps serving the IMU and reports why."""
    from roboscope.camera import sources
    monkeypatch.setattr(sources, "CAMERA_RETRY_S", 0.05)
    sampler = imu.ImuSampler(imu.SyntheticImu, rate_hz=50)
    srv = CameraServer(sources.NoCameraSource("RuntimeError: No camera number 0 found"),
                       "127.0.0.1", 0, imu=sampler).start()
    base = f"http://127.0.0.1:{srv.address[1]}"
    try:
        wait_samples(sampler, 5)
        time.sleep(0.2)                                  # a few failed captures
        st = json.loads(get(base + "/api/status")[1])
        assert st["imu"] and st["info"]["model"] == "none"
        assert st["last_error"].startswith("no camera: RuntimeError")
        assert json.loads(get(base + "/api/imu?passive=1")[1])["available"]
    finally:
        srv.stop()


def test_stream_without_camera_ends_when_client_leaves(monkeypatch):
    """With no camera, /stream never writes; it must still notice a departed client.

    Regression (2026-12-01): each hub reconnect left a /stream thread waiting forever,
    and the Zero ran out of threads after ~6 h. Counts the server's live threads before
    and after several clients open a stream and disconnect.
    """
    import socket
    import threading

    from roboscope.camera import server, sources
    monkeypatch.setattr(sources, "CAMERA_RETRY_S", 0.05)
    monkeypatch.setattr(server, "STREAM_POLL_S", 0.1)
    srv = CameraServer(sources.NoCameraSource("no camera here"), "127.0.0.1", 0).start()
    try:
        time.sleep(0.2)
        before = threading.active_count()
        for _ in range(5):
            s = socket.create_connection(("127.0.0.1", srv.address[1]))
            s.sendall(b"GET /stream HTTP/1.1\r\nHost: x\r\n\r\n")
            assert s.recv(15).startswith(b"HTTP/1.")      # headers sent, no frames follow
            s.close()
        deadline = time.monotonic() + 3
        while threading.active_count() > before and time.monotonic() < deadline:
            time.sleep(0.05)
        assert threading.active_count() <= before
        assert srv.streams == 0
    finally:
        srv.stop()
