"""Timelapse video of the first night's recorded camera stream, with overlays from the logs.

Summary:
    Reads the MJPEG stream recorded from the hub on 2026-12-04 (data/
    night_20261204_stream.mjpeg, 21:08–21:38 PST) and writes an MP4 timelapse with the
    telescope interface's overlays redrawn from the night's logs: crosshair, a box on
    each located fix with a 3× zoomed inset of it (top right), the closed-loop hold
    point, a status line (time, the software's state, tracking error), and above it a
    plain-language caption of what is happening (`CAPTIONS`, timed from the logs). For
    showing the night to people.

Details:
    - Stream: multipart parts with X-Wall-Time (the Zero's capture wall time, within
      ~0.1 s of the 3B+'s clock that night) and a JPEG reduced from the 2592×1944 sensor.
      Shown rotated 180°, as the page does by default (`RS.BASE_FLIP`).
    - Fixes (wall time, sensor pixels): the 21:00 session's `fixes.jsonl`, and the hub's
      closed-loop logs (`data/guide_pi/guide_track_*.csv`): their `t_wall` column when
      present, otherwise the file's start time (name, PST) plus camera-clock offsets
      (±~1 s). A fix is drawn when one lies within `FIX_WINDOW_S` of the frame.
    - Status text: the session's phases (`phases.jsonl`) and hub events from its journal
      (`data/hub_journal_20261204.txt`: gotos, tracking, spiral searches, the watchdog
      stop), the most recent one shown.
    - Output: frames sampled at a constant `SPEEDUP`× timelapse rate (the newest stream
      frame at each output time), encoded with ffmpeg (H.264, yuv420p, CRF 27) to
      data/first_night_20261204_timelapse.mp4. Needs ffmpeg on PATH and Pillow (via
      matplotlib, a dev dependency).

Usage:
    uv run python scripts/make_night_video.py [--speedup 8] [--fps 15] [--out PATH]
"""

import argparse
import csv
import glob
import io
import json
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
PST = timezone(timedelta(hours=-8))
SENSOR = (2592, 1944)
FIX_WINDOW_S = 1.0

# Plain-language captions for viewers: (start time PST on 2026-12-04, text), each shown
# until the next. Times from the session log, legs.jsonl, the hub's journal and the
# exposure scan's settings.jsonl.
CAPTIONS = [
    ("21:08:53", "Re-centering Saturn before the next test"),
    ("21:10:27", "Test: driving altitude up at a fixed speed, to see how far the image moves"),
    ("21:10:37", "Test: driving altitude down at a fixed speed"),
    ("21:10:47", "Re-centering Saturn with small corrective moves"),
    ("21:12:16", "Test: altitude up, faster"),
    ("21:12:22", "Test: altitude down, faster"),
    ("21:12:27", "Re-centering Saturn with small corrective moves"),
    ("21:13:46", "Test: driving azimuth one way"),
    ("21:13:56", "Test: azimuth the other way; Saturn drifts out of view"),
    ("21:14:07", "Saturn lost: tracking keeps the last rates for 60 s, then gives up"),
    ("21:15:14", "Mount stopped: Saturn drifts away while its position is worked out"),
    ("21:18:26", "Re-finding Saturn: moving to where the logs predict it is (dead reckoning)"),
    ("21:18:30", "Found at the edge; while re-centering, a sign error sends it back out"),
    ("21:19:20", "Recovering: driving altitude down until Saturn reappears"),
    ("21:19:32", "Saturn back: tracking again, nudging it towards the center"),
    ("21:20:11", "A lost serial reply trips the firmware watchdog: motors stop, Saturn drifts off"),
    ("21:21:50", "Re-finding Saturn: predicted position, then a spiral search"),
    ("21:22:04", "Found by the spiral search; tracking restarts"),
    ("21:22:13", "Re-centering Saturn with small corrective moves"),
    ("21:23:17", "Exposure and gain scan: 48 camera settings while tracking holds Saturn"),
    ("21:26:57", "Closed-loop tracking: the camera holds Saturn still while the sky turns"),
]


