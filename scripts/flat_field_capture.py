"""Flat-field calibration, capture side: one raw capture at the current mount position.

Summary:
    Runs ON THE CAMERA ZERO with the camera server stopped; called once per mount
    position by scripts/flat_field_run.sh. Writes /tmp/ff_<LABEL>.npz for
    scripts/flat_field_fit.py. Moves nothing.

Details:
    Raw SGBRG10 1296x972 (the binned sensor mode, the fast view's field), gain 1
    (analogue), AE and AWB off. Picks an exposure so the 99.9th percentile is 500-900
    ADU (10-bit, clip 1023): starts at 20 ms, halves or scales up, up to 8 tries,
    within 0.2 ms-1 s. Then averages 4 frames taken at that exposure (frames are kept
    only once the metadata shows it). Saves per Bayer channel (R, G1, G2, B; black level
    16 subtracted, measured 2026-11-29) the mean of each 8x8 block of that channel (60 x
    81 blocks: the top 960 of the 972 rows, full width), each block's maximum raw value
    (so the fit can drop clipped blocks), and the exposure.

Usage (on the Zero): python3 flat_field_capture.py LABEL
"""
import sys

import numpy as np
from picamera2 import Picamera2

BLACK, BS = 16.0, 8
cam = Picamera2()
cam.configure(cam.create_still_configuration(
    main={"size": (320, 240), "format": "YUV420"},
    raw={"size": (1296, 972), "format": "SGBRG10"}, buffer_count=2))
cam.start()


def grab(exp_us, n):
    """Mean of `n` raw frames (float32) at `exp_us`, and the exposure they report."""
    cam.set_controls({"AeEnable": False, "AwbEnable": False, "ExposureTime": exp_us,
                      "AnalogueGain": 1.0, "FrameDurationLimits": (exp_us, exp_us + 20000)})
    frames, got = [], 0
    for _ in range(40):
        req = cam.capture_request()
        try:
            md = req.get_metadata()
            raw = req.make_array("raw").view(np.uint16)[:, :1296].astype(np.float32)
        finally:
            req.release()
        if abs(md["ExposureTime"] - exp_us) / exp_us < 0.05:
            frames.append(raw)
            got += 1
            if got == n:
                return np.mean(frames, axis=0), md["ExposureTime"]
    raise RuntimeError("exposure never arrived")


exp = 20000
for _ in range(8):
    raw, got_exp = grab(exp, 1)
    p = np.percentile(raw, 99.9)
    if p > 900 and exp > 200:
        exp = int(exp / 2)
    elif p < 500 and exp < 1_000_000:
        exp = int(exp * min(4.0, 700 / max(p - BLACK, 1)))
    else:
        break
raw, got_exp = grab(exp, 4)
cam.stop()
cam.close()

out = {"exposure_us": got_exp}
for name, (r0, c0) in {"G1": (0, 0), "B": (0, 1), "R": (1, 0), "G2": (1, 1)}.items():
    ch = raw[r0::2, c0::2][:480, :648]              # 486x648 -> whole 8x8 blocks
    blocks = ch.reshape(60, BS, 81, BS)
    out[name] = blocks.mean(axis=(1, 3)) - BLACK
    out[name + "_max"] = blocks.max(axis=(1, 3))
np.savez_compressed(f"/tmp/ff_{sys.argv[1]}.npz", **out)
print(f"{sys.argv[1]}: exposure {got_exp} us, p99.9 {np.percentile(raw, 99.9):.0f}, "
      f"G median {np.median(out['G1']):.0f}")
