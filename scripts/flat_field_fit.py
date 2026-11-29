"""Fit the camera's fixed colour shading from flat-field captures and write the ISP tables.

Summary:
    Second half of the flat-field calibration (the first is scripts/flat_field_run.sh,
    which captures raw frames at a grid of mount offsets). Reads those captures, finds
    the colour pattern that stays fixed in the frame while the scene moves, fits a
    smooth surface to it and writes src/roboscope/camera/lens_shading_ng102.json: the
    16x12 red and blue correction shapes the camera server loads for
    `lens_shading="measured"` (sources.flatten_lens_shading). Runs on the Mac.

Details:
    Input: a directory of flat_field_capture.py outputs (ff_*.npz): per Bayer channel
    (R, G1, G2, B), black-subtracted means of 8x8 blocks of that channel (60 x 81
    blocks = the top 960 of the 972 raw rows, full width), and each block's max raw
    value.
    Method (`pattern`, `fit_surface`, `cell_shapes`):
      1. Per capture, per block: R/G and B/G (G = mean of the two greens), dropping
         blocks with a clipped pixel (raw >= 1000) or too little signal; each map is
         divided by its own median, so the scene's overall colour cancels.
      2. Median across captures per block: the scene moved between captures (the
         mount offsets are up to about a frame), so its texture averages out while a
         pattern fixed to the frame stays.
      3. Fit log(ratio) with a 2-D polynomial of degree 4 in x, y (raw pixels from the
         sensor centre, divided by half the width, so both axes share a scale).
      4. Evaluate at the centres of libcamera's 16x12 ALSC cells (over the full 1296x972
         frame, i.e. the whole sensor) and invert: correction = 1 / fitted ratio,
         scaled to 1 at the frame centre. The camera server multiplies each colour
         temperature's mean stock gain by this shape, so the centre keeps the colour
         rendering the camera was tuned with and the rest of the frame is brought to
         match it. Why the centre: there light reaches the pixels nearly straight on,
         as with the module's own lens; and AWB can't fix a green/magenta error (it
         only moves along the warm/cool axis), so the tables' level sets that balance.
         Scaling to the frame mean instead (the first version, 2026-11-29) gave the
         whole frame the average of green centre and magenta edges: purplish.
    Brightness (vignetting) is NOT fitted: on a non-uniform scene it follows the
    lighting (2026-11-29: left half said corners -22%, right half +10%). Measure it on
    an evenly lit target before adding a luminance table.
    Output JSON: {"grid": [16, 12], "cr": [...192], "cb": [...192] (row-major, top row
    first, raw sensor orientation), "fit_rms": {...}, "edge_over_centre": {...},
    "date", "method", "source"}. Prints the fit quality.

Usage:
    uv run python scripts/flat_field_fit.py data/flat_field_20261129 [--date 2026-11-29]
"""

import argparse
import datetime
import glob
import json
import warnings
from pathlib import Path

import numpy as np

OUT = Path(__file__).parents[1] / "src/roboscope/camera/lens_shading_ng102.json"
RAW_W, RAW_H = 1296, 972             # binned sensor mode = whole sensor field
BLOCK_PX = 16                         # one 8x8 block of one Bayer channel = 16 raw px
GRID = (16, 12)                       # libcamera's ALSC cells (columns, rows)
DEG = 4


def pattern(files: list[str]) -> dict:
    """Median-combined R/G and B/G maps (blocks; NaN where unusable) over the captures."""
    rs, bs = [], []
    for f in files:
        d = np.load(f)
        g = (d["G1"] + d["G2"]) / 2
        peak = np.maximum.reduce([d["R_max"], d["B_max"], d["G1_max"], d["G2_max"]])
        ok = (peak < 1000) & (g > 20) & (d["R"] > 5) & (d["B"] > 5)
        r = np.where(ok, d["R"] / g, np.nan)
        b = np.where(ok, d["B"] / g, np.nan)
        rs.append(r / np.nanmedian(r))
        bs.append(b / np.nanmedian(b))
    with warnings.catch_warnings():           # blocks unusable in every capture -> NaN
        warnings.simplefilter("ignore", RuntimeWarning)
        r, b = np.nanmedian(np.array(rs), axis=0), np.nanmedian(np.array(bs), axis=0)
    return {"r": r, "b": b, "r_each": rs, "b_each": bs}