def caption_at(t: float) -> str:
    """The caption in force at wall time t ('' before the first)."""
    out = ""
    for hhmmss, text in CAPTIONS:
        start = datetime.strptime("2026-12-04 " + hhmmss, "%Y-%m-%d %H:%M:%S").replace(tzinfo=PST)
        if start.timestamp() <= t:
            out = text
    return out


def read_stream(path: Path):
    """(wall_time, jpeg bytes) for each part of a recorded multipart MJPEG stream."""
    data = path.read_bytes()
    out, pos = [], 0
    while True:
        i = data.find(b"--frame", pos)
        if i < 0:
            break
        h_end = data.find(b"\r\n\r\n", i)
        if h_end < 0:
            break
        head = data[i:h_end].decode("latin-1")
        m_len = re.search(r"Content-Length:\s*(\d+)", head)
        m_t = re.search(r"X-Wall-Time:\s*([\d.]+)", head)
        if not m_len:
            pos = h_end + 4
            continue
        n = int(m_len.group(1))
        body = data[h_end + 4:h_end + 4 + n]
        if m_t and len(body) == n:
            out.append((float(m_t.group(1)), body))
        pos = h_end + 4 + n
    return out


def read_fixes():
    """(wall_time, x, y, target_x|None, target_y|None) from the session and guide logs."""
    fixes = []
    for line in open(DATA / "night_20261204_210026" / "fixes.jsonl"):
        f = json.loads(line)
        if f.get("found") and f.get("frame"):
            fixes.append((f["frame"]["wall_time"], f["x"], f["y"], None, None))
    for path in sorted(glob.glob(str(DATA / "guide_pi" / "guide_track_*.csv"))):
        rows = list(csv.DictReader(open(path)))
        if not rows:
            continue
        start = datetime.strptime(Path(path).stem[-15:], "%Y%m%d_%H%M%S").replace(tzinfo=PST).timestamp()
        t0 = float(rows[0]["t_camera_s"])
        for r in rows:
            t = float(r["t_wall"]) if r.get("t_wall") else start + float(r["t_camera_s"]) - t0
            x, y = float(r["x_px"]), float(r["y_px"])
            fixes.append((t, x, y, x - float(r["err_x_px"]), y - float(r["err_y_px"])))
    fixes.sort()
    return fixes


def read_events():
    """(wall_time, label) for the session's phases and the hub's main events."""
    ev = [(json.loads(l)["t"], json.loads(l)["phase"].split(" ", 1)[1])
          for l in open(DATA / "night_20261204_210026" / "phases.jsonl")]
    pats = [(r"goto .* started", "goto"),
            (r"scripted rates started for tracking", "closed-loop tracking"),
            (r"scripted rates started for spiral search", "spiral search"),
            (r"scripted rates started for calibration", "calibration"),
            (r"EVT watchdog stopped", "firmware watchdog stopped tracking"),
            (r"guide tracking failed", "tracking ended")]
    jf = DATA / "hub_journal_20261204.txt"
    if jf.exists():
        for line in open(jf):
            m = re.match(r".*?(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3}) \w+ (.*)", line)
            if not m:
                continue
            for pat, label in pats:
                if re.search(pat, m.group(3)):
                    t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=PST).timestamp()
                    ev.append((t + int(m.group(2)) / 1000, label))
    ev.sort()
    return ev


def nearest(seq, t, window):
    """The item of time-sorted `seq` nearest to t within `window` seconds, or None."""
    lo, hi = 0, len(seq)
    while lo < hi:
        mid = (lo + hi) // 2
        if seq[mid][0] < t:
            lo = mid + 1
        else:
            hi = mid
    best = None
    for k in (lo - 1, lo):
        if 0 <= k < len(seq) and abs(seq[k][0] - t) <= window:
            if best is None or abs(seq[k][0] - t) < abs(best[0] - t):
                best = seq[k]
    return best


