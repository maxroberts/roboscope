"""Figures and numbers for the first night on the sky (2026-12-04), from the raw logs.

Summary:
    Reads the night's logs under data/ and writes the figures and a summary.json used by
    documentation/first_night_2026-12-04.md into documentation/figures/first_night/.
    Rerun it after fetching more data from the hub; sections whose data is missing are
    skipped (and listed in summary.json under "skipped").

Details:
    Inputs (all under data/, git-ignored; copied from the 3B+'s ~/roboscope/data):
      - night_20261204_210026/: the 21:00 session (phases, fixes, mount at 10 Hz, IMU at
        20 Hz, guide status, legs); see the report for the phases.
      - guide_pi/: the hub's data/guide (calibrations, guide_track_*.csv closed-loop
        logs, and, when fetched after 21:27, rates_log.jsonl, guide_sky_*.csv,
        openloop_runs.jsonl, reacquire_log.jsonl).
      - openloop_20261204_214920.jsonl: open loop at measured closed-loop rates (21:49).
      - expscan_20261204_212317/: exposure/gain scan frames (analysis grid, uint16).
      - backlash_20261204_163855.json: the afternoon's second LED backlash run.
      - site.json + sky/: the sky model (the site never appears in any output).
    Figures (PNG, light theme, reference palette of the dataviz method: blue #257de0,
    orange #f47230, aqua #00b894; at most three series per panel):
      closed_loop_error.png, rates_vs_sky.png, rates_ratio.png, imu_vs_encoder.png,
      openloop_drift.png,
      exposure_scan.png, led_backlash.png.
    Times in figures are local (PST, UTC−8). Image units are full-sensor pixels
    (0.457″/px measured from Saturn's drift).

Usage:
    uv run python scripts/analyse_first_night.py
"""

import csv
import glob
import json
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "documentation" / "figures" / "first_night"
SESSION = DATA / "night_20261204_210026"
GUIDE = DATA / "guide_pi"
PST = timezone(timedelta(hours=-8))
SID = 15.041 / 3600                      # sidereal rate, deg/s
SCALE = 0.457                            # ″/px, measured (Saturn's drift)
# Encoder degrees are reported in one basis: the 2026-11-24 counts/° (3085 az, 4230 alt).
# Logs written with other counts/° (rates_log after ~22:00 used 3100/4091) are converted.
CPD_REF = {"az": 3085.0, "alt": 4230.0}
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"

summary: dict = {"skipped": []}


def style():
    """Recessive axes and grid; text in text inks (dataviz method)."""
    plt.rcParams.update({
        "figure.dpi": 110, "savefig.dpi": 150, "font.size": 9.5, "axes.titlesize": 10,
        "axes.edgecolor": GRID, "axes.labelcolor": TEXT2, "xtick.color": TEXT2,
        "ytick.color": TEXT2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
        "axes.spines.top": False, "axes.spines.right": False, "text.color": TEXT,
        "axes.titlecolor": TEXT, "legend.frameon": False, "lines.linewidth": 2,
    })


def jl(path: Path) -> list:
    return [json.loads(line) for line in open(path)] if path.exists() else []


def local(t: float) -> datetime:
    return datetime.fromtimestamp(t, PST)


def sky_model():
    """(az, alt) of Saturn at wall time t, or None without the site file."""
    site = DATA / "site.json"
    if not site.exists():
        return None
    from roboscope.sky.site import Site
    from roboscope.sky.sky import Sky
    s = json.loads(site.read_text())
    sky = Sky(Site(s["lat_deg"], s["lon_deg"], s.get("elevation_m", 0.0)), data_dir=DATA / "sky")

    def rates(t: float) -> tuple:
        a0 = sky.body_altaz("saturn", datetime.fromtimestamp(t - 30, timezone.utc))
        a1 = sky.body_altaz("saturn", datetime.fromtimestamp(t + 30, timezone.utc))
        return (((a1.az_deg - a0.az_deg + 180) % 360 - 180) / 60, (a1.alt_deg - a0.alt_deg) / 60)
    return rates


