# roboscope

Self-calibrating, camera-guided control for a Meade StarNavigator NG telescope, whose
AudioStar handbox is replaced by our own Arduino motor controller. The goal is to go from "it's 19:32 on this date in this ZIP code, align
yourself, point at Saturn" to a centered, tracked target, using plate solving to correct
the mount's backlash, slip and alignment errors.

**Status (2026-12-06):** Stage 2 under way: the first night on the sky (2026-12-04) is
done. Report: [documentation/first_night_2026-12-04.md](documentation/first_night_2026-12-04.md).
- **Verified on hardware:**
  - Mount: both axes are driven by our own Arduino-based motor controller (no
    handbox), with regulated speed up to 3.9°/s, encoder positions and firmware safety
    limits.
  - Camera: at prime focus, 0.457″/px (measured from Saturn's drift). The Zero
    captures; the host Pi (3B+) serves a 30 fps colour live view, raw frames and
    centroids.
  - Telescope interface: steering, gotos, the Tracking panel and OS upgrades.
  - On the sky (Saturn, Sirius): closed-loop tracking to ~6 px RMS (~2.7″, a windy
    night); open loop on the sky model's rates for 5 min at ~1.1″/s; re-finding a target
    from a lock + the sky model by goto, spiral search and lock-on.
- **Simulation only:** star alignment with the pointing model (`AlignmentSession`,
  `HubMount`); one-target offsets were not enough over a 120° slew.
- **Main open question:** the tube lags the motors in short moves (wind-up and stiction
  suspected), which spoils short-move calibration and dead reckoning
  ([test plan](documentation/test_plan_drive_lag.md)).

**TODO (high level; details in the linked documents):**
- **Reviews and decisions (the user)**
  - The alignment design, [alignment_design.md](documentation/alignment_design.md):
    above all whether alignment and goto slews may go beyond today's ±10° travel
    window; also the number of stars, the first star's seed, and the hold time.
  - The drive test plan, [test_plan_drive_lag.md](documentation/test_plan_drive_lag.md):
    order and scope before the daytime tests start.
  - The first-night report,
    [first_night_2026-12-04.md](documentation/first_night_2026-12-04.md): its
    conclusions, especially the motor-to-tube lag (§4.1) and the corrections (§5).
- **Hardware and instruments** (daytime, with the user at the scope)
  - Calibrate the tube IMU (six orientations) and validate its angles: test T0 in the
    test plan. Then the magnetometer (M1).
  - Characterise the motor-to-tube lag: step response, speed, reversals, load (lock,
    balance, altitude), azimuth, supply voltage (T1–T6).
  - Engagement policy tests (T7a–d), now that the software is built.
  - Timing: measure the timestamp budget (T0.5); run chrony on the Zero; later a GPS
    pulse-per-second (PPS) reference.
  - Azimuth check from the magnetometer fused with encoder and gyro dead reckoning
    (M0–M5).
  - Balance the tube with its new load; decide on a deliberate altitude preload.
  - Measure the azimuth drive's periodic error (±6% of the rate, ~13 min, seen on
    Saturn).
  - Retest battery power with the short cables ([PLAN.md](documentation/PLAN.md) §6,
    item 5).
  - Add a GPS module for site and time (with its PPS output for timing); it also covers
    the real-time clock (§6, item 6).
  - Take the camera Zero off Wi-Fi (§6, item 7).
