"""Tests for the fast view's lens-shading choice (sources.flatten_lens_shading, PicameraSource).

Details:
    - `flatten_lens_shading` on a small tuning dict shaped like ov5647.json's: colour
      tables become their own mean, the luminance table 1.0, adaptive correction off,
      other algorithms and the input untouched; a tuning without rpi.alsc is refused.
    - with a `shape`: each table becomes its mean times the shape's factors, and the
      AWB ct_curve's r and b are multiplied by the centre boost libcamera's per-channel
      min-normalisation will give (centre / min); a shape whose length doesn't match a
      table is refused; flat leaves the AWB curve alone;
    - the shipped measured tables (lens_shading_ng102.json): 16x12 factors per colour,
      positive, at most ~1 (1 at the frame centre), matching the real ov5647.json table
      size, and correcting the right way (red and blue gains lower at the edges);
    - `PicameraSource` against a fake `picamera2` module (no Pi needed): it opens with
      the stock tuning (to learn the model), reopens with the measured tables for the
      default settings, with the flat tuning and with the stock tuning (tuning=None)
      when `lens_shading` changes, stopping and closing the old camera first; doesn't reopen when it stays
      the same; and never calls Picamera2.global_camera_info() (on the Zero that made
      libcamera load the stock file whatever the tuning; hardware_findings.md). That
      libcamera then really loads the chosen file was checked on the Zero, from its log.
"""

import json
import sys
import types

import pytest

import roboscope.camera.sources as sources_mod
from roboscope.camera.sources import CameraSettings, PicameraSource, flatten_lens_shading

TUNING = {"version": 2.0, "algorithms": [
    {"rpi.black_level": {"black_level": 1024}},
    {"rpi.alsc": {"omega": 1.3, "n_iter": 100, "luminance_strength": 0.5,
                  "calibrations_Cr": [{"ct": 3000, "table": [1.0, 1.2, 1.4, 1.2]}],
                  "calibrations_Cb": [{"ct": 3000, "table": [1.8, 1.7, 1.6, 1.7]},
                                      {"ct": 6000, "table": [1.0, 3.0]}],
                  "luminance_lut": [1.0, 1.5, 2.2, 1.5]}},
]}


def test_flatten_with_shape():
    tuning = {"version": 2.0, "algorithms": [{"rpi.alsc": {
        "n_iter": 100, "calibrations_Cr": [{"ct": 3000, "table": [1.0, 1.2, 1.4, 1.2]}],
        "calibrations_Cb": [{"ct": 3000, "table": [2.0, 2.0, 2.0, 2.0]}],
        "luminance_lut": [1.0, 1.5, 2.2, 1.5]}},
        {"rpi.awb": {"ct_curve": [3000, 0.9, 0.5, 6000, 0.6, 0.9]}}]}
    shape = {"cr": [1.1, 0.9, 0.9, 1.1], "cb": [1.2, 0.8, 1.0, 1.0]}
    out = flatten_lens_shading(tuning, shape)
    alsc = out["algorithms"][0]["rpi.alsc"]
    # Centre boost (small table: centre = mean): cr 1.0 / 0.9, cb 1.0 / 0.8.
    assert out["algorithms"][1]["rpi.awb"]["ct_curve"] == pytest.approx(
        [3000, 0.9 / 0.9, 0.5 / 0.8, 6000, 0.6 / 0.9, 0.9 / 0.8], abs=1e-4)
    assert tuning["algorithms"][1]["rpi.awb"]["ct_curve"][1] == 0.9     # input unchanged
    flat = flatten_lens_shading(tuning)
    assert flat["algorithms"][1]["rpi.awb"]["ct_curve"][1] == 0.9      # flat: AWB as tuned
    assert alsc["calibrations_Cr"][0]["table"] == [1.32, 1.08, 1.08, 1.32]
    assert alsc["calibrations_Cb"][0]["table"] == [2.4, 1.6, 2.0, 2.0]
    assert alsc["luminance_lut"] == [1.0] * 4 and alsc["n_iter"] == 0
    with pytest.raises(ValueError, match="cells"):
        flatten_lens_shading(tuning, {"cr": [1.0] * 3, "cb": [1.0] * 4})


def test_measured_tables_file():
    d = json.loads(sources_mod.MEASURED_SHADING.read_text())
    assert d["grid"] == [16, 12]
    for k in ("cr", "cb"):
        t = d[k]
        assert len(t) == 192 and min(t) > 0.5 and max(t) < 2.0
        assert max(t) < 1.02                    # 1 at the frame centre, lower elsewhere
        centre = (t[5 * 16 + 7] + t[5 * 16 + 8] + t[6 * 16 + 7] + t[6 * 16 + 8]) / 4
        corners = (t[0] + t[15] + t[11 * 16] + t[-1]) / 4
        assert centre > corners                 # the raw data is redder/bluer at the edges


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


UNIFORM = {"version": 2.0, "algorithms": [{"rpi.alsc": {
    "n_iter": 100, "calibrations_Cr": [{"ct": 3000, "table": [1.0, 1.0, 1.0, 1.0]}],
    "calibrations_Cb": [{"ct": 3000, "table": [2.0, 2.0, 2.0, 2.0]}],
    "luminance_lut": [1.0, 1.5, 2.2, 1.5]}}]}


@pytest.fixture
def fake_picamera2(monkeypatch, tmp_path):
    """Install a fake picamera2 package (and 4-cell measured tables); returns the list of
    fake cameras opened."""
    opened = []
    shape = tmp_path / "shape.json"
    shape.write_text(json.dumps({"grid": [2, 2], "cr": [1.5, 0.5, 1.0, 1.0],
                                 "cb": [1.0, 1.0, 1.0, 1.0]}))
    monkeypatch.setattr(sources_mod, "MEASURED_SHADING", shape)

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
            return UNIFORM                    # every table 4 cells, like the shape below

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
    src.configure(CameraSettings())                              # measured (default): reopen
    alsc = opened[1].tuning["algorithms"][0]["rpi.alsc"]
    assert len(opened) == 2 and alsc["n_iter"] == 0
    assert alsc["calibrations_Cr"][0]["table"] == [1.5, 0.5, 1.0, 1.0]
    assert opened[0].calls[-1] == "close" and "start_recording" in opened[1].calls
    src.configure(CameraSettings(exposure_ms=20))                # same shading: no reopen
    assert len(opened) == 2
    src.configure(CameraSettings(lens_shading="flat"))
    alsc = opened[2].tuning["algorithms"][0]["rpi.alsc"]
    assert len(opened) == 3 and alsc["calibrations_Cr"][0]["table"] == [1.0] * 4
    src.configure(CameraSettings(lens_shading="stock"))
    assert len(opened) == 4 and opened[3].tuning is None          # stock tuning file
    assert opened[2].calls[-2:] == ["stop_recording", "close"]
    assert "start_recording" in opened[3].calls                  # back in the fast setup