def track_csv(name: str) -> dict | None:
    """A guide_track CSV as arrays, with approximate wall times from the file name."""
    f = GUIDE / f"guide_track_{name}.csv"
    if not f.exists():
        return None
    rows = list(csv.DictReader(open(f)))
    if not rows:
        return None
    t = np.array([float(r["t_camera_s"]) for r in rows])
    start = datetime.strptime(name, "%Y%m%d_%H%M%S").replace(tzinfo=PST).timestamp()
    tw = (np.array([float(r["t_wall"]) for r in rows]) if rows[0].get("t_wall")
          else start + (t - t[0]))
    col = lambda k: np.array([float(r[k]) for r in rows])        # noqa: E731
    return {"t": tw, "ex": col("err_x_px"), "ey": col("err_y_px"), "raz": col("rate_az_dps"),
            "ralt": col("rate_alt_dps")}


# -- 1. closed loop ------------------------------------------------------------------------

def fig_closed_loop():
    run = track_csv("20261204_205534")
    fixes = [f for f in jl(SESSION / "fixes.jsonl") if f["tag"] == "p2_drift" and f["found"]]
    if run is None or len(fixes) < 5:
        summary["skipped"].append("closed_loop_error"); return
    t = np.array([f["frame"]["wall_time"] for f in fixes])
    floor = {}
    for k in ("x", "y"):
        v = np.array([f[k] for f in fixes])
        floor[k] = float((v - np.polyval(np.polyfit(t, v, 1), t)).std())
    t0 = run["t"][0]
    hold = (run["t"] - t0) > 20                              # after acquisition
    err = np.hypot(run["ex"], run["ey"])
    summary["closed_loop"] = {
        "run": "20:55:34, 532 s, calibration 2 (20:44)", "fixes": int(len(err)),
        "fix_rate_hz": round(len(err) / (run["t"][-1] - t0), 2),
        "rms_px": round(float(np.sqrt((err[hold] ** 2).mean())), 1),
        "rms_x_px": round(float(run["ex"][hold].std()), 1), "rms_y_px": round(float(run["ey"][hold].std()), 1),
        "p95_px": round(float(np.percentile(err[hold], 95)), 1),
        "noise_floor_px": {k: round(v, 2) for k, v in floor.items()},
        "noise_floor_fixes": len(fixes)}
    fig, axs = plt.subplots(2, 1, figsize=(7.2, 4.2), sharex=True)
    for ax, k, lab in ((axs[0], "ex", "x"), (axs[1], "ey", "y")):
        s = floor[lab[0]]
        ax.axhspan(-s, s, color=GRID, zorder=0)
        ax.plot((run["t"] - t0) / 60, run[k], color=BLUE, lw=1.2)
        ax.set_ylabel(f"error {lab} (px)")
        ax.set_ylim(-40, 40)
        ax.text(0.995, 0.92, f"rms {run[k][hold].std():.1f} px; grey band ±{s:.1f} px = centroid noise "
                f"with motors stopped", transform=ax.transAxes, ha="right", va="top", color=TEXT2, fontsize=8.5)
    axs[1].set_xlabel("minutes since tracking started (20:55:34)")
    axs[0].set_title("Closed-loop tracking of Saturn: image error (1 px = 0.457″)", loc="left")
    fig.tight_layout(); fig.savefig(OUT / "closed_loop_error.png"); plt.close(fig)


# -- 2. rates against the sky model -----------------------------------------------------------

def encoder_rates_session():
    """60-s encoder rate windows during P1 (21:00:46–21:04:24), from mount.jsonl."""
    ph = jl(SESSION / "phases.jsonl")
    m = [r for r in jl(SESSION / "mount.jsonl") if "deg" in r and ph[0]["t"] + 20 < r["t"] < ph[1]["t"] - 2]
    t = np.array([r["t"] for r in m])
    out = []
    for s in np.arange(t[0], t[-1] - 59, 30):
        k = (t >= s) & (t < s + 60)
        out.append((s + 30, *(np.polyfit(t[k], [r["deg"][a] for r, kk in zip(m, k) if kk], 1)[0]
                              for a in ("az", "alt"))))
    return out


