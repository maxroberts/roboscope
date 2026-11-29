"""Tests for the fast view's lens-shading choice (sources.flatten_lens_shading, PicameraSource).

Details:
    - `flatten_lens_shading` on a small tuning dict shaped like ov5647.json's: colour
      tables become their own mean, the luminance table 1.0, adaptive correction off,
      other algorithms and the input untouched; a tuning without rpi.alsc is refused.
    - `PicameraSource` against a fake `picamera2` module (no Pi needed): it opens with
      the stock tuning (to learn the model), reopens with the flat tuning for the
      default settings and with the stock tuning (tuning=None) when `lens_shading`
      changes, stopping and closing the old camera first; doesn't reopen when it stays
      the same; and never calls Picamera2.global_camera_info() (on the Zero that made
      libcamera load the stock file whatever the tuning; hardware_findings.md). That
      libcamera then really loads the chosen file was checked on the Zero, from its log.
"""

import sys
import types

import pytest

from roboscope.camera.sources import CameraSettings, PicameraSource, flatten_lens_shading

TUNING = {"version": 2.0, "algorithms": [
    {"rpi.black_level": {"black_level": 1024}},
    {"rpi.alsc": {"omega": 1.3, "n_iter": 100, "luminance_strength": 0.5,
                  "calibrations_Cr": [{"ct": 3000, "table": [1.0, 1.2, 1.4, 1.2]}],
                  "calibrations_Cb": [{"ct": 3000, "table": [1.8, 1.7, 1.6, 1.7]},
                                      {"ct": 6000, "table": [1.0, 3.0]}],
                  "luminance_lut": [1.0, 1.5, 2.2, 1.5]}},
]}


def test_flatten_lens_shading():
    out = flatten_lens_shading(TUNING)
    alsc = out["algorithms"][1]["rpi.alsc"]
    assert alsc["calibrations_Cr"][0]["table"] == [1.2] * 4
    assert alsc["calibrations_Cb"][0]["table"] == [1.7] * 4
    assert alsc["calibrations_Cb"][1] == {"ct": 6000, "table": [2.0, 2.0]}
    assert alsc["luminance_lut"] == [1.0] * 4 and alsc["n_iter"] == 0
    assert alsc["omega"] == 1.3 and out["algorithms"][0] == TUNING["algorithms"][0]
    assert TUNING["algorithms"][1]["rpi.alsc"]["n_iter"] == 100     # input unchanged
    with pytest.raises(ValueError):
        flatten_lens_shading({"version": 2.0, "algorithms": [{"rpi.awb": {}}]})


@pytest.fixture
def fake_picamera2(monkeypatch):
    """Install a fake picamera2 package; returns the list of fake cameras opened."""
    opened = []

    class FakeCam:
        camera_properties = {"Model": "ov5647"}
        sensor_modes = [{"size": (2592, 1944)}]

        def __init__(self, tuning=None):
            self.tuning, self.calls = tuning, []
            opened.append(self)

        @staticmethod
        def global_camera_info():             # must not be used: see PicameraSource._open
            raise AssertionError("global_camera_info() starts the manager too early")

        @staticmethod
        def load_tuning_file(name):
            assert name == "ov5647.json"
            return TUNING

        def __getattr__(self, name):          # configure, start, stop, set_controls, ...
            return lambda *a, **k: self.calls.append(name) or {}

    pkg = types.ModuleType("picamera2")
    pkg.Picamera2 = FakeCam
    enc = types.ModuleType("picamera2.encoders")
    enc.MJPEGEncoder, enc.Quality = object, types.SimpleNamespace(MEDIUM=1)
    out = types.ModuleType("picamera2.outputs")
    out.FileOutput = lambda sink: sink
    monkeypatch.setitem(sys.modules, "picamera2", pkg)
    monkeypatch.setitem(sys.modules, "picamera2.encoders", enc)
    monkeypatch.setitem(sys.modules, "picamera2.outputs", out)
    return opened


def test_picamera_source_reopens_on_lens_shading_change(fake_picamera2):
    opened = fake_picamera2
    src = PicameraSource()
    assert len(opened) == 1 and opened[0].tuning is None         # stock first, for the model
    src.configure(CameraSettings())                              # flat (default): reopen
    assert len(opened) == 2 and opened[1].tuning["algorithms"][1]["rpi.alsc"]["n_iter"] == 0
    assert opened[0].calls[-1] == "close" and "start_recording" in opened[1].calls
    src.configure(CameraSettings(exposure_ms=20))                # same shading: no reopen
    assert len(opened) == 2
    src.configure(CameraSettings(lens_shading="stock"))
    assert len(opened) == 3 and opened[2].tuning is None          # stock tuning file
    assert opened[1].calls[-2:] == ["stop_recording", "close"]
    assert "start_recording" in opened[2].calls                  # back in the fast setup