- **Software, built 2026-12-06 and tested in simulation; to test on the sky**
  - Engagement policy: gotos end in the tracking direction; pad nudges move the
    closed-loop hold point; closed loop never stops a one-way axis; open loop on the sky
    model never stops an axis and reverses once at a sign change.
  - Spiral search in sky coordinates (slower: 0.15°/s by default); stale locks (over 5°
    of travel or 30 min) get a wider search.
  - Calibration supplies the image directions; with the sky model, scale and rates come
    from the measured plate scale and the sky. The "last move must be +" check is gone.
  - Robustness: mount poll timeout 0.4 s (under the firmware's 1 s watchdog), logged
    poll failures; camera settings survive hub restarts; a 3× larger integral limit.
  - Counts per degree restored to 3,085 / 4,230.
- **Software, still to do**
  - Alignment on the hardware (after the design review).
  - Firmware: timestamp each axis's encoder poll (timing, T0.5).
  - One source of locates (scripts and the guide competed on 2026-12-04).
- **On the sky:** a calm-night repeat, to separate wind from seeing in the ~3 px noise
  floor; a 30-minute closed-loop run for the periodic error; the engagement and
  re-acquire changes above.
- **Just for fun:** a startup chime in the spirit of the ETX handset, through a small
  speaker.

See also [documentation/PLAN.md](documentation/PLAN.md) and
[documentation/hardware_findings.md](documentation/hardware_findings.md).

## Prerequisites
- [uv](https://docs.astral.sh/uv/) (installs Python 3.12 for you)
- For hardware work: the host Pi (3B+) with the Uno motor controller and the camera Zero
  on its USB ports (`hardware/host_pi/`, `hardware/camera_pi/`), and an SSH key on the
  3B+.
- Only for the older handbox diagnostics: a USB-serial adapter and an RJ10↔DB9 cable to
  the AudioStar's RS-232 port (wiring:
  [documentation/IMG_3502.gif](documentation/IMG_3502.gif)).

## Setup
```sh
uv sync --dev
uv run python scripts/fetch_sky_data.py   # ephemeris + star catalog into data/sky (~50 MB, once)
uv run pytest
```

## Usage
The everyday path is the camera hub on the 3B+ (live view, mount steering, gotos); see
below. The handbox scripts here are diagnostics from before the handbox was replaced.

Read-only handbox probe. It never moves the scope, but may switch the handbox to
high-precision display:
```sh
uv run python scripts/probe_mount.py --list                      # find the cable's port
uv run python scripts/probe_mount.py --port /dev/tty.usbserial-XXXX
uv run python scripts/probe_mount.py --port ... --repeat 500     # cable reliability test
```

From Python:
```python
from roboscope.mount import Mount
with Mount.connect("/dev/tty.usbserial-XXXX") as m:
    print(m.info(), m.radec(), m.altaz())
```

The telescope interface (camera live view and settings, mount steering and gotos, Wi-Fi
switching, Pi status and OS upgrades) is served by the camera hub on the host Pi (3B+),
which gets frames from the camera Zero over USB. Open **http://roboscope.local/** from a
laptop or phone on the same network as the 3B+: home Wi-Fi (also http://192.168.0.197/)
or the phone hotspot (also http://172.20.10.14/). Phones get the phone layout `/m`
("full page" switches back); the tube IMU's plots are at `/imu`. The Mount panel steers
the telescope: hold ▲▼◀▶ (or the arrow keys) to move, release to stop. The Tracking
panel holds a target in view: centre it, Calibrate (~15–30 s, each axis moves ~0.05°),
then Track; while it holds, the pad moves the hold point instead of the motor; ■ stops.
With the site in `data/site.json` on the hub it also tracks open loop on the sky
model, re-acquires the last locked target, finds another by name (after you steer
within a few degrees), and spiral-searches in sky coordinates. Camera settings persist
across hub restarts. The Network
panel moves the 3B+ between home Wi-Fi and the hotspot. There is no login: anyone on
that network can use the page and steer the mount (the user's choice, 2026-12-04).

The older SSH route still works, for networks where the Mac reaches the 3B+ only by SSH:
the two scripts below forward the hub to this machine, shared on the LAN by default at
this machine's address (e.g. http://192.168.0.50:47623/; `--private` keeps it on
http://127.0.0.1:47623/). `--synthetic` runs the whole interface locally against a
simulated camera, mount, IMU and network, for trying the UI without the Pis.
```sh
uv run python scripts/camera_view.py            # SSH route: opens http://<this machine's LAN IP>:47623/
uv run python scripts/camera_view.py --synthetic  # simulated camera, mount, IMU and network, no Pi needed
scripts/camera_view_via_host.sh                  # same, plain ssh, shared: opens http://<this machine's LAN IP>:47623/
scripts/deploy_camera_pi.sh <Zero IP>            # push Zero config + camera server
scripts/deploy_host_pi.sh --code-only <3B+ IP>   # push code to the 3B+, restart the hub
scripts/upgrade_pis.sh <3B+ IP>                  # OS upgrade on both Pis (or the page's Upgrade OS button)
scripts/add_wifi_host_pi.sh <3B+ IP>             # add a phone hotspot to the 3B+, preferred over home Wi-Fi
```

### Sudo on the Pis
Both Pis use SSH keys only, and their sudo password (the same on both) is never stored in
the repo or in any file. It is needed in two ways:
- **Provisioning** (`deploy_camera_pi.sh`, `deploy_host_pi.sh` without `--code-only`,
  `flat_field_run.sh`, `add_wifi_host_pi.sh`): each asks for the password once at a terminal, or reads it from
  stdin when not run from one, and passes it to `sudo -S` over SSH.
- **OS upgrades need no password.** Provisioning installs `/usr/local/sbin/roboscope-os-upgrade`
  and a sudoers rule (`/etc/sudoers.d/roboscope-os-upgrade`) that lets the login user run
  that one command as root without a password. The telescope interface's Upgrade OS button and
  `upgrade_pis.sh` both use it. Anyone who can open the telescope interface can therefore start
  an upgrade, but run nothing else as root.

To let scripts (and Claude Code) run provisioning without typing the password each time,
keep it in the macOS Keychain and pipe it in:
```sh
security add-generic-password -a max -s roboscope-pi-sudo -w     # once; prompts for it
security find-generic-password -s roboscope-pi-sudo -w | scripts/deploy_host_pi.sh <3B+ IP>
```
Claude Code may read that item only through an allow rule you add yourself, e.g.
`Bash(security find-generic-password -s roboscope-pi-sudo -w)` in
`.claude/settings.local.json` (git-ignored). It never prints the password or writes it to
a file. Removing the Keychain item (`security delete-generic-password -s
roboscope-pi-sudo`) or the rule takes that access away.

From Python:
```python
from roboscope.camera import connect
with connect() as cam:                     # the hub: direct on the 3B+, else SSH tunnel
    cam.set(exposure_ms=50, gain=4)
    print(cam.find_star())                 # centroid in full-sensor px, SNR, ...
    print(cam.mount()["degrees"])          # mount degrees from the controller's zero
    cam.mount_goto(1.0, 0.5)               # moves the mount (needs --mount on the hub)
```
`mount_goto` moves the telescope. Gotos stay within ±10° of where the telescope interface last
steered, and the page's Stop cancels them.

## Codebase architecture
- `src/roboscope/mount/`: moves the mount. The main path is our Uno controller
  (`controller.py`, `jog.py`, `goto.py`, below). The older AudioStar handbox path
  (LX200 protocol, 9600 8N1) is kept for diagnostics, in layers from bottom to top:
  - `protocol.py`: pure string formatting/parsing. Converts Meade's west-positive
    longitude and inverted UTC offset to standard conventions.
  - `transport.py`: serial I/O with locking, timeouts, stale-input flushing, and raw
    traffic logging.
  - `driver.py`: the typed `Mount` API (position, goto, sync, manual motion, pulse
    guide, site/time).
  - `sim.py`: a protocol-level simulated handbox for tests.

  - `controller.py`: **the main path now.** `MotorController` drives our own motor
    controller (an Arduino Uno running `firmware/mount_controller`) over USB serial:
    - per-axis speed in °/s, encoder positions, soft limits, LED calibration;
    - a keepalive for the firmware watchdog;
    - encoder-feedback `move_by`;
    - `SimulatedController` for tests.
  - `jog.py`: `MountJog`, the hub's mount service (`--mount /dev/ttyACM0`):
    hold-to-move steering for the telescope interface, and scripted gotos. The page sends jog heartbeats while a button is held; an
    axis without one for 0.6 s is stopped. Speed in °/s (default 1, capped at the
    firmware's 12000 counts/s: Az 3.89, Alt 2.84 °/s; raised from 1300 to 6500 on
    2026-11-26 and to 12000 on 2026-11-27, see `documentation/mount_speed_limits.md`).
    The presets are the AudioStar handbox's speeds 1–8 (NG manual). For this supervised tool the
    user lifted both soft limits and chose no Sun check (2026-11-26).
    Gotos (`POST /api/mount/goto`, mount degrees, optional per-axis approach direction)
    follow the rules for scripted motion instead:
    - they stay within ±10° (`mount.test_motion_limit_deg`) of an anchor, the position
      where the page last steered, enforced in software and by firmware soft limits
      during the move;
    - any jog, Stop or calibrate cancels them;
    - the hub doesn't know where the sky is, so the Sun check is the caller's
      (`AlignmentSession` does it).

    Scripted rates (`track_*`, used by `guide.py`) run in the same window; a held
    button overrides its axis and returns it to the rate on release; ■ ends them.
    The position poll waits at most 0.4 s for a reply (under the firmware's 1 s
    watchdog) and logs failures.
  - `goto.py`: `run_goto`, the backlash-consistent goto:
    - slew to a pre-point 0.5° short of the target;
    - approach at 0.25°/s in a set direction per axis (+ by default; the guide passes
      the target's tracking direction), so gear slack is taken up the same way every
      time;
    - nudge at 0.05°/s to within 0.01°.

    On the hardware (2026-11-30): 2° gotos in 5–7 s, ending within 0.0075° by the
    encoders (true pointing still needs the camera).
  - `guide.py`: `Guide`, the hub's camera and sky-model targeting (`/api/guide*`, the
    page's Tracking panel), built on `MountJog`'s scripted rates and gotos and the hub's
    locate:
    - sky model (when `data/site.json` exists; git-ignored): planets and catalog stars'
      alt/az and rates; image model from the measured plate scale and the
      calibration's image directions;
    - calibration: drift with the motors stopped, then each axis (after a slack
      take-up) run alone; now mainly for the image directions;
    - tracking: closed loop on the centroid with sky-model feed-forward (PI through
      J⁻¹), each axis in one direction and never stopped; open loop on the sky model's
      rates; pad nudges move the hold point;
    - lock, re-acquire and find: a lock (encoder ↔ sky, kept across restarts) predicts
      any target's position; goto (ending in the tracking direction), sky-coordinate
      spiral with auto-detect, closed loop;
    - logs in `data/guide/` on the Pi (closed-loop steps, open-loop drift, rates
      achieved against the sky, re-acquires, lock and position records).
    Alignment on the hardware is designed but not built
    ([alignment_design.md](documentation/alignment_design.md)).
  - The handbox path (`driver.py`) is kept for reference and diagnostics. With it, the
    handbox does its own gotos and tracking, and roboscope only corrects it. Commands
    marked *unverified* in `driver.py` still need confirming on hardware.
- `src/roboscope/sky/`: where things are, from a site and time. Camera-agnostic.
  - `Site`: the observing site, from lat/lon or a ZIP code.
  - `Sky`: Skyfield + JPL DE421. Apparent alt/az with refraction for Sun, Moon, planets
    and J2000 directions; alt/az → J2000 (exact inverse); Sun-separation safety check.
  - `StarCatalog`: HYG v4.1 bright stars (V ≤ 6.5, ~8,900 stars, 358 named). Name
    lookup, visibility, stars near a pointing, and alignment-star selection. Picks
    stars that are bright, spread out and *isolated*, so a narrow in-tube camera seeing
    one star can identify it.
  - Data (not committed): `uv run python scripts/fetch_sky_data.py` downloads it into
    `data/sky/`. `scripts/sky_now.py` prints what's up and suggests alignment stars.
- `src/roboscope/align/`: relates mount encoder angles to true sky directions, for
  either camera.
  - `PointingModel`: standard alt-az terms (index offsets, base tilt, collimation,
    axis non-perpendicularity, scale, flex), fitted by weighted least squares, mapping
    both ways. Hardware terms can be saved and kept between sessions.
  - `CameraFrame`: pixel ↔ sky offsets for a tube-fixed camera.
  - `spiral_offsets`: search pattern.
  - `AlignmentSession`: visits isolated alignment stars nearest-first, spiral-searches,
    records observations and refits.
  - `HubMount`: the real mount for a session. Gotos and positions go through the hub
    (`CameraClient.mount_goto`); the star finder is `CameraClient.locate`.
  - Tested end-to-end in simulation (`tests/test_align.py`); not yet on hardware.
    Simulated accuracy is an upper bound, since real errors (backlash, unmodelled
    effects) will dominate.
- `src/roboscope/calibration.py` + **`config/hardware_calibration.json`** (committed):
  the measured properties of the instrument. Each value carries an uncertainty, date
  and method; unmeasured values are explicit nulls with a note on how to measure them.
  - Mount: counts/°, backlash, speed cap, travel limit.
  - Pointing-model hardware terms.
  - Camera frames.
  - IMU (placeholder: no calibration measured yet; the board is on the tube, reading).
  - `absorb_scale` folds a sky-fitted scale error into counts/°. Sessions load
    hardware terms from here and keep them fixed, so a nightly alignment only solves
    the setup (zero offsets, tilt).
- `roboscope.camera`: the narrow camera.
  - One server (`server.py`, HTTP API: `/api/locate`, `/api/settings`,
    `/api/frame.npy`, `/api/raw`, …, plus an MJPEG browser UI) runs in two roles:
    - **On the camera Zero** (`--source pi`): owns the camera (picamera2, manual
      exposure/gain). Default **fast view**: colour 640×480 JPEGs from the camera's
      hardware encoder, up to 30 fps, on `/stream`, with the sensor's fixed colour shading
      (green centre, magenta edges) corrected by tables measured through the telescope
      (`scripts/flat_field_run.sh` + `flat_field_fit.py`; "flat" and "stock" selectable
      on the page). **Raw view** (and on demand for
      locate): raw 10-bit Bayer, 2×2-summed linear frames on `/api/raw`. Its systemd unit filters traffic, so only the Zero itself and the
      3B+ over USB can connect.
    - **Tube IMU** (`imu.py`; Pololu MinIMU-9 v3 on the Zero's I2C): the Zero samples
      it at 20 Hz and serves `/api/imu`; the hub forwards it; the page `/imu`
      (`static/imu.html`, linked from the telescope interface) plots accelerometer, gyro and
      magnetometer, with elevation, roll, a rough heading and per-axis noise. Board
      frame, uncalibrated. A Zero without a camera still serves it (`NoCameraSource`) ([documentation/hardware_plan_imu.md](documentation/hardware_plan_imu.md)).
    - **On the host Pi** (`--source remote`, the *hub*): gets frames from the Zero
      over USB (`RemoteSource`): in the fast view it passes the Zero's JPEG stream
      through; in the raw view it fetches at the preview's size and rate
      (`preview_size`, with measured per-size fps limits) and renders the preview.
      Either way it finds the star
      (`starfind.py`, numpy only) and serves the UI on all its IPv4 addresses, port
      47623, with port 80 redirected to it (http://roboscope.local/; no login). With `--mount` it
      also serves `/api/mount*` for the page's Mount panel and for gotos
      (`mount/jog.py`, `mount/goto.py`), and `/api/guide*` for the Tracking panel
      (`mount/guide.py`), and holds the Uno's serial port while it runs. With `--network auto` the page's Network panel shows the 3B+'s Wi-Fi and
      switches between home and the phone hotspot (`network.py`; the switch runs in
      the root helper `roboscope-wifi`, which returns to the previous network if the
      new one doesn't come up within 30 s).
  - Clients use the hub:
    - browsers directly at http://roboscope.local/: the full page (`static/index.html`)
      and the phone page `/m` (`static/mobile.html`, where phones are sent), sharing
      `static/common.js` (stream, hold-to-move steering and its safety rules, IMU
      readout, Network and Tracking panels);
    - `CameraClient` (`client.py`), whose `locate()` is `AlignmentSession`'s star
      finder (`connect()`: direct on the 3B+, SSH tunnel to `roboscope.local`
      elsewhere);
    - the SSH route for browsers, `scripts/camera_view.py` /
      `camera_view_via_host.sh`, shared on the LAN by default (`--private` turns that
      off).
    No viewer depends on the Zero's slow Wi-Fi.
  - The same files deploy to the Pi as package `roboscope_camera`, so they use relative
    imports and need only numpy and the stdlib.
  - `SyntheticSource` simulates the camera for tests and for running the UI without
    the Pis. `tests/test_camera_remote.py` runs the Zero → hub chain in one process.
- Planned packages (see the plan):
  - `motion`: slip detection and cable-wrap limits (backlash-consistent gotos and
    camera-based tracking already exist, in `mount/goto.py` and `mount/guide.py`);
  - `solve`;
  - `safety`.

  The hub (camera and mount) runs on the 3B+ at the telescope. Alignment and scripts
  reach it from any machine through `roboscope.camera.connect()`.
- `tests/`: pytest suite, all without hardware:
  - the handbox protocol and driver;
  - the motor controller, steering and gotos against `SimulatedController`;
  - calibration and tracking against a simulated sky camera on it
    (`test_mount_guide.py`);
  - sky, alignment and calibration;
  - the camera server, hub chain and star finder (`SyntheticSource`);
  - the Pi maintenance scripts.
- `scripts/probe_mount.py`: read-only hardware probe and cable comparison.
- `scripts/motion_probe.py`: the first small, guarded motion tests through the handbox
  (LX200 rates and guide pulses, with the handbox's readback); from the handbox era,
  kept for diagnostics.
- `scripts/flat_field_run.sh` (moves the mount slightly; with `flat_field_move.py` on
  the 3B+ and `flat_field_capture.py` on the Zero) and `scripts/flat_field_fit.py`:
  measure the camera's fixed colour shading and write the fast view's correction
  tables (`src/roboscope/camera/lens_shading_ng102.json`).
- `scripts/camera_gain_probe.py`: runs on the camera Zero (server stopped); dark frames
  per gain show the sensor's gain is analogue only up to ~12× (digital above).
- `scripts/analyse_first_night.py`: the figures and numbers of
  [first_night_2026-12-04.md](documentation/first_night_2026-12-04.md) from the night's
  raw logs (matplotlib, a dev dependency).
- `scripts/make_night_video.py`: a timelapse of the first night's recorded camera stream
  with the interface's overlays redrawn from the logs (needs ffmpeg).
- `scripts/imu_static_check.py`: test T0.1/M0 of the
  [test plan](documentation/test_plan_drive_lag.md): accelerometer, gyro and
  magnetometer noise and stability with the IMU still, with a figure.
- `firmware/mount_controller/`: the Uno firmware that replaces the handbox. It is master
  of the NG motor bus, keeps encoder positions, and enforces safety itself (1 s
  watchdog, predictive soft limits, speed cap, calibration gate, stop and refuse on a
  silent motor board, Stop with retries on a motor driving uncommanded, rejection of
  implausible status replies). Uncommanded motion is reported by kind: a one-poll
  `glitch`, a real `uncommanded` alarm (CUT POWER only if every Stop retry failed), or
  a `bump` (motion with the motor off), with a `cleared` line giving each episode's
  counts and duration. The host's `move_by` and goto ignore those notes
  (`MotorController.stop_events`). It also auto-resyncs the motor boards if they lose bus sync, which happens
  occasionally after a firmware upload. Hosts should call
  `MotorController.wait_healthy()` before moving: usually instant, ~5 s after a
  recovery. Its command protocol
  is in the sketch header. Bench tests: `scripts/mc_bench_test.py` (safety features
  and slow moves) and `scripts/mc_speed_test.py` (a ladder of speeds up to the cap on
  each axis, both directions: speed held, run-on after STOP, events; legs ≤ 5°,
  limits ±9.5°; log in `data/mc_speed_*.log`). Upload it to the Uno on the 3B+ with
  `scripts/upload_firmware_host_pi.sh` (compiles here, avrdude there; stops the camera
  hub meanwhile, since the hub holds the Uno's port).
- `firmware/hbx_probe/`: diagnostic Uno sketch that drives the NG's motor boards directly
  over the HBX motor bus, with no handbox: handshake, motor type, status, and a
  time-capped `pulse` slew, encoder LED read/calibration, and regulated-speed `run`.
  `scripts/hbx_bridge.py`
  holds the Uno's port open so commands never reset it; `scripts/hbx_probe.py` is a
  standalone query script (mount off only); `scripts/hbx_large_move.py` made the large
  out-and-back moves that measured counts per degree (a person reads the angle at each
  pause).
  Wiring: `documentation/wiring_hbx_uno.md`.
- `hardware/camera_pi/`: the focuser camera's Pi Zero W (`roboscopeCam.local`, Pi OS
  Lite Trixie, OV5647). This folder is the source of truth for its setup: `rootfs/`
  config files plus `provision.sh`, pushed and applied by `scripts/deploy_camera_pi.sh`
  (key-only SSH, no automatic upgrades (the telescope interface's Upgrade OS button or `scripts/upgrade_pis.sh`
  upgrades both Pis, through a passwordless sudo rule for that one command
  (`rootfs/usr/local/sbin/roboscope-os-upgrade`); logins and the telescope interface say how long ago), Bluetooth off, a USB gadget link to the host (opened as
  soon as the gadget loads, which fixed a one-way link after cold power-ups, plus a watchdog),
  boot-time trims that took boot from ~3 min to ~1¼ min, and the camera server and its
  systemd unit, which runs `roboscope.camera` copied to /opt/roboscope). Its README covers
  rebuilding the card and the camera's verified state. `legacy_2019/` holds redacted
  copies of the old webcam setup.
- `hardware/host_pi/`: the Raspberry Pi 3B+ that will run roboscope at the telescope
  (`roboscope.local`, Pi OS Lite 64-bit Trixie). It holds the Uno by USB serial and the
  camera Zero by its USB link. As with the camera Pi, `rootfs/` config plus
  `provision.sh` are applied by `scripts/deploy_host_pi.sh`:
  - key-only SSH, no automatic upgrades (Upgrade OS button or `scripts/upgrade_pis.sh`), Bluetooth off and
    boot trims;
  - a static address on the camera link, and a fixed home Wi-Fi address (192.168.0.197);
    phone-hotspot profiles added by `scripts/add_wifi_host_pi.sh` get 172.20.10.14 and
    are preferred over home (hardware/host_pi/README.md);
  - time: chrony (synced over its Wi-Fi) serves the Zero over the USB link, and
    fake-hwclock keeps the last time across boots (no RTC); the Zero's timesyncd asks
    the 3B+ first (hardware/camera_pi), so both clocks are right away from home;
  - uv, and an SSH key authorized on the Zero;
  - the camera hub, a user service (`roboscope.camera.server --source remote`).

  The same script syncs the repo to `~/roboscope` on the Pi, runs `uv sync` and
  restarts the hub.
  Its power supply was marginal until it was raised to 5.5 V (see its README).
- `notebooks/`: numbered exploration notebooks for hardware bring-up and experiments.
- `documentation/`:
  - `PLAN.md`: the staged plan.
  - `telescope_interface.md`: every input and output of the telescope (ports, LX200
    commands, motor bus), with what's been verified.
  - `hardware_findings.md`: dated experimental results.
  - `mount_speed_limits.md`: how fast the mount can safely be driven (Meade's figures,
    EQMOD-ETX, our step-up test), and why `MAX_DELTA` makes ~12,000 counts/s the
    firmware's ceiling.
  - `pi_techniques.md`: Raspberry Pi techniques used here, with commands. They include
    USB power switching (`uhubctl`), power-supply checks (`get_throttled`), USB gadget
    networking, udev triggers and boot diagnostics.
  - `next_session_board_wedge.md`: the motor-board bus-sync ("wedge") investigation.
    Resolved: the boot-time resync was the cause.
  - `wiring_hbx_uno.md`: Uno ↔ HBX motor-bus wiring.
  - `wiring_imu_zero.md`: MinIMU-9 v3 ↔ camera Zero I2C wiring, with Pololu's board
    schematic (`minimu-9-v3-schematic-diagram.pdf`) and ST's datasheets for its two
    chips (`LSM303D-datasheet.pdf`, `L3GD20H-datasheet.pdf`).
  - `LM2596-datasheet.pdf`: TI's datasheet for the buck regulator on the Tekivi
    SJ-LED-DC-DC module considered for running the Pis from the 12 V battery
    (hardware_findings.md, 2026-12-04).
  - `camera_pi_state.md`: the camera Pi as found before its 2026-11-25 reinstall.
  - `hardware_plan_motor_controller.md`, `hardware_plan_alignment_camera.md`: hardware
    plans and shopping lists.
  - `hardware_plan_imu.md`: plan for the Pololu MinIMU-9 on the tube, wired to the
    camera Zero's I2C: absolute altitude, a rough magnetic azimuth and a motion check.
    The software and the `/imu` page are built, and the board has been read on hardware
    (2026-12-01); calibration is next.
  - Meade protocol PDFs and the cable wiring diagram.

Key external interfaces:
- the NG's HBX motor bus, driven by the Uno (`documentation/telescope_interface.md`,
  `documentation/wiring_hbx_uno.md`);
- the Uno firmware's line protocol over USB serial (header of
  `firmware/mount_controller/mount_controller.ino`);
- the hub's HTTP API (header of `src/roboscope/camera/server.py`).

The Meade LX200/Autostar serial protocol
(`documentation/TelescopeProtocol_2010-10.pdf`) matters only for the handbox
diagnostics. Earlier proof-of-concept code lives outside this repo in
`../Telescope Control/`.
