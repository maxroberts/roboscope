"""End-to-end tests: camera server + client over HTTP with the synthetic source (no Pi).

Details:
    Starts `CameraServer(SyntheticSource())` on a free loopback port and drives it with
    `CameraClient`, the same way roboscope drives the Pi (minus the SSH tunnel). The
    fixture uses the default view, "fast", so locate and frame downloads also check the
    switch to raw frames and back. It checks:
      - locate accuracy in full-sensor pixels, in both sensor modes;
      - freshness: after the star moves or the exposure changes, the next locate
        reflects it;
      - settings validation and clamping;
      - the browser endpoints (page, the phone page /m, their shared /common.js, snapshot, MJPEG stream, whose parts carry
        X-Seq, X-Wall-Time and the other frame headers), in both views; the octet-
        labelled stream the page reads; browser errors reaching the log (rate-limited)
        and stream open/close logging;
      - the fast view: frames are JPEG-only, the stream passes them through, raw frames
        taken for a locate are skipped by the stream, /api/jpeg, and settings
        validation of view, fast_fps and lens_shading;
      - idle mode switching and waking;
      - `client.connect()` on the host Pi going straight to the local hub;
      - `SshTunnel`'s listen address (loopback by default, `bind` for LAN sharing) and
        `lan_address()`;
      - `preview_size` in `render_preview` (shrinks by max-pool, no double reduction for
        frames that arrive reduced) and in settings validation;
      - settings saved to `settings_file` and loaded after a restart; a corrupt file
        falls back to the defaults.
"""

import time
import urllib.request

import pytest

from roboscope.camera.client import CameraClient, CameraError
from roboscope.camera.server import CameraServer
from roboscope.camera.sources import CameraSettings, SyntheticSource


@pytest.fixture
def cam():
    src = SyntheticSource(star_xy=(1000.0, 700.0))
    srv = CameraServer(src, "127.0.0.1", 0, CameraSettings(exposure_ms=5.0)).start()
    client = CameraClient(f"http://127.0.0.1:{srv.address[1]}", timeout_s=10)
    yield src, srv, client
    srv.stop()


def test_locate_full_sensor_coordinates(cam):
    src, _, client = cam
    x, y = client.locate()
    assert abs(x - 1000) < 0.5 and abs(y - 700) < 0.5
    client.set(mode="full")
    x, y = client.locate()
    assert abs(x - 1000) < 0.3 and abs(y - 700) < 0.3


def test_locate_sees_moves_immediately(cam):
    src, _, client = cam
    client.locate()
    src.star_xy = (400.0, 300.0)                 # "mount moved"
    x, y = client.locate()                       # must not return the stale position
    assert abs(x - 400) < 0.5 and abs(y - 300) < 0.5


def test_exposure_change_is_applied_before_locate(cam):
    _, _, client = cam
    client.set(exposure_ms=1.0)
    r1 = client.find_star()
    client.set(exposure_ms=3.0)                   # peak stays below clipping
    r2 = client.find_star()
    assert r2["frame"]["exposure_us"] == pytest.approx(3000)
    assert not r2["saturated"]
    assert r2["flux"] == pytest.approx(3 * r1["flux"], rel=0.1)


def test_no_star_and_saturation(cam):
    src, _, client = cam
    src.flux_per_ms = 0.0
    assert client.locate() is None
    src.flux_per_ms = 1e6
    assert client.find_star()["saturated"] is True


def test_settings_validation_and_clamp(cam):
    _, _, client = cam
    with pytest.raises(CameraError, match="400"):
        client.set(mode="bogus")
    with pytest.raises(CameraError, match="unknown setting"):
        client.set(shutter=3)
    assert client.set(gain=100)["gain"] == 64.0                 # clamped to range
    assert client.set(crosshair="false")["crosshair"] is False


def test_frame_download(cam):
    _, _, client = cam
    img, meta = client.frame()
    assert img.shape == (486, 648) and meta["scale"] == 4
    assert img.max() > 1000                       # the star is in it


