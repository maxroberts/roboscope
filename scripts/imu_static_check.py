"""Static IMU check (test T0.1): noise, stability and gravity magnitude with the IMU still.

Summary:
    Reads an IMU capture (one JSON sample per line: seq, t, ax, ay, az [g], gx, gy, gz
    [°/s], mx, my, mz) taken with the IMU perfectly still, and reports how well its
    accelerometer can measure tilt: noise per sample and per 1-s mean, the tilt Allan
    deviation against averaging time (where averaging stops helping), drift over the
    capture, |a| against 1 g, and the gyro's bias and noise. Writes a figure and a
    JSON summary next to the input, or into --out.

Details:
    Used by documentation/test_plan_drive_lag.md (T0.1). Captures come from the hub's
    /api/imu (scripts on the 3B+ save them under data/imu_static_*.jsonl). The tilt
    angle is the angle between each (averaged) gravity vector and the capture's mean
    gravity vector, so it needs no calibration and no knowledge of how the board is
    mounted; it is what the first night's "gravity swing" measurements used. One
    orientation can't separate offsets from scale errors: |a| ≠ 1 g only says the sum
    of those errors along gravity's direction is nonzero (T0.2 separates them).

Usage:
    uv run python scripts/imu_static_check.py data/imu_static_YYYYMMDD_HHMMSS.jsonl [--out DIR]
"""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

BLUE, ORANGE, TEXT2, GRID = "#257de0", "#f47230", "#666666", "#e6e6e6"


def tilt_deg(vecs: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Angle (deg) between each row of `vecs` and the unit vector `ref`."""
    u = vecs / np.linalg.norm(vecs, axis=1, keepdims=True)
    return np.degrees(np.arccos(np.clip(u @ ref, -1.0, 1.0)))


def allan_tilt(acc: np.ndarray, rate_hz: float, taus_s: list[float]) -> list[tuple]:
    """Allan deviation of tilt (deg) per averaging time: sqrt(½·mean((θ_{k+1} − θ_k)²))
    over consecutive non-overlapping averages, θ being the angle between successive
    averaged gravity vectors (so the result doesn't depend on the board's orientation)."""
    out = []
    for tau in taus_s:
        n = int(round(tau * rate_hz))
        m = len(acc) // n
        if n < 1 or m < 3:
            continue
        means = acc[: m * n].reshape(m, n, 3).mean(axis=1)
        u = means / np.linalg.norm(means, axis=1, keepdims=True)
        d = np.degrees(np.arccos(np.clip(np.sum(u[1:] * u[:-1], axis=1), -1.0, 1.0)))
        out.append((tau, float(np.sqrt(0.5 * np.mean(d ** 2))), m))
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("capture", type=Path)
    p.add_argument("--out", type=Path, default=None, help="output directory (default: next to the capture)")
    a = p.parse_args(argv)
    rows = np.array([json.loads(line)[:8] for line in open(a.capture)], dtype=float)
    rows = rows[np.argsort(rows[:, 1])]
    t, acc, gyr = rows[:, 1] - rows[0, 1], rows[:, 2:5], rows[:, 5:8]
    rate = (len(t) - 1) / t[-1]
    ref = acc.mean(axis=0) / np.linalg.norm(acc.mean(axis=0))
    tilt = tilt_deg(acc, ref)
    n1 = int(round(rate))
    m = len(acc) // n1
    sec = acc[: m * n1].reshape(m, n1, 3).mean(axis=1)
    tilt_1s = tilt_deg(sec, ref)
    first, last = acc[: n1 * 30].mean(axis=0), acc[-n1 * 30:].mean(axis=0)
    drift = float(np.degrees(np.arccos(np.clip(
        (first / np.linalg.norm(first)) @ (last / np.linalg.norm(last)), -1.0, 1.0))))
    mag = np.linalg.norm(acc, axis=1)
    allan = allan_tilt(acc, rate, [0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 30, 60])
    res = {
        "capture": a.capture.name, "samples": int(len(t)), "duration_s": round(float(t[-1]), 1),
        "rate_hz": round(float(rate), 2),
        "accel_noise_g_per_axis": [round(float(v), 5) for v in acc.std(axis=0)],
        "tilt_noise_deg_per_sample_rms": round(float(np.sqrt(np.mean(tilt ** 2))), 4),
        "tilt_noise_deg_1s_means_rms": round(float(np.sqrt(np.mean(tilt_1s ** 2))), 4),
        "tilt_drift_deg_first_vs_last_30s": round(drift, 4),
        "gravity_magnitude_g": {"mean": round(float(mag.mean()), 4), "std": round(float(mag.std()), 4)},
        "gyro_bias_dps": [round(float(v), 3) for v in gyr.mean(axis=0)],
        "gyro_noise_dps": [round(float(v), 3) for v in gyr.std(axis=0)],
        "allan_tilt_deg": [{"tau_s": tau, "adev_deg": round(v, 5), "n": n} for tau, v, n in allan],
    }
    out = a.out or a.capture.parent
    out.mkdir(parents=True, exist_ok=True)
    stem = a.capture.stem
    (out / f"{stem}_summary.json").write_text(json.dumps(res, indent=1))
    plt.rcParams.update({"font.size": 9.5, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.grid": True, "grid.color": GRID, "axes.edgecolor": GRID})
    fig, axs = plt.subplots(1, 2, figsize=(8.4, 3.3))
    axs[0].plot(t / 60, tilt * 60, color=GRID, lw=0.8, label="each sample")
    axs[0].plot((np.arange(m) + 0.5) / 60, tilt_1s * 60, color=BLUE, lw=1.6, label="1-s means")
    axs[0].set_xlabel("minutes"); axs[0].set_ylabel("tilt from the mean (arcmin)")
    axs[0].set_title("IMU at rest: tilt noise and drift", loc="left"); axs[0].legend(frameon=False, fontsize=8.5)
    taus = [x[0] for x in allan]; adev = [x[1] * 60 for x in allan]
    axs[1].loglog(taus, adev, "o-", color=ORANGE, mec="white", mew=1.2)
    axs[1].set_xlabel("averaging time (s)"); axs[1].set_ylabel("tilt Allan deviation (arcmin)")
    axs[1].set_title("Averaging helps until drift takes over", loc="left")
    fig.tight_layout(); fig.savefig(out / f"{stem}.png", dpi=150); plt.close(fig)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