def block_xy(shape: tuple) -> tuple:
    """Normalized coordinates of block centres (raw px from the centre / half-width)."""
    h, w = shape
    yy, xx = np.mgrid[:h, :w]
    return ((xx + 0.5) * BLOCK_PX - RAW_W / 2) / (RAW_W / 2), \
           ((yy + 0.5) * BLOCK_PX - RAW_H / 2) / (RAW_W / 2)


def fit_surface(z: np.ndarray, x: np.ndarray, y: np.ndarray, deg: int = DEG):
    """Fit log(z) with a degree-`deg` polynomial in x, y over the finite entries.

    Returns (evaluate(x, y) -> fitted z, rms of the log residual).
    """
    m = np.isfinite(z)
    terms = [(i, j) for i in range(deg + 1) for j in range(deg + 1 - i)]
    a = np.stack([x[m] ** i * y[m] ** j for i, j in terms], 1)
    c, *_ = np.linalg.lstsq(a, np.log(z[m]), rcond=None)

    def evaluate(xe, ye):
        return np.exp(sum(ci * xe ** i * ye ** j for ci, (i, j) in zip(c, terms)))
    return evaluate, float((np.log(z[m]) - np.log(evaluate(x[m], y[m]))).std())


def cell_shapes(evaluate) -> np.ndarray:
    """Correction shape (1 / fitted ratio, 1 at the frame centre) at the 16x12 ALSC cells."""
    cols, rows = GRID
    yy, xx = np.mgrid[:rows, :cols]
    x = ((xx + 0.5) * RAW_W / cols - RAW_W / 2) / (RAW_W / 2)
    y = ((yy + 0.5) * RAW_H / rows - RAW_H / 2) / (RAW_W / 2)
    corr = 1.0 / evaluate(x, y)
    return corr * evaluate(np.array(0.0), np.array(0.0))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("captures", help="directory of ff_*.npz from flat_field_capture.py")
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    files = sorted(glob.glob(str(Path(a.captures) / "ff_*.npz")))
    if len(files) < 4:
        ap.error(f"need at least 4 captures, found {len(files)}")
    p = pattern(files)
    x, y = block_xy(p["r"].shape)
    out = {"grid": list(GRID), "date": a.date, "source": str(a.captures),
           "method": f"{len(files)} raw captures at mount offsets (flat_field_run.sh); "
                     "per-capture R/G, B/G normalized by their medians, median across "
                     f"captures, degree-{DEG} polynomial fit of log ratio, inverted at the "
                     "ALSC cell centres, 1 at the frame centre (scripts/flat_field_fit.py)",
           "fit_rms": {}, "edge_over_centre": {}, "scatter": {}}
    for key, name in (("r", "cr"), ("b", "cb")):
        ev, rms = fit_surface(p[key], x, y)
        shape = cell_shapes(ev)
        rad = np.hypot(x, y) / np.hypot(1, RAW_H / RAW_W)
        fitted = ev(x, y)
        e_c = float(fitted[rad > 0.85].mean() / fitted[rad < 0.15].mean())
        scatter = float(np.mean([np.nanstd(np.log(each / p[key])) for each in p[key + "_each"]]))
        out[name] = [round(float(v), 4) for v in shape.ravel()]
        out["fit_rms"][name] = round(rms, 4)
        out["edge_over_centre"][name] = round(e_c, 3)
        out["scatter"][name] = round(scatter, 4)
        print(f"{name}: {key.upper()}/G edge/centre {e_c:.3f}, fit rms {rms * 100:.1f}%, "
              f"per-capture scatter {scatter * 100:.1f}%, correction range "
              f"{shape.min():.3f}-{shape.max():.3f}")
    Path(a.out).write_text(json.dumps(out, indent=1) + "\n")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
