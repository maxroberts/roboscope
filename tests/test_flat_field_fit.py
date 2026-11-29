"""Tests of scripts/flat_field_fit.py (the flat-field colour-shading fit) on synthetic data.

Details:
    The script lives in scripts/, so it is loaded from its path. Synthetic captures: a
    known smooth colour pattern (R/G and B/G rising towards the edges, as measured on the
    telescope) times a different random "scene" per capture, with the scene shifted
    between captures like the mount offsets do. Checks that the fit recovers the pattern
    (the written correction is its inverse, 1 at the frame centre: within 1.5% on average and 5% in
    the worst cell, which is a corner masked in every capture and so extrapolated; the
    synthetic scene varies far more than the real one did) and that
    clipped blocks are ignored.
"""

import importlib.util
import json
from pathlib import Path

import numpy as np

_spec = importlib.util.spec_from_file_location(
    "flat_field_fit", Path(__file__).parents[1] / "scripts" / "flat_field_fit.py")
ff = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ff)


def _write_captures(tmp_path, n=16, seed=1):
    rng = np.random.default_rng(seed)
    x, y = ff.block_xy((60, 81))
    rr = x ** 2 + y ** 2
    true_r, true_b = 1 + 0.2 * rr, 1 + 0.3 * rr          # fixed pattern
    big = rng.uniform(0.6, 1.4, size=(3, 120, 162))     # a scene larger than the frame
    for k in range(n):
        oy, ox = rng.integers(0, 60), rng.integers(0, 81)
        scene = big[:, oy:oy + 60, ox:ox + 81]
        g = 300 * scene[1]
        d = {"G1": g, "G2": g, "R": 200 * scene[0] * true_r, "B": 180 * scene[2] * true_b}
        for c in ("G1", "G2", "R", "B"):
            d[c + "_max"] = np.full((60, 81), 600.0)
        d["R_max"][:5, :5] = 1023                        # a clipped corner, to be ignored
        d["R"][:5, :5] = 5000
        np.savez(tmp_path / f"ff_{k}.npz", **d)
    return true_r, true_b


def test_fit_recovers_pattern(tmp_path):
    _write_captures(tmp_path)
    out = tmp_path / "tables.json"
    assert ff.main([str(tmp_path), "--out", str(out), "--date", "2026-01-01"]) == 0
    d = json.loads(out.read_text())
    cols, rows = d["grid"]
    yy, xx = np.mgrid[:rows, :cols]
    x = ((xx + 0.5) * ff.RAW_W / cols - ff.RAW_W / 2) / (ff.RAW_W / 2)
    y = ((yy + 0.5) * ff.RAW_H / rows - ff.RAW_H / 2) / (ff.RAW_W / 2)
    for key, k in (("cr", 0.2), ("cb", 0.3)):
        want = 1 / (1 + k * (x ** 2 + y ** 2))     # 1 at the frame centre (x = y = 0)
        got = np.array(d[key]).reshape(rows, cols)
        err = np.abs(got / want - 1)
        # Worst cell: the corner masked as clipped in every capture (extrapolated).
        assert err.max() < 0.05 and err.mean() < 0.015, key
        assert d["fit_rms"][key] < 0.15      # scene noise left after the median (~0.1 here)