def fig_rates():
    rates = sky_model()
    if rates is None:
        summary["skipped"].append("rates_vs_sky (no data/site.json)"); return
    pts = encoder_rates_session()
    ol = jl(DATA / "openloop_20261204_214920.jsonl")
    if ol and "rates" in ol[0]:
        s = ol[0]["samples"]; tm = (s[0][0] + s[-1][0]) / 2
        pts.append((tm, ol[0]["rates"]["az"], ol[0]["rates"]["alt"]))
    for r in jl(GUIDE / "rates_log.jsonl"):
        if r.get("target", "").lower() != "saturn" or r.get("err_rms_px", 99) > 20:
            continue                       # only while Saturn was really held
        cpd = r.get("counts_per_degree") or CPD_REF
        pts.append((r["t"], *(r["enc_rates_dps"][a] * cpd[a] / CPD_REF[a] for a in ("az", "alt"))))
    tt = np.linspace(datetime(2026, 12, 4, 20, 30, tzinfo=PST).timestamp(),
                     datetime(2026, 12, 4, 22, 45, tzinfo=PST).timestamp(), 60)
    sk = np.array([rates(t) for t in tt])
    ratios = []
    for t, az, alt in pts:
        sa, sl = rates(t)
        ratios.append((local(t).strftime("%H:%M"), az / sa, alt / sl))
    summary["rates"] = {"points": [(a, round(b, 4), round(c, 4)) for a, b, c in ratios],
                        "note": "encoder rate / sky rate, encoder degrees at 3085/4230 counts/deg "
                                "(rates_log entries converted); Saturn, error < 20 px only"}
    fig, axs = plt.subplots(1, 2, figsize=(7.6, 3.2))
    x = [local(t) for t in tt]
    for ax, i, name in ((axs[0], 0, "azimuth"), (axs[1], 1, "altitude")):
        ax.plot(x, sk[:, i] / SID, color=BLUE, label="sky model (Saturn)")
        ax.plot([local(p[0]) for p in pts], [p[1 + i] / SID for p in pts], "o", ms=6, color=ORANGE,
                mec="white", mew=1.5, label="encoders while the target was held")
        ax.set_title(f"{name} rate (× sidereal)", loc="left")
        ax.xaxis.set_major_locator(matplotlib.dates.MinuteLocator(byminute=[0, 30], tz=PST))
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%H:%M", tz=PST))
        ax.set_xlabel("local time (PST)")
    axs[0].legend(loc="lower left", fontsize=8.5)
    fig.tight_layout(); fig.savefig(OUT / "rates_vs_sky.png"); plt.close(fig)
    # The same points as ratios: periodic error (az) and the slow alt trend (base tilt?).
    fig, axs = plt.subplots(1, 2, figsize=(7.6, 3.0), sharey=True)
    for ax, i, name in ((axs[0], 1, "azimuth"), (axs[1], 2, "altitude")):
        ax.axhline(1.0, color=TEXT2, lw=1, ls="--")
        groups = [[0]]                       # continuous stretches (gaps over 5 min break them)
        for k in range(1, len(pts)):
            if pts[k][0] - pts[k - 1][0] > 300:
                groups.append([])
            groups[-1].append(k)
        for grp in groups:
            ax.plot([local(pts[k][0]) for k in grp], [ratios[k][i] for k in grp], "o-", ms=5,
                    lw=1.2, color=BLUE, mec="white", mew=1)
        ax.set_title(f"{name}: encoder rate ÷ sky rate", loc="left")
        ax.xaxis.set_major_locator(matplotlib.dates.MinuteLocator(byminute=[0, 30], tz=PST))
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%H:%M", tz=PST))
        ax.set_xlabel("local time (PST)")
    fig.tight_layout(); fig.savefig(OUT / "rates_ratio.png"); plt.close(fig)


# -- 3. IMU against the altitude encoder -----------------------------------------------------