def test_browser_endpoints(cam):
    _, srv, client = cam
    base = client.base_url
    client.locate()
    page = urllib.request.urlopen(base + "/").read()
    assert b"roboscope telescope interface" in page
    phone = urllib.request.urlopen(base + "/m").read()              # the phone page
    assert b"telescope interface for phones" in phone and b'src="/common.js"' in phone
    assert b'src="/common.js"' in page
    with urllib.request.urlopen(base + "/common.js") as r:            # shared by both
        assert r.headers["Content-Type"].startswith("text/javascript")
        assert b"/api/mount/jog" in r.read()
    snap = urllib.request.urlopen(base + "/snapshot.jpg").read()
    assert snap[:2] == b"\xff\xd8"                # JPEG magic
    with urllib.request.urlopen(base + "/stream", timeout=10) as r:
        assert r.headers["Content-Type"].startswith("multipart/x-mixed-replace")
        chunk = r.read(4000)
        assert b"--frame" in chunk and b"\xff\xd8" in chunk
        head = chunk.split(b"\r\n\r\n", 1)[0].decode()      # first part's headers
        assert "X-Seq: " in head
        wall = float(head.split("X-Wall-Time: ")[1].split("\r\n")[0])
        assert abs(time.time() - wall) < 5               # a capture time, not a placeholder
        assert "X-Start-Ns: " in head and "X-Exposure-Us: " in head
    st = client.status()
    assert st["frame"]["kind"] == "jpeg" and st["frame"]["jpeg_bytes"] > 0 and st["fps"] > 0
    client.set(view="raw")
    deadline = time.time() + 5
    while time.time() < deadline and client.status()["frame"]["kind"] != "image":
        time.sleep(0.05)
    assert client.status()["frame"]["shape"] == [486, 648]
    with urllib.request.urlopen(base + "/stream", timeout=10) as r:
        assert b"\xff\xd8" in r.read(4000)                     # rendered preview JPEG


def test_fast_view_passes_jpegs_and_skips_raw_frames(cam, monkeypatch):
    import roboscope.camera.server as server_mod

    _, srv, client = cam
    base = client.base_url
    f = srv.wait_next(-1, 10, kind="jpeg")
    assert f.jpeg[:2] == b"\xff\xd8" and not f.has_image
    assert srv.preview_jpeg(f) is f.jpeg                        # passed through, not re-encoded
    with urllib.request.urlopen(base + f"/api/jpeg?after={f.seq}", timeout=10) as r:
        assert r.read()[:2] == b"\xff\xd8" and int(r.headers["X-Seq"]) > f.seq
    # A locate takes raw frames; in the fast view the stream must skip them, never
    # render one.
    rendered = []
    monkeypatch.setattr(server_mod, "render_preview", lambda *a: rendered.append(a) or None)
    with urllib.request.urlopen(base + "/stream", timeout=10) as r:
        assert client.locate() is not None
        data = r.read(30000)
    assert data.count(b"--frame") >= 2 and not rendered
    with pytest.raises(CameraError, match="400"):
        client.set(view="bogus")
    with pytest.raises(CameraError, match="400"):
        client.set(fast_fps=60)
    with pytest.raises(CameraError, match="400"):
        client.set(lens_shading="bogus")
    assert client.set(lens_shading="stock")["lens_shading"] == "stock"


def test_idle_mode_switches_and_wakes(cam, monkeypatch):
    import roboscope.camera.server as server_mod

    src, srv, client = cam
    monkeypatch.setattr(server_mod, "IDLE_AFTER_S", 0.3)
    srv.last_activity -= 1.0                          # pretend nobody asked for a while
    for _ in range(50):
        if srv.idle:
            break
        __import__("time").sleep(0.05)
    assert srv.idle and src.idle
    # Long timeout again before waking it: with 0.3 s, a slow machine (the 3B+) can
    # legitimately go idle again between locate() and status().
    monkeypatch.setattr(server_mod, "IDLE_AFTER_S", 60.0)
    assert client.locate() is not None                # a request wakes it ...
    assert client.status()["idle"] is False and src.idle is False   # ... at once


def test_connect_on_host_pi_goes_direct(monkeypatch):
    """connect() on the host Pi uses the local hub directly, without an SSH tunnel."""
    import socket

    import roboscope.camera.client as client_mod

    monkeypatch.setattr(socket, "gethostname", lambda: client_mod.HOST_PI)
    c = client_mod.connect()
    assert c.base_url == f"http://127.0.0.1:{client_mod.PORT}" and c.tunnel is None


