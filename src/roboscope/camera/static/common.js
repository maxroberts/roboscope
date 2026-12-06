/*
  Shared code for the telescope interface's two pages: the full page "/"
  (static/index.html) and the phone page "/m" (static/mobile.html). Served at
  /common.js by roboscope.camera.server; each page loads it before its own script and
  keeps only its layout and wiring. Exposes one global, RS.

  What's here (each documented where it is defined):
    - helpers: RS.$, RS.fmt, RS.list, RS.post (POST JSON, throws the server's "error"),
      RS.logError (an error line on the page plus POST /api/client_log);
    - display preferences shared by both pages through localStorage: true colour and
      flip H/V on top of the base 180° rotation (RS.BASE_FLIP; RS.initPrefs);
    - the live view: RS.runStream reads /stream?type=octet and hands over the newest
      frame; RS.drawFrame draws it with the crosshair, the located-star box and the
      frame stamp;
    - mount steering: RS.makeJog (hold to move, release to stop; the safety rules are
      in its description; while closed loop holds a target the pad moves the hold point
      instead, POST /api/guide/nudge), RS.mountState (the header chip's word and the
      calibration hint);
    - the tube IMU readout's calculation: RS.imuTracker;
    - the Network panel: RS.networkPanel (GET /api/network, POST /api/network/switch);
    - the Tracking panel: RS.guidePanel (GET /api/guide, POST /api/guide/*: calibration,
      tracking, open loop on the sky model, re-acquire/find, spiral search;
      roboscope.mount.guide). It also sets RS.guideHolding, which RS.makeJog reads;
    - the Messages box: RS.watchMessages (shown only while a line has text).

  Plain browser JavaScript, no build step and no libraries, like the pages.
*/
const RS = (() => {
  const $ = id => document.getElementById(id);
  const fmt = (v, d = 2) => typeof v === "number" ? (Number.isInteger(v) ? v : v.toFixed(d)) : (v ?? "–");
  /* Fill a <dl> with key/value rows. */
  function list(el, obj) { el.innerHTML = Object.entries(obj).map(([k, v]) => `<dt>${k}</dt><dd>${fmt(v)}</dd>`).join(""); }
  /* POST JSON to the server; returns the reply, or throws an Error with its "error". */
  async function post(path, body) {
    const r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"},
                                 body: JSON.stringify(body || {})});
    const j = await r.json();
    if (!r.ok) throw new Error(j.error);
    return j;
  }
  /* Show `msg` in element `el` and send it to the server's log (best effort, never
     throws), tagged with the page (e.g. "/m"). */
  function logError(el, msg, tag = "") {
    el.textContent = msg;
    fetch("/api/client_log", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({message: (tag ? `[${tag}] ` : "") + msg, agent: navigator.userAgent})}).catch(() => {});
  }

  // ---- Display preferences (this browser only, shared by both pages) ----
  // BASE_FLIP: the camera sits rotated 180°, so every viewer shows the image flipped in
  // both axes by default (the user's choice, 2026-11-29: the scene then moves the right
  // way with the mount buttons). The flip H/V boxes flip relative to it
  // ("roboscope.flip2_x/y"; the older absolute "roboscope.flip_*" keys are dropped).
  // True colour ("roboscope.color", default on) toggles class "color" on <body>.
  const BASE_FLIP = {x: true, y: true};
  function initPrefs(colorBox, flipX, flipY) {
    colorBox.checked = localStorage.getItem("roboscope.color") !== "0";
    document.body.classList.toggle("color", colorBox.checked);
    colorBox.addEventListener("change", e => {
      localStorage.setItem("roboscope.color", e.target.checked ? "1" : "0");
      document.body.classList.toggle("color", e.target.checked);
    });
    for (const [box, k] of [[flipX, "x"], [flipY, "y"]]) {
      localStorage.removeItem("roboscope.flip_" + k);
      box.checked = localStorage.getItem("roboscope.flip2_" + k) === "1";
      box.addEventListener("change", e => localStorage.setItem("roboscope.flip2_" + k, e.target.checked ? "1" : "0"));
    }
  }

  // ---- Live view ----
  // runStream reads /stream?type=octet (the multipart stream labelled as plain bytes,
  // which browsers stream to fetch() without special handling) and splits the parts
  // itself ("--frame", headers with Content-Length, X-Seq, X-Wall-Time, a blank line,
  // the JPEG). Only the newest frame is decoded if decoding falls behind. Calls
  // onFrame(bitmap, {seq, wall, arrived}) for each decoded frame, onFlowing() at a
  // (re)connection's first frame, and onError(message) when the stream breaks; it then
  // retries every 2 s, forever.
  function runStream({onFrame, onFlowing = () => {}, onError = () => {}}) {
    const enc = new TextEncoder(), dec = new TextDecoder(), SEP = enc.encode("\r\n\r\n");
    const indexOf = (buf, pat) => {
      outer: for (let i = 0; i <= buf.length - pat.length; i++) {
        for (let j = 0; j < pat.length; j++) if (buf[i + j] !== pat[j]) continue outer;
        return i;
      }
      return -1;
    };
    const concat = (a, b) => { const c = new Uint8Array(a.length + b.length); c.set(a); c.set(b, a.length); return c; };
    let pending = null, drawing = false;
    async function drawNext() {
      drawing = true;
      while (pending) {
        const p = pending; pending = null;
        try {
          const bmp = await createImageBitmap(new Blob([p.jpg], {type: "image/jpeg"}));
          onFrame(bmp, p); bmp.close();
        } catch (e) { /* a bad JPEG: skip it */ }
      }
      drawing = false;
    }
    (async () => {
      for (;;) {
        let got = 0, frames = 0;
        const t0 = Date.now();
        try {
          const r = await fetch("/stream?type=octet&t=" + Date.now(), {cache: "no-store"});
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          if (!r.body) throw new Error("this browser gives no streaming response body");
          const reader = r.body.getReader();
          let buf = new Uint8Array(0);
          const more = async () => {
            const {value, done} = await reader.read(); if (done) throw new Error("stream ended");
            buf = concat(buf, value); got += value.length;
          };
          for (;;) {
            let i;
            while ((i = indexOf(buf, SEP)) < 0) await more();
            const head = dec.decode(buf.subarray(0, i));
            const get = k => (new RegExp(k + ":\\s*([^\\r\\n]+)", "i").exec(head) || [])[1];
            const len = Number(get("Content-Length"));
            while (buf.length < i + 4 + len) await more();
            if (++frames === 1) onFlowing();
            pending = {jpg: buf.slice(i + 4, i + 4 + len), seq: get("X-Seq"),
                       wall: Number(get("X-Wall-Time")), arrived: Date.now() / 1000};
            buf = buf.slice(i + 4 + len);
            if (!drawing) drawNext();
          }
        } catch (e) {
          onError(`stream: ${e.name}: ${e.message} after ${((Date.now() - t0) / 1000).toFixed(1)} s, `
                  + `${got} bytes, ${frames} frames (retrying)`);
          await new Promise(res => setTimeout(res, 2000));
        }
      }
    })();
  }
  /* Draw frame `bmp` (info p from runStream) on `canvas`, at the canvas's displayed
     width times the device pixel ratio. opts: settings (the camera settings: view,
     crosshair), status (/api/status: last_fix, info.sensor_size), flipX/flipY (the
     boxes, relative to BASE_FLIP), fontPx (stamp size in CSS px), tenths (stamp shows
     tenths of a second). Raw view keeps pixels visible (no smoothing). Overlays: a
     dashed black/white crosshair, a green box on the last located star (if found less
     than 30 s ago; flipped like the image), and the stamp "#seq HH:MM:SS[.d]  age
     N s" (age = arrival minus capture, across the camera Pi's and this device's
     clocks, so only as good as both). Returns the frame's age in seconds. */
  function drawFrame(canvas, bmp, p, {settings, status, flipX, flipY, fontPx = 12, tenths = true}) {
    const dpr = window.devicePixelRatio || 1;
    const w = Math.round(canvas.clientWidth * dpr), h = Math.round(w * bmp.height / bmp.width);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const g = canvas.getContext("2d");
    g.imageSmoothingEnabled = settings.view !== "raw";
    const fx = BASE_FLIP.x !== flipX, fy = BASE_FLIP.y !== flipY;
    g.save(); g.translate(fx ? w : 0, fy ? h : 0); g.scale(fx ? -1 : 1, fy ? -1 : 1);
    g.drawImage(bmp, 0, 0, w, h);
    g.restore();                          // overlays below stay unmirrored (readable text)
    const px = Math.max(1, Math.round(dpr));
    g.lineWidth = px;
    if (settings.crosshair) {
      for (const [color, off] of [["#fff", 0], ["#000", 6 * px]]) {
        g.strokeStyle = color; g.setLineDash([6 * px, 6 * px]); g.lineDashOffset = off;
        g.beginPath(); g.moveTo(w / 2, 0); g.lineTo(w / 2, h); g.moveTo(0, h / 2); g.lineTo(w, h / 2); g.stroke();
      }
      g.setLineDash([]);
    }
    const fix = status.last_fix, sensor = status.info && status.info.sensor_size;
    if (fix && fix.found && sensor && Date.now() / 1000 - fix.frame.wall_time < 30) {
      // The image covers the whole sensor in both views (full-sensor px -> canvas px).
      let x = fix.x / sensor[0] * w, y = fix.y / sensor[1] * h; const r = 12 * px;
      if (fx) x = w - x;
      if (fy) y = h - y;
      g.strokeStyle = "#0f0"; g.strokeRect(x - r, y - r, 2 * r, 2 * r);
    }
    const t = new Date(p.wall * 1000), pad = n => String(n).padStart(2, "0"), age = p.arrived - p.wall;
    const text = `#${p.seq} ${pad(t.getHours())}:${pad(t.getMinutes())}:${pad(t.getSeconds())}` +
                 (tenths ? `.${Math.floor(t.getMilliseconds() / 100)}` : "") + `  age ${age.toFixed(2)} s`;
    g.font = `${fontPx * px}px ui-monospace, monospace`;
    const box = (fontPx + 6) * px;
    g.fillStyle = "rgba(0,0,0,.7)"; g.fillRect(0, h - box, g.measureText(text).width + 10 * px, box);
    g.fillStyle = "#fff"; g.fillText(text, 5 * px, h - 5 * px);
    return age;
  }

  // ---- Mount steering ----
  /* Hold-to-move steering for the pad `buttons` (each with data-axis "az"/"alt" and
     data-dir ±1) and the stop button `stopBtn`. Safety rules (the server's MountJog is
     the other half):
       - while a button is held, POST /api/mount/jog {axis, direction, speed} goes out
         every 200 ms; the server stops an axis 0.6 s after its last heartbeat, so a
         dropped network or a closed tab stops it too;
       - release (pointerup, pointercancel, lost pointer capture) sends
         POST /api/mount/stop {axis}; the stop button stops both axes;
       - leaving the page (window blur, visibilitychange to hidden, pagehide) stops both;
       - touch: the default action is prevented on pointerdown (no scrolling or text
         selection) and the long-press menu is suppressed.
     speed() gives the °/s to send (the server clamps it per axis). onStatus(mount)
     gets each reply's mount status; onError(text) a refused move or stop ("" when a
     move is accepted again). Returns {start(axis, dir), stop(axis), stopAll(), held}
     for keyboard control. */
  function makeJog({buttons, stopBtn, speed, onStatus, onError, nudging = () => RS.guideHolding}) {
    const held = {};
    const mark = () => {
      for (const b of buttons) b.classList.toggle("held", !!held[b.dataset.axis] && held[b.dataset.axis].dir === Number(b.dataset.dir));
    };
    function start(axis, dir) {
      if (held[axis] && held[axis].dir === dir) return;
      if (held[axis]) clearInterval(held[axis].timer);
      // While closed loop holds a target, the pad moves its hold point instead of
      // driving the motor, so the loop follows without reversing an axis (engagement
      // policy); release then sends nothing. Otherwise it drives the motor as before.
      const viaGuide = nudging();
      const beat = viaGuide
        ? () => post("/api/guide/nudge", {axis, direction: dir}).then(() => onError(""))
            .catch(e => onError("nudge refused: " + e.message))
        : () => post("/api/mount/jog", {axis, direction: dir, speed: Number(speed())})
            .then(s => { onError(""); onStatus(s); })
            .catch(e => onError("move refused: " + e.message));
      beat();
      held[axis] = {dir, viaGuide, timer: setInterval(beat, 200)};
      mark();
    }
    function stop(axis) {
      if (!held[axis]) return;
      const viaGuide = held[axis].viaGuide;
      clearInterval(held[axis].timer); delete held[axis]; mark();
      if (!viaGuide) post("/api/mount/stop", {axis}).catch(e => onError("stop: " + e.message));
    }
    function stopAll() {
      for (const a in held) { clearInterval(held[a].timer); delete held[a]; }
      mark();
      post("/api/mount/stop", {}).catch(e => onError("stop: " + e.message));
    }
    for (const b of buttons) {
      const axis = b.dataset.axis, dir = Number(b.dataset.dir);
      b.addEventListener("pointerdown", e => { e.preventDefault(); b.setPointerCapture(e.pointerId); start(axis, dir); });
      for (const ev of ["pointerup", "pointercancel", "lostpointercapture"])
        b.addEventListener(ev, () => { if (held[axis] && held[axis].dir === dir) stop(axis); });
      b.addEventListener("contextmenu", e => e.preventDefault());
    }
    stopBtn.addEventListener("click", stopAll);
    const leave = () => { if (Object.keys(held).length) stopAll(); };
    window.addEventListener("blur", leave);
    window.addEventListener("pagehide", leave);
    document.addEventListener("visibilitychange", () => { if (document.hidden) leave(); });
    return {start, stop, stopAll, held};
  }
  /* The mount's state for the header chip, and the calibration hint: {word, bad, hint}.
     Words: not connected, fault, <busy>…, not calibrated, ready. */
  function mountState(m) {
    const [word, bad] = !m.connected ? ["not connected", true] : m.error ? ["fault", true]
      : m.busy ? [m.busy + "…", false] : m.calibrated === false ? ["not calibrated", true] : ["ready", false];
    const hint = m.calibrated === false
      ? "mount: encoders not calibrated. Use Calibrate (needed after every mount power-up; moves are refused until then)." : "";
    return {word, bad, hint};
  }

  // ---- Tube IMU readout ----
  // imuTracker keeps the last ~10 s of /api/imu samples (board frame, uncalibrated) and
  // computes: tilt change = angle between the gravity vector now (mean of the last
  // 0.5 s) and the reference (zero() sets it to the next reading; the first reading
  // otherwise), in arcmin; rotation = gyro magnitude minus the 10 s mean (a rough bias),
  // °/s; the last bump = when that rate last exceeded IMU_BUMP_DPS (4 °/s) and its peak
  // (bumps can shift the pointing with no encoder change: hardware_findings.md,
  // 2026-12-03); |a| = gravity magnitude, g. add(reply) takes a /api/imu reply and
  // returns {tilt, rate, bump, g} (bump: {t: ms epoch, peak}), or null until 10 samples
  // are in; lastSeq is the `after` for the next request.
  const IMU_BUMP_DPS = 4;
  function imuTracker() {
    let rows = [], ref = null, bump = null;
    const tr = {lastSeq: null, zero() { ref = null; bump = null; }};
    tr.add = j => {
      const c = Object.fromEntries(j.columns.map((n, i) => [n, i])), fresh = j.samples || [];
      if (fresh.length) tr.lastSeq = fresh[fresh.length - 1][c.seq];
      rows = rows.concat(fresh).slice(-200);
      if (rows.length < 10) return null;
      const mean = (rs, k) => rs.reduce((t, r) => t + r[c[k]], 0) / rs.length;
      const G = ["gx", "gy", "gz"], A = ["ax", "ay", "az"];
      const bias = G.map(k => mean(rows, k));
      const rate = r => Math.hypot(...G.map((k, i) => r[c[k]] - bias[i]));
      for (const r of fresh) {
        const w = rate(r);
        if (w > IMU_BUMP_DPS) {
          const recent = bump && Date.now() - bump.t < 1000;
          bump = {t: Date.now(), peak: recent ? Math.max(bump.peak, w) : w};
        }
      }
      const a = A.map(k => mean(rows.slice(-10), k));
      if (!ref) ref = a;
      const dot = a.reduce((t, v, i) => t + v * ref[i], 0) / (Math.hypot(...a) * Math.hypot(...ref));
      return {tilt: Math.acos(Math.min(1, Math.max(-1, dot))) * 180 / Math.PI * 60,
              rate: rate(rows[rows.length - 1]), bump, g: Math.hypot(...a)};
    };
    return tr;
  }
  /* The readout rows for a tracker result r. */
  function imuRows(r) {
    return {"tilt change ′": r.tilt.toFixed(1), "rotation °/s": r.rate.toFixed(2),
            "last bump": r.bump ? `${Math.round((Date.now() - r.bump.t) / 1000)} s ago, ${r.bump.peak.toFixed(1)} °/s` : "–",
            "|a| g": r.g.toFixed(3)};
  }

  // ---- Network panel ----
  /* Drive a Network panel: el = {box, cur, btns, msg, sum (optional)} elements;
     pagePath = this page's path ("/" or "/m"), for the reconnect URL; device = how to
     name this device in messages ("device", "phone"). Polls GET /api/network every 15 s
     (every 2 s while a switch runs or is being watched); hides the box when the server
     has no network backend. Shows the Pi's current Wi-Fi and address and a button per
     other saved network ("(not seen)" if absent from the Pi's last scan). A button asks
     for confirmation, naming where to reconnect (http://roboscope.local<path>, or the
     network's own address) and that the Pi returns to the current network if the new
     one doesn't come up in ~30 s, then POSTs /api/network/switch and watches for 2 min.
     While the Pi can't be reached, it says so and where to go; once reachable it shows
     the last switch's outcome (switching, done, reverted, failed). */
  function networkPanel(el, pagePath, device) {
    let timer = null, watchUntil = 0, lost = null;
    const fmtTime = t => t ? new Date(t * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}) : "?";
    const name = p => `${p.kind === "hotspot" ? "phone hotspot" : "home Wi-Fi"} "${p.ssid}"`;
    function show(n) {
      el.box.hidden = !n.available;
      if (!n.available) return false;
      const cur = (n.profiles || []).find(p => p.active);
      if (el.sum) el.sum.textContent = cur ? (cur.kind === "hotspot" ? "hotspot" : "home") : "";
      el.cur.textContent = n.error ? "can't read the Wi-Fi: " + n.error
        : cur ? `On ${name(cur)} · ${(n.current && n.current.address) || "no address"}` : "Not on Wi-Fi";
      const sw = n.switch, switching = !!(sw && sw.state === "switching");
      el.btns.replaceChildren(...(n.profiles || []).filter(p => !p.active).map(p => {
        const b = document.createElement("button");
        b.type = "button"; b.disabled = switching;
        b.textContent = `Switch to ${p.kind === "hotspot" ? "hotspot" : "home"}: ${p.ssid}` + (p.in_range ? "" : " (not seen)");
        b.title = `the telescope's Pi joins "${p.ssid}"` + (p.address ? ` as ${p.address}` : "");
        b.addEventListener("click", () => doSwitch(p, cur));
        return b;
      }));
      lost = null;
      el.msg.textContent = !sw ? "" : {
        switching: `Switching to "${sw.target}" since ${fmtTime(sw.started)}…`,
        done: `Switched to "${sw.target}" at ${fmtTime(sw.finished)}.`,
        reverted: `At ${fmtTime(sw.finished)}: ${sw.message}.`,
        failed: `SWITCH FAILED at ${fmtTime(sw.finished)}: ${sw.message}.`}[sw.state] || sw.state;
      return switching;
    }
    function poll() {
      clearTimeout(timer);
      const watching = () => Date.now() < watchUntil;
      fetch("/api/network").then(r => r.json()).then(n => {
        timer = setTimeout(poll, show(n) || watching() ? 2000 : 15000);
      }).catch(() => {
        if (watching() && lost) el.msg.textContent = lost;
        timer = setTimeout(poll, watching() ? 2000 : 15000);
      });
    }
    async function doSwitch(p, cur) {
      const back = cur ? `"${cur.ssid}"` : "its current network";
      const url = `http://roboscope.local${pagePath}` + (p.address ? ` (or http://${p.address}${pagePath})` : "");
      if (!confirm(`Move the telescope to ${name(p)}?\n\n` +
                   `This page loses the telescope unless this ${device} is on "${p.ssid}" too. Then open ${url}.\n\n` +
                   `If "${p.ssid}" doesn't come up within about 30 s, the telescope goes back to ${back}.` +
                   (p.in_range ? "" : `\n\n"${p.ssid}" wasn't seen in the Pi's last scan.`))) return;
      try { await post("/api/network/switch", {profile: p.profile}); }
      catch (e) { el.msg.textContent = "Switch refused: " + e.message; return; }
      el.btns.querySelectorAll("button").forEach(b => b.disabled = true);
      lost = `Lost contact with the telescope (expected unless this ${device} is on "${p.ssid}"). ` +
             `On that network, open ${url}. If it never comes up, the telescope returns to ${back} within about a minute.`;
      el.msg.textContent = `Switching to "${p.ssid}"…`;
      watchUntil = Date.now() + 120000;
      timer = setTimeout(poll, 2000);
    }
    poll();
  }

  // ---- Tracking panel (roboscope.mount.guide) ----
  /* Wire the Tracking panel inside `box`:
       buttons data-guide = "calibrate" | "closed" (Track) | "open" (calibrated rates) |
         "sky" (open loop on the sky model) | "reacquire" (the lock's target) |
         "find" (the target named in the data-find input) | "spiral" | "stop";
       inputs data-spiral = "step" | "speed" | "radius" (the spiral search; with a name in
         the data-find input it runs in sky coordinates, following that target);
     a <dl> `rows` for the state (calibration, lock with its age, travel and staleness,
     feed-forward source, open-loop drift, re-acquire result) and `onError(text)` for
     refusals. Polls GET /api/guide every second while `box` is visible; returns {poll}.
     Calibrate, Re-acquire, Find and the spiral ask first. Stop ends any of them (so does
     the pad's ■). Sets RS.guideHolding while closed loop holds, so the pad nudges the
     hold point (POST /api/guide/nudge) instead of driving the motor. */
  function guidePanel(box, rows, onError) {
    const sid = v => (v >= 0 ? "+" : "") + v.toFixed(2) + "×";
    function show(g) {
      // Pad nudges go to the hold point while closed loop holds (RS.makeJog reads this).
      RS.guideHolding = g.state === "tracking" && g.phase === "holding" && (g.tracking || {}).mode === "closed";
      const r = {state: g.state + (g.phase ? ` (${g.phase})` : "")};
      if (g.message) r.note = g.message;
      const c = g.calibration;
      if (c) {
        r.calibration = `${c.scale_arcsec_px.toFixed(3)}″/px, roll ${c.roll_deg.toFixed(1)}°, ` +
          `${Math.round(c.age_s / 60)} min ago`;
        r["sidereal rate"] = `az ${sid(c.rates_sidereal.az)}, alt ${sid(c.rates_sidereal.alt)}`;
        r.checks = `axes ${c.axis_angle_deg.toFixed(0)}° apart` +
          (c.alt_estimate_deg != null ? `, alt≈${c.alt_estimate_deg.toFixed(0)}°` : "") +
          (c.dec_estimate_deg != null ? `, dec≈±${c.dec_estimate_deg.toFixed(0)}°` : "");
      } else r.calibration = "none yet: centre the target, then Calibrate";
      const t = g.tracking || {};
      if (t.error_arcsec != null) r.error = `${t.error_arcsec}″ (rms ${t.rms_arcsec}″)`;
      if (t.rates_dps && c) r["rates now"] = `az ${sid(t.rates_dps.az * 3600 / 15.041)}, alt ${sid(t.rates_dps.alt * 3600 / 15.041)}`;
      for (const n of t.notes || []) r["⚠"] = n;
      list(rows, r);
      if (g.lock) r.lock = `${g.lock.target}, ${Math.round(g.lock.age_s / 60)} min ago, ` +
        `${g.lock.path_deg}° of travel since` + (g.lock.same_zero ? "" : ", encoders re-zeroed") +
        (g.lock.stale ? " (stale: re-acquire searches wider)" : "");
      if (t.feed_forward) r["feed-forward"] = t.feed_forward;
      if (t.drift_px_s) r["open-loop drift"] = `${t.drift_px_s[0]}, ${t.drift_px_s[1]} px/s (offset ${t.offset_px} px, ${t.elapsed_s} s)`;
      if (t.found_by) r["re-acquired"] = `by ${t.found_by} at ${t.found_at}`;
      const busy = ["calibrating", "tracking", "searching", "reacquiring"].includes(g.state);
      for (const b of box.querySelectorAll("[data-guide]")) {
        const k = b.dataset.guide;
        const need = {closed: !!c, open: !!c, sky: g.sky, reacquire: g.sky && !!c && !!g.lock,
                      find: g.sky && !!c && !!g.lock};
        b.disabled = k === "stop" ? !busy : busy || (k in need && !need[k]);
      }
    }
    async function poll() {
      if (box.hidden) return;
      try { show(await (await fetch("/api/guide")).json()); }
      catch (e) { list(rows, {state: "status: " + e}); }
    }
    const actions = {
      calibrate: () => confirm("Calibrate on the target? It should be near the centre. " +
        "Each axis takes up its slack, then moves ~0.05° in +; takes ~15–30 s.") &&
        post("/api/guide/calibrate"),
      closed: () => post("/api/guide/track", {mode: "closed"}),
      open: () => post("/api/guide/track", {mode: "open"}),
      sky: () => post("/api/guide/track", {mode: "sky"}),
      reacquire: () => confirm("Re-acquire the target? Goes to where the sky model says it " +
        "is now (from the last lock), searches around it, then tracks. Press ■ to stop.") &&
        post("/api/guide/reacquire"),
      find: () => {
        const el = box.querySelector("[data-find]"); const name = el ? el.value.trim() : "";
        return name && confirm(`Find ${name}? Steer within a few degrees of it first (gotos stay ` +
          "inside the ±10° window). Goes to where the sky model says it is (from the last lock), " +
          "searches, then tracks. Press ■ to stop.") && post("/api/guide/reacquire", {target: name});
      },
      spiral: () => {
        const v = k => { const el = box.querySelector(`[data-spiral="${k}"]`); return el ? Number(el.value) : undefined; };
        const fe = box.querySelector("[data-find]"), tgt = fe ? fe.value.trim() : "";
        const p = {step_deg: v("step") ?? 1, speed_dps: v("speed") ?? 0.15, max_radius_deg: v("radius") ?? 4,
                   target: tgt || undefined};
        return confirm(`Spiral search around here: steps of ${p.step_deg}° at ${p.speed_dps}°/s, ` +
          `out to ${p.max_radius_deg}°` + (tgt ? `, following ${tgt}'s motion across the sky` : "") +
          ". Watch the view and press ■ (or Space) when the target appears.") &&
          post("/api/guide/spiral", p);
      },
      stop: () => post("/api/guide/stop"),
    };
    for (const b of box.querySelectorAll("[data-guide]")) {
      b.addEventListener("click", async () => {
        try { const g = await actions[b.dataset.guide](); if (g) { show(g); onError(""); } }
        catch (e) { onError("tracking: " + e.message); }
      });
    }
    setInterval(poll, 1000);
    return {poll};
  }

  // ---- Messages box ----
  /* Show `box` only while one of the `lines` elements has text (each writer just sets
     its own line). */
  function watchMessages(box, lines) {
    const update = () => { box.hidden = lines.every(l => !l.textContent); };
    new MutationObserver(update).observe(box, {childList: true, characterData: true, subtree: true});
    update();
  }

  return {$, fmt, list, post, logError, BASE_FLIP, initPrefs, runStream, drawFrame, makeJog,
          mountState, IMU_BUMP_DPS, imuTracker, imuRows, networkPanel, guidePanel, watchMessages};
})();
