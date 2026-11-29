"""Camera gain probe: is each gain analogue (in the sensor) or digital (a multiplier)?

Summary:
    Runs ON THE CAMERA ZERO with the camera server stopped (it needs the camera to
    itself). Takes dark frames at a very short exposure for gains 1-63.9 and reports,
    per pixel of one Bayer colour, the noise, the noise divided by the gain, and the
    step between the values that occur. Moves nothing. Used 2026-11-29 to find that
    analogue gain ends between 12 and 16 (config/hardware_calibration.json,
    cameras.narrow.max_analogue_gain; hardware_findings.md).

Details:
    Why per pixel: the hub's frames are 2x2 sums, which can hide a per-pixel step.
    Camera: raw SGBRG10 at 1296x972 (the binned sensor mode), 0.2 ms, AE and AWB off.
    For each gain it waits until the frame metadata shows that gain, keeps two frames
    and uses the G1 pixels (row 0, column 0 of each 2x2 cell) in the central half:
      - md AG / DG: libcamera's reported AnalogueGain and ISP DigitalGain (the ISP's
        gain doesn't touch raw frames);
      - mean, min: the dark level (16 ADU at gain 1; falls and clips at 0 at high
        gain);
      - sigma: temporal noise, std of the two-frame difference / sqrt 2 after 5-sigma
        clipping, in 10-bit ADU; sigma/g: the same referred to gain 1. Real analogue
        gain makes it fall as g rises; it levels off where gain stops helping;
      - step / codes: the values with >= 20 pixels within 10 of the most common value,
        and the gcd of their spacing. Step 1 = every code used (analogue); step N =
        only every Nth value occurs (digital gain by N). This is the decisive test.
        Unreliable where the dark level is clipped at 0 (48 and above here).
    Exposure 0.2 ms is ~1000x darker than a 200 ms preview, so dim ambient light
    doesn't matter; put the cover on for daytime use.

Usage (from the Mac):
    scp scripts/camera_gain_probe.py max@<Zero>:/tmp/
    ssh max@<Zero> 'sudo systemctl stop roboscope-camera; python3 /tmp/camera_gain_probe.py;
                    sudo systemctl start roboscope-camera'
"""
import math
import numpy as np
from picamera2 import Picamera2

GAINS = (1, 2, 4, 8, 12, 16, 24, 32, 48, 63.9)
cam = Picamera2()
cam.configure(cam.create_still_configuration(
    main={"size": (320, 240), "format": "YUV420"},
    raw={"size": (1296, 972), "format": "SGBRG10"}, buffer_count=2))
cam.start()


def grab(g):
    """(raw uint16 array, metadata) of the first frame whose metadata shows gain `g`.

    Controls apply a few frames after set_controls, so earlier frames are discarded.
    Raises RuntimeError if gain `g` hasn't arrived within 30 frames.
    """
    for _ in range(30):                     # wait for the controls to arrive
        req = cam.capture_request()
        try:
            md = req.get_metadata()
            raw = req.make_array("raw").view(np.uint16)[:, :1296].copy()
        finally:
            req.release()
        if abs(md["AnalogueGain"] - g) / g < 0.02 and md["ExposureTime"] < 400:
            return raw, md
    raise RuntimeError(f"gain {g} never arrived: {md}")


for g in GAINS:
    cam.set_controls({"AeEnable": False, "AwbEnable": False, "ExposureTime": 200,
                      "AnalogueGain": float(g)})
    a, md = grab(g)
    b, _ = grab(g)
    # SGBRG: row 0 = G B G B ..., so G1 = [0::2, 0::2]. Central half.
    a1 = a[0::2, 0::2][121:364, 162:486].astype(np.int64)
    b1 = b[0::2, 0::2][121:364, 162:486].astype(np.int64)
    d = (a1 - b1).astype(float)
    s = d.std()
    for _ in range(3):
        s = d[np.abs(d - d.mean()) < 5 * s].std()
    vals, counts = np.unique(a1, return_counts=True)
    mode = int(vals[counts.argmax()])
    near = [int(v) for v, c in zip(vals, counts) if abs(v - mode) <= 10 and c >= 20]
    step = 0
    for x, y in zip(near, near[1:]):
        step = math.gcd(step, y - x)
    print(f"g={g:5} md AG {md['AnalogueGain']:6.2f} DG {md.get('DigitalGain', float('nan')):5.2f} "
          f"mean {a1.mean():6.2f} min {a1.min():3d} sigma {s / math.sqrt(2):6.3f} "
          f"/g {s / math.sqrt(2) / g:6.3f} step {step} codes {near}", flush=True)
cam.stop()
cam.close()