def test_preview_size_in_render_and_settings():
    """render_preview shrinks by preview_size (max-pool); invalid sizes are rejected."""
    import numpy as np

    from roboscope.camera.server import max_pool, render_preview
    from roboscope.camera.sources import CameraSettings, Frame

    img = np.zeros((486, 648), dtype=np.uint16)
    img[100, 200] = 4000                                      # one bright pixel ("star")
    f = Frame(img, scale=4, seq=1, start_ns=0, exposure_us=1e4, gain=1.0, saturation=4092)
    s = CameraSettings(crosshair=False, stretch="manual", black=0, white=4000)
    assert render_preview(f, s).shape == (486, 648)
    half = render_preview(f, s.updated({"preview_size": "half"}))
    assert half.shape == (243, 324) and half[50, 100] == 255   # the star survives pooling
    assert render_preview(f, s.updated({"preview_size": "quarter"})).shape == (121, 162)
    # Already-reduced frames (from the hub's source) aren't reduced twice.
    fq = Frame(max_pool(img, 4), scale=16, seq=1, start_ns=0, exposure_us=1e4, gain=1.0,
               saturation=4092, reduce=4)
    assert render_preview(fq, s.updated({"preview_size": "quarter"})).shape == (121, 162)
    with pytest.raises(ValueError):
        s.updated({"preview_size": "tiny"})


def test_octet_stream_and_client_log(cam, caplog):
    import logging

    _, srv, client = cam
    base = client.base_url
    with urllib.request.urlopen(base + "/stream?type=octet", timeout=10) as r:
        assert r.headers["Content-Type"] == "application/octet-stream"
        chunk = r.read(4000)
        assert b"--frame" in chunk and b"X-Seq: " in chunk       # same multipart bytes
    body = b'{"message": "stream: TypeError: Load failed", "agent": "Safari"}'
    caplog.set_level(logging.INFO, logger="roboscope.camera.server")
    for _ in range(3):                                          # repeats are rate-limited
        req = urllib.request.Request(base + "/api/client_log", body,
                                     {"Content-Type": "application/json"})
        assert urllib.request.urlopen(req, timeout=5).status == 200
    logged = [r.getMessage() for r in caplog.records if "Load failed" in r.getMessage()]
    assert len(logged) == 1 and "Safari" in logged[0]
    deadline = time.time() + 5                                  # the stream's close is logged
    while time.time() < deadline and not any("stream closed" in r.getMessage()
                                              for r in caplog.records):
        time.sleep(0.05)
    assert any("stream closed" in r.getMessage() for r in caplog.records)


def test_ssh_tunnel_listen_address(monkeypatch):
    """SshTunnel listens on loopback by default and on the given `bind` (LAN sharing).

    Popen is faked (no ssh is run); a local listener stands in for the forward so the
    tunnel's readiness check passes. Also checks lan_address() returns an IPv4 or None.
    """
    import ipaddress
    import socket

    from roboscope.camera import client

    calls = []

    class FakeProc:
        def __init__(self, args, **kw):
            calls.append(args)
        def poll(self):
            return None
        def terminate(self):
            pass
        def wait(self, t=None):
            return 0

    monkeypatch.setattr(client.subprocess, "Popen", FakeProc)
    with socket.socket() as ls:
        ls.bind(("127.0.0.1", 0)); ls.listen()
        port = ls.getsockname()[1]
        client.SshTunnel("h", "u", local_port=port).close()
        client.SshTunnel("h", "u", local_port=port, bind="0.0.0.0").close()
    forwards = [a[a.index("-L") + 1] for a in calls]
    assert forwards == [f"127.0.0.1:{port}:127.0.0.1:47623", f"0.0.0.0:{port}:127.0.0.1:47623"]
    ip = client.lan_address()
    assert ip is None or ipaddress.IPv4Address(ip)


def test_settings_survive_restart(tmp_path):
    # A hub restart used to reset exposure and gain to the defaults (2026-12-04).
    f = tmp_path / "camera_settings.json"
    srv = CameraServer(SyntheticSource(), "127.0.0.1", 0, settings_file=f).start()
    try:
        srv.update_settings({"exposure_ms": 50.0, "gain": 5.0, "view": "raw"})
    finally:
        srv.stop()
    srv2 = CameraServer(SyntheticSource(), "127.0.0.1", 0, settings_file=f)
    assert (srv2.settings.exposure_ms, srv2.settings.gain, srv2.settings.view) == (50.0, 5.0, "raw")
    f.write_text("not json")                         # a corrupt file: defaults, no crash
    assert CameraServer(SyntheticSource(), "127.0.0.1", 0, settings_file=f).settings == CameraSettings()