def render(jpeg: bytes, t: float, fix, label: str, speedup: float, font,
           caption: str = "") -> Image.Image:
    img = Image.open(io.BytesIO(jpeg)).convert("RGB").rotate(180)
    w, h = img.size
    if w < 960:                                     # upscale small previews for video
        img = img.resize((w * 2, h * 2), Image.LANCZOS)
        w, h = img.size
    d = ImageDraw.Draw(img)
    sx, sy = w / SENSOR[0], h / SENSOR[1]

    def to_px(x, y):                                # sensor px -> rotated display px
        return w - x * sx, h - y * sy

    for k in range(0, w, 16):                       # dashed crosshair
        d.line([(k, h / 2), (k + 8, h / 2)], fill=(255, 255, 255), width=1)
    for k in range(0, h, 16):
        d.line([(w / 2, k), (w / 2, k + 8)], fill=(255, 255, 255), width=1)
    status = []
    if fix is not None:
        fx, fy = to_px(fix[1], fix[2])
        # A 3x zoomed inset around the fix (top right), so the target is visible.
        half, zoom = 60, 3
        box = (int(fx - half), int(fy - half), int(fx + half), int(fy + half))
        inset = img.crop(box).resize((2 * half * zoom, 2 * half * zoom), Image.LANCZOS)
        ix = w - inset.width - 12
        img.paste(inset, (ix, 44))
        d.rectangle([ix - 1, 43, ix + inset.width, 44 + inset.height], outline=(120, 120, 120), width=1)
        d.text((ix + 6, 48), f"×{zoom}", fill=(200, 200, 200), font=font)
        r = 18
        d.rectangle([fx - r, fy - r, fx + r, fy + r], outline=(0, 255, 0), width=2)
        if fix[3] is not None:
            tx, ty = to_px(fix[3], fix[4])
            d.line([(tx - 10, ty), (tx + 10, ty)], fill=(255, 200, 0), width=2)
            d.line([(tx, ty - 10), (tx, ty + 10)], fill=(255, 200, 0), width=2)
            err = ((fix[1] - fix[3]) ** 2 + (fix[2] - fix[4]) ** 2) ** 0.5
            status.append(f"error {err:4.0f} px ({err * 0.457:.0f}″)")
    stamp = datetime.fromtimestamp(t, PST).strftime("%H:%M:%S")
    text = f"{stamp} PST  ×{speedup:g}   {label}" + ("   " + status[0] if status else "")
    d.rectangle([0, h - 30, w, h], fill=(0, 0, 0))
    d.text((10, h - 26), text, fill=(255, 255, 255), font=font)
    if caption:                                     # the plain-language line above it
        d.rectangle([0, h - 62, w, h - 30], fill=(20, 20, 20))
        d.text((10, h - 57), caption, fill=(255, 215, 120), font=font)
    d.text((10, 8), "roboscope · first night · Saturn · 4 Dec 2026", fill=(255, 255, 255), font=font)
    return img


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--speedup", type=float, default=8.0)
    p.add_argument("--fps", type=float, default=15.0)
    p.add_argument("--out", type=Path, default=DATA / "first_night_20261204_timelapse.mp4")
    a = p.parse_args(argv)
    frames = read_stream(DATA / "night_20261204_stream.mjpeg")
    frames.sort(key=lambda f: f[0])
    fixes, events = read_fixes(), read_events()
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 18)
    except OSError:
        font = ImageFont.load_default()
    t_first, t_last = frames[0][0], frames[-1][0]
    dt_out = a.speedup / a.fps
    print(f"{len(frames)} stream frames {datetime.fromtimestamp(t_first, PST):%H:%M:%S}–"
          f"{datetime.fromtimestamp(t_last, PST):%H:%M:%S}; {len(fixes)} fixes; {len(events)} events")
    with tempfile.TemporaryDirectory() as tmp:
        k, i, t = 0, 0, t_first
        while t <= t_last:
            while i + 1 < len(frames) and frames[i + 1][0] <= t:
                i += 1
            fix = nearest(fixes, frames[i][0], FIX_WINDOW_S)
            past = [e for e in events if e[0] <= t]
            label = past[-1][1] if past else ""
            render(frames[i][1], t, fix, label, a.speedup, font,
                   caption_at(t)).save(f"{tmp}/f{k:06d}.jpg", quality=92)
            k += 1
            t += dt_out
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(a.fps),
                        "-i", f"{tmp}/f%06d.jpg", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-crf", "27",
                        "-preset", "slow", str(a.out)],
                       check=True)
    print(f"wrote {a.out} ({k} frames, {k / a.fps:.0f} s)")


if __name__ == "__main__":
    main()