def imu_segments():
    """(encoder Δalt, IMU gravity swing, kind) for altitude motion in the session."""
    imu = np.array([r[:5] for r in jl(SESSION / "imu.jsonl")])
    imu = imu[np.argsort(imu[:, 1])]
    m = [r for r in jl(SESSION / "mount.jsonl") if "deg" in r]
    mt = np.array([r["t"] for r in m]); malt = np.array([r["deg"]["alt"] for r in m])

    def g(t0, t1):
        k = (imu[:, 1] >= t0) & (imu[:, 1] < t1)
        v = imu[k, 2:5].mean(axis=0)
        return v / np.linalg.norm(v)

    def swing(t0, t1):
        return float(np.degrees(np.arccos(np.clip(g(t0 - 0.75, t0 + 0.25) @ g(t1 - 0.25, t1 + 0.75), -1, 1))))

    segs, cur = [], None
    for r in m:
        s = r["speed"]["alt"]
        d = 1 if s > 0.005 else (-1 if s < -0.005 else 0)
        if d and cur and cur[2] == d:
            cur[1] = r["t"]
        else:
            if cur and cur[1] - cur[0] > 2:
                segs.append(tuple(cur))
            cur = [r["t"], r["t"], d] if d else None
    out = []
    for t0, t1, d in segs:
        e = float(np.interp(t1, mt, malt) - np.interp(t0, mt, malt))
        if abs(e) >= 0.05:
            out.append((abs(e), swing(t0, t1), "up" if d > 0 else "down"))
    ph = jl(SESSION / "phases.jsonl")
    t0, t1 = ph[0]["t"] + 20, ph[1]["t"] - 2
    e = float(np.interp(t1, mt, malt) - np.interp(t0, mt, malt))
    still = swing(ph[1]["t"] + 1.5, ph[1]["t"] + 3.5)
    return out, (abs(e), swing(t0 + 0.75, t1 - 0.75)), still


def fig_imu():
    if not (SESSION / "imu.jsonl").exists():
        summary["skipped"].append("imu_vs_encoder"); return
    segs, p1, still = imu_segments()
    r = np.array([s[1] / s[0] for s in segs])
    summary["imu"] = {"p1_encoder_deg": round(p1[0], 4), "p1_imu_deg": round(p1[1], 4),
                      "p1_ratio": round(p1[1] / p1[0], 3), "short_moves": len(segs),
                      "short_ratio_median": round(float(np.median(r)), 2),
                      "short_ratio_range": [round(float(r.min()), 2), round(float(r.max()), 2)],
                      "up_median": round(float(np.median([s[1] / s[0] for s in segs if s[2] == "up"])), 2),
                      "down_median": round(float(np.median([s[1] / s[0] for s in segs if s[2] == "down"])), 2),
                      "imu_noise_deg": round(still, 4)}
    fig, ax = plt.subplots(figsize=(5.4, 4.2))
    lim = 0.5
    ax.plot([0, lim], [0, lim], color=TEXT2, lw=1, ls="--")
    ax.text(0.30, 0.31, "tube follows encoder", rotation=37, color=TEXT2, fontsize=8.5)
    for kind, col in (("up", ORANGE), ("down", AQUA)):
        k = [s for s in segs if s[2] == kind]
        ax.plot([s[0] for s in k], [s[1] for s in k], "o", ms=7, color=col, mec="white", mew=1.5,
                label=f"short moves {kind} (nudges, calibration, legs)")
    ax.plot([p1[0]], [p1[1]], "D", ms=9, color=BLUE, mec="white", mew=1.5,
            label="4 min of continuous tracking (P1)")
    ax.set_xlim(0, lim); ax.set_ylim(0, lim)
    ax.set_xlabel("altitude change by the encoder (deg)")
    ax.set_ylabel("tube tilt change by the IMU (deg)")
    ax.set_title("Altitude: does the tube follow the motor?", loc="left")
    ax.legend(loc="upper left", fontsize=8.3)
    fig.tight_layout(); fig.savefig(OUT / "imu_vs_encoder.png"); plt.close(fig)


# -- 4. open-loop drift ----------------------------------------------------------------------

def fig_openloop():
    series = []
    fx = jl(SESSION / "fixes.jsonl")
    for tag, label in (("p4_open_cal", "calibrated rates (cal. 3)"), ("p5_open_learned", "rates the loop had learned")):
        f = [r for r in fx if r["tag"] == tag and r["found"]]
        if f:
            t = np.array([r["frame"]["wall_time"] for r in f])
            d = np.hypot([r["x"] - f[0]["x"] for r in f], [r["y"] - f[0]["y"] for r in f])
            series.append((label, t - t[0], d))
    ol = [r for r in jl(DATA / "openloop_20261204_214920.jsonl") if r.get("found")]
    if ol:
        t = np.array([r["t"] for r in ol])
        d = np.hypot([r["x"] - ol[0]["x"] for r in ol], [r["y"] - ol[0]["y"] for r in ol])
        series.append(("measured closed-loop rates", t - t[0], d))
    sky = sorted(GUIDE.glob("guide_sky_*.csv"))
    if sky:
        rows = list(csv.DictReader(open(sky[0])))
        t = np.array([float(r["t_wall"]) for r in rows])
        d = np.hypot([float(r["x_px"]) - float(rows[0]["x_px"]) for r in rows],
                     [float(r["y_px"]) - float(rows[0]["y_px"]) for r in rows])
        series.append(("sky model (Saturn)", t - t[0], d))
    if not series:
        summary["skipped"].append("openloop_drift"); return
    summary["openloop"] = {lab: {"duration_s": round(float(t[-1]), 0), "end_px": round(float(d[-1]), 0),
                                 "mean_px_s": round(float(d[-1] / max(t[-1], 1e-9)), 2)}
                           for lab, t, d in series}
    cols = [ORANGE, AQUA, BLUE, "#6a4ce2"]
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    for (lab, t, d), c in zip(series, cols):
        ax.plot(t, np.maximum(d, 1), color=c, lw=2,
                label=f"{lab}: {d[-1]:.0f} px in {t[-1]:.0f} s")
    ax.set_yscale("log")
    ax.set_xlabel("seconds of open loop"); ax.set_ylabel("image offset from start (px, log)")
    ax.set_title("Open-loop tracking of Saturn: drift by rate source", loc="left")
    ax.legend(loc="lower right", fontsize=8.5)
    fig.tight_layout(); fig.savefig(OUT / "openloop_drift.png"); plt.close(fig)


# -- 5. exposure scan ----------------------------------------------------------------------

def fig_expscan():
    files = sorted(glob.glob(str(DATA / "expscan_20261204_212317" / "e*_g*_*.npy")))
    if not files:
        summary["skipped"].append("exposure_scan"); return
    from roboscope.camera.starfind import find_star, frame_stats
    acc: dict = {}
    for f in files:
        e, g, _ = map(int, re.findall(r"e(\d+)_g(\d+)_(\d)", f)[0])
        a = np.load(f)
        bg, noise = frame_stats(a)
        fx = find_star(a, saturation=4092)
        acc.setdefault((e, g), []).append((noise, fx.snr if fx else np.nan, fx.peak if fx else np.nan,
                                           fx.flux if fx else np.nan, int((a >= 4092).sum())))
    E = sorted({k[0] for k in acc}); G = sorted({k[1] for k in acc})
    snr = np.array([[np.nanmean([v[1] for v in acc[(e, g)]]) for e in E] for g in G])
    peak = np.array([[np.nanmean([v[2] for v in acc[(e, g)]]) for e in E] for g in G])
    sat = np.array([[np.mean([v[4] for v in acc[(e, g)]]) for e in E] for g in G])
    noise = {g: round(float(np.mean([v[0] for e in E for v in acc[(e, g)]])), 2) for g in G}
    lin = [np.nanmean([v[3] for v in acc[(e, g)]]) / (e * g) for e in E for g in G
           if e >= 10 and np.nanmean([v[2] for v in acc[(e, g)]]) < 4000]
    summary["exposure_scan"] = {
        "noise_adu_by_gain": noise, "flux_per_ms_gain_median": round(float(np.median(lin)), 0),
        "flux_per_ms_gain_spread": [round(float(np.min(lin)), 0), round(float(np.max(lin)), 0)],
        "saturated_settings": [f"{e} ms × {g}" for gi, g in enumerate(G) for ei, e in enumerate(E) if sat[gi, ei] > 0],
        "best_snr_unsaturated": max(((snr[gi, ei], f"{e} ms × {g}") for gi, g in enumerate(G)
                                     for ei, e in enumerate(E) if sat[gi, ei] == 0 and not np.isnan(snr[gi, ei])))}
    fig, axs = plt.subplots(1, 2, figsize=(8.2, 3.4))
    for ax, data, title, cmap in ((axs[0], snr, "Saturn SNR", "Blues"),
                                  (axs[1], peak / 4092, "peak / full scale", "Blues")):
        im = ax.imshow(data, origin="lower", cmap=cmap, aspect="auto")
        ax.set_xticks(range(len(E)), [str(e) for e in E]); ax.set_yticks(range(len(G)), [str(g) for g in G])
        ax.set_xlabel("exposure (ms)"); ax.set_ylabel("gain"); ax.set_title(title, loc="left"); ax.grid(False)
        for gi in range(len(G)):
            for ei in range(len(E)):
                v = data[gi, ei]
                txt = "sat" if sat[gi, ei] > 0 else ("–" if np.isnan(v) else (f"{v:.0f}" if title.startswith("Saturn") else f"{v:.2f}"))
                frac = 0 if np.isnan(v) else v / np.nanmax(data)
                ax.text(ei, gi, txt, ha="center", va="center", fontsize=7,
                        color="white" if frac > 0.55 else TEXT)
        fig.colorbar(im, ax=ax, shrink=0.8)
    fig.tight_layout(); fig.savefig(OUT / "exposure_scan.png"); plt.close(fig)


# -- 6. afternoon LED backlash run (10 V mount supply) -----------------------------------------

def fig_led():
    f = DATA / "backlash_20261204_163855.json"
    if not f.exists():
        summary["skipped"].append("led_backlash"); return
    d = json.loads(f.read_text())
    fig, axs = plt.subplots(1, 2, figsize=(7.6, 3.2), sharey=True)
    for ax, axis in ((axs[0], "az"), (axs[1], "alt")):
        for leg in d["legs"]:
            if leg["axis"] != axis:
                continue
            s = np.array(leg["samples"]); i = 1 if axis == "az" else 2
            enc = np.abs(s[:, i] - s[0, i]); disp = np.hypot(s[:, 3] - s[0, 3], s[:, 4] - s[0, 4])
            ax.plot(enc, disp, color=ORANGE if leg["dir"] > 0 else AQUA, lw=1.5,
                    label=f"{'+' if leg['dir'] > 0 else '−'} legs")
        h, l = ax.get_legend_handles_labels()
        ax.legend(dict(zip(l, h)).values(), dict(zip(l, h)).keys(), loc="upper left", fontsize=8.5)
        ax.set_xlabel(f"{axis} encoder travel since the reversal (deg)")
        ax.set_title(f"{axis}: LED image motion after each reversal", loc="left")
    axs[0].set_ylabel("image displacement (px)")
    fig.tight_layout(); fig.savefig(OUT / "led_backlash.png"); plt.close(fig)


def calibrations():
    out = []
    for f in sorted(GUIDE.glob("guide_cal_*.json")):
        c = json.loads(f.read_text())
        out.append({"time": local(c["time"]).strftime("%H:%M"), "scale": round(c["scale_arcsec_px"], 3),
                    "roll": round(c["roll_deg"], 1), "axis_angle": round(c["axis_angle_deg"], 1),
                    "drift_as_s": round(c["drift_arcsec_s"], 1),
                    "rates_sid": {k: round(v, 3) for k, v in c["rates_sidereal"].items()},
                    "slack_deg": {k: round(v, 3) for k, v in c.get("slack_deg", {}).items()}})
    summary["calibrations"] = out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    style()
    for fn in (fig_closed_loop, fig_rates, fig_imu, fig_openloop, fig_expscan, fig_led, calibrations):
        fn()
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    print(json.dumps(summary, indent=1, default=str))


if __name__ == "__main__":
    main()
