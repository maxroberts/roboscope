# roboscope

Python control software for a Meade StarNavigator NG alt-az telescope. The AudioStar
handbox is replaced by our own Arduino Uno motor controller on the base's HBX motor bus
(`firmware/mount_controller`, driven by `roboscope.mount.controller`). The older LX200
path through the handbox (`roboscope.mount.driver`) is kept for diagnostics. The goal
is closed-loop pointing and tracking via camera plate solving. It runs on a Raspberry Pi
3B+ at the telescope (the hub), used from a browser at http://roboscope.local/ on home
Wi-Fi or the user's phone hotspot. The staged plan is in `documentation/PLAN.md`;
experimental results are in `documentation/hardware_findings.md`.

## Hardware
- Mount: StarNavigator NG 102 (102 mm refractor, 660 mm f/6.5), AudioStar handbox.
- Main camera: the user's existing Pi Zero W + Pi camera rig at the focuser (~0.3° field).
  Reached as `max@roboscopeCam.local` with SSH keys only; Pi OS Lite Trixie, OV5647,
  `rpicam-*` tools. Its config lives in `hardware/camera_pi/` and is applied with
  `scripts/deploy_camera_pi.sh`. Change config there, never only on the Pi. sudo
  needs the user's password; never write it into a file. Also reachable over a USB
  gadget link (cable in the Zero's "USB" port; Pi 10.12.194.1, host 10.12.194.2);
  deploy over Wi-Fi by IP (fixed at 192.168.0.223 by provision.sh, whatever the board),
  since provisioning can drop the USB link. The link used to come
  up one-way after cold power-ups; that's fixed by opening `usb0` the moment `g_ether`
  loads (udev rule 87; hardware_findings.md, 2026-11-26). `roboscope-usb-watchdog` on
  the Zero stays as a safety net.
- Motor control: Arduino Uno on the HBX port (firmware/mount_controller), USB to the
  host; the handbox is no longer used. Wiring: documentation/wiring_hbx_uno.md.
- Tube IMU: Pololu MinIMU-9 v3 on the camera Zero's I2C (wiring:
  documentation/wiring_imu_zero.md).
- Host computer: Pi 3B+ `max@roboscope.local` (192.168.0.197, fixed by provision.sh), Pi OS Lite 64-bit
  Trixie, SSH keys only. Config in `hardware/host_pi/`, applied (with the code sync) by
  `scripts/deploy_host_pi.sh`. Uno at `/dev/ttyACM0`, camera Zero at 10.12.194.1 over
  USB. Time: chrony on the 3B+ (pool via its Wi-Fi) serves the Zero over USB; the
  Zero's timesyncd asks 10.12.194.2 first; fake-hwclock on the 3B+ (no RTC).
  Wi-Fi: home 192.168.0.197, phone hotspot 172.20.10.14 (preferred when present;
  hardware/host_pi/README.md). When it's on the hotspot this Mac can't reach it
  directly; go through the Zero, which stays on home Wi-Fi: `ssh -o
  HostKeyAlias=192.168.0.197 -J max@192.168.0.223 max@10.12.194.2`, or switch it home
  with POST /api/network/switch sent from the Zero to 10.12.194.2:47623.
  Power was marginal: the bench supply was raised from 5.25 V to 5.5 V on 2026-11-27,
  with no under-voltage events since (checked 2026-11-30). Battery power through an
  LM2596 12 V→5 V module (2026-12-04): fine in normal use at 5.5 V, but under-voltage
  under full 3B+ CPU load on the long cable; retest with short cables (PLAN §6 item 5).
  Still check `vcgencmd get_throttled` during Uno or mount work. Planned solver camera: Pi HQ + 16–25 mm lens.
- Serial link that works: the FTDI FT232R cable (`/dev/cu.usbserial-A9IDYQVP`) into the
  AudioStar's own RS-232 jack. AudioStar firmware A4S2 (Sep 21 2018). 800/800 queries
  OK, ~60 ms per query (2026-11-24). The second cable (PL2303) is untested on the
  handbox jack. The base's AUX port does not answer LX200; the interpreter is in the
  handbox.
- Focus is manual.

## Commands
- `uv sync --dev`: install
- `uv run python scripts/fetch_sky_data.py`: download DE421 + HYG into data/sky (needed
  by the sky tests and module; the CDS Hipparcos server was blocked/404 on
  2026-11-25, so the catalog comes from HYG on GitHub)
- `uv run python scripts/sky_now.py --lat .. --lon .. [--local "YYYY-MM-DD HH:MM" --tz ..]`:
  what's up and suggested alignment stars (moves nothing)
- `uv run pytest`: tests
- `scripts/deploy_camera_pi.sh [host]`: push `hardware/camera_pi/` config and the camera
  server (`src/roboscope/camera`) to the camera Pi and run its idempotent
  `provision.sh` (sudo password prompt). Redeploy after any change to
  `src/roboscope/camera`, and also push the code to the 3B+ (`deploy_host_pi.sh
  --code-only`), whose camera hub runs the same package.
- `scripts/deploy_host_pi.sh [--code-only] [host] [camera_host]`: provision the 3B+
  from `hardware/host_pi/` (sudo password prompt), link it to the Zero, sync the repo
  to `~/roboscope` there and `uv sync`. `--code-only` syncs code only.
- `scripts/add_wifi_host_pi.sh [host]`: add a Wi-Fi network (the user's phone hotspot)
  to the 3B+ as `hotspot-<SSID>`, fixed address 172.20.10.14 (iPhone hotspot range),
  priority over home. On the hotspot the 3B+ is at 172.20.10.14. Asks for SSID, Wi-Fi and
  sudo passwords (or three stdin lines); none go in the repo. provision.sh leaves
  `hotspot-*` profiles alone (it pins only home Wi-Fi to 192.168.0.197).
- `scripts/flat_field_run.sh [host_pi] [camera_host]` then `uv run python
  scripts/flat_field_fit.py data/flat_field_<date>`: re-measure the camera's fixed
  colour shading (moves the mount up to ±0.3° az / ±0.2° alt through the hub, guarded
  to 0.5°; stops the Zero's camera server for a few minutes) and rewrite
  `src/roboscope/camera/lens_shading_ng102.json`; then redeploy the camera Pi.
- `scripts/upgrade_pis.sh [host_pi] [camera_host]`: OS upgrade on both Pis (no password:
  a sudoers rule allows `/usr/local/sbin/roboscope-os-upgrade` only; the Zero via the
  3B+). The telescope interface's Upgrade OS button does the same in the background. Automatic upgrades are off on both
  (user's choice, 2026-11-29); logins and the telescope interface warn after 30 days.
- The telescope interface is served by the 3B+'s hub itself at **http://roboscope.local/**
  (port 80 redirected to 47623; home also http://192.168.0.197/, phone hotspot
  http://172.20.10.14/), from a laptop or phone on the same network, no tunnel. Give
  the user that URL. No login (user's choice, 2026-12-04). Phones are sent to the
  phone layout /m (static/mobile.html); both pages share static/common.js, so change
  shared behaviour (stream, steering safety, IMU, network) there. Its Network panel switches
  the 3B+ between home Wi-Fi and the phone hotspot (`camera/network.py`, root helper
  `roboscope-wifi`; it returns to the previous network if the new one fails).
- `scripts/camera_view_via_host.sh [--private] [--no-browser] [host_pi]`: the SSH route
  (older; for networks the Mac reaches only by SSH): the telescope interface through an SSH tunnel to the camera hub on the 3B+, with plain ssh (no repo
  needed). By default the tunnel is open to the LAN (user's choice), and the script
  prints and opens the LAN URL, http://<this machine's IP>:47623/ (`/imu` for the tube
  IMU), e.g. http://192.168.0.50:47623/. When a tunnel URL is needed, give that one,
  not 127.0.0.1: the user browses from another machine and remote desktop, and
  loopback URLs confused which machine was meant (2026-12-01). Anyone on the LAN can change camera settings and
  steer the mount while it runs. `--private` = loopback only.
- `uv run python scripts/camera_view.py [--synthetic] [--private]`: the SSH route with the
  repo (and `--synthetic`, the whole UI against simulated hardware): the telescope
  interface in the browser, via an SSH tunnel to the camera hub on the 3B+ (`--host
  roboscopeCam.local` for the Zero's own server). Shared on the LAN and opened at the
  LAN URL by default, like camera_view_via_host.sh; `--private` = loopback only. Camera architecture: the Zero
  (`roboscope-camera` system service) serves the 3B+ only, over USB: by default a
  hardware-encoded colour JPEG stream at 30 fps ("fast" view), and raw frames for
  locate or the "raw" view; the 3B+'s hub (`systemctl --user` service
  `roboscope-camera`) passes the stream through (or renders the raw view), locates
  and serves. With `--mount /dev/ttyACM0` (in its unit) the page's Mount panel
  steers the mount (`roboscope.mount.jog`) and the hub runs scripted gotos
  (POST /api/mount/goto, `mount/goto.py`; `align.HubMount` for alignment), kept
  within ±10° (mount.test_motion_limit_deg) of where the page last steered, with
  firmware limits. Its Tracking panel (`mount/guide.py`, /api/guide*): calibration
  (mainly the camera's image directions now), closed-loop tracking with sky-model
  feed-forward (one direction per axis, never stopped; pad nudges move the hold
  point), open loop on the sky model, re-acquire/find from a lock, and spiral search
  (in sky coordinates with a target). The sky model needs `data/site.json` on the hub
  (git-ignored; never put the site in tracked files). Logs, locks and calibrations go
  to data/guide/ on the Pi (not synced by deploys). Camera settings persist in
  ~/.local/state/roboscope/camera_settings.json on each Pi. The tube IMU (MinIMU-9 v3 on the Zero's I2C, `camera/imu.py`) is
  sampled by the Zero's server, forwarded by the hub, and plotted at `/imu`. The hub then holds the Uno's port, so
  `systemctl --user stop roboscope-camera` on the 3B+ before scripts that open the Uno
  (mc_bench_test.py etc.). For that supervised tool only, the user lifted the soft
  limits (both axes) and chose no Sun check (2026-11-26); unattended tests keep both rules.
- `roboscope.camera` also runs on the Pi as `roboscope_camera`: relative imports only,
  numpy + stdlib only. Keep numpy work integer-typed there (ARMv6 is slow).
- `uv run python scripts/probe_mount.py --port <dev> [--repeat N] [-v]`: read-only
  hardware probe and cable test (`-v` logs raw serial bytes).
- `uv run python scripts/mc_bench_test.py --port /dev/cu.usbmodem113301`: hardware
  bench test of the motor controller (moves both axes; Az within ±3°).
- `.venv/bin/python scripts/mc_speed_test.py [--axes ..] [--speeds ..] [--repeat N]` on
  the 3B+ (hub stopped first; it refuses otherwise): moves both axes through a speed
  ladder up to the cap and reports speed held, run-on and events (legs ≤ 5°, limits
  ±9.5°; log in data/ on the Pi). Use it for the high-speed watch list.
- Upload firmware: `arduino-cli upload --fqbn arduino:avr:uno -p <port> firmware/<sketch>`
  with the Uno on this machine; with it on the 3B+ (normal now),
  `scripts/upload_firmware_host_pi.sh` (compiles here, avrdude there, stops and
  restarts the hub around it). This is safe with the mount on (pull-ups). Opening the port resets the Uno: positions
  re-zero and default limits return. An upload may leave the motor boards out of bus
  sync for ~5 s until auto-recovery, so call `wait_healthy()`. Never re-enable the boot
  resync: it caused the wedges (hardware_findings.md, 2026-11-25).
- Notebooks in `notebooks/` (numbered, `01_...`) for hardware experiments.

## Calibration
- Measured instrument properties live in `config/hardware_calibration.json` (via
  `roboscope.calibration`), each with sigma/date/method. Record new calibration
  measurements there (and the experiment in hardware_findings.md). Don't hard-code
  them elsewhere.
- Measured so far on the sky (2026-12-04): plate scale 0.457″/px. Counts per degree
  stay at the 2026-11-24 readings (3,085 / 4,230): encoder-vs-sky rate ratios are
  confounded by base tilt and periodic error, so only a pointing-model fit refines
  them. The tube IMU is uncalibrated (|a| reads 1.08 g); don't trust its angles to
  better than several percent until test T0.2.
- First-night report: documentation/first_night_2026-12-04.md. Follow-on tests
  (drive lag, timing, magnetometer azimuth, engagement): documentation/
  test_plan_drive_lag.md. Alignment proposal: documentation/alignment_design.md.

## Conventions
- Don't put the user's own location (ZIP, coordinates) in code, tests or docs; use
  generic sites. The real site lives only in `data/site.json` (git-ignored), here and
  on the hub.
- Angles in degrees, RA in hours, longitude east-positive, UTC offset ISO sign. Meade's
  opposite conventions are converted only in `mount/protocol.py`.
- When hardware behavior differs from the simulator, update `mount/sim.py` so the
  tests keep matching reality.

## Reference material
- Protocol: `documentation/TelescopeProtocol_2010-10.pdf` (newer) and
  `documentation/LX200CommandSet.pdf`. AudioStar = "Autostar" column; Autostar II-only
  commands (e.g. `:RA`, `:RE`, `:hI`) are not expected to work.
- Mount manual: `../StarNavigator-NG_InstructionManualV001a.pdf`
- Earlier code: `../Telescope Control/telescope.py` (old serial wrapper, partly broken)
- Old captures: `../Telescope Pictures/`

## Hardware safety
- Any command that moves the mount needs the user's go-ahead unless they've said the
  scope is set up and clear. Always know how to stop it: `:Q#` via the handbox, or
  Stop (`0x05`) via the Arduino. Every Arduino motion command stops itself. Cutting the
  mount's power is the last resort.
- Never point at or near the Sun. Software must enforce a Sun exclusion zone.
- Current setup (2026-11-27): the tube and camera are mounted and wires are attached.
  Test motions (anything we script, on either axis) stay within 10° of their start;
  enforce it with the firmware soft limits (`set_limits_deg`) as well as the move
  sizes. The user steering from the telescope interface is exempt (limits lifted there by
  their choice). This replaces the earlier ±45° azimuth rule. Size moves with the
  measured counts/° (Az ≈ 3,085, Alt ≈ 4,230; see hardware_findings.md) plus margin,
  never with an unverified ratio. A borrowed figure
  once sent azimuth to 48°.
- Speed cap is 12,000 counts/s (Az 3.9, Alt 2.8 °/s) since 2026-11-27, at the user's
  choice, with a standing request to watch for issues at high speed (garbage or link
  drops while moving, sagging speed, long coast, brownouts, snags). The watch list is
  in documentation/mount_speed_limits.md. Report anything seen. Never raise
  `MAX_DELTA` to go faster.
- Don't send bytes to a port until it's confirmed what is on the other end. The base's
  AUX port is a Meade accessory port, not the handbox's RS-232 port. Community sources
  (weasner.com, R. Seymour) describe it as a 4-pin modified I2C bus with battery power
  on one pin, and warn that RS-232 levels can damage it. Don't send serial data into it.
- Don't probe HBX pins while the mount is powered, and don't run motion tests on a
  sagging battery (a brownout made the Az board report garbage "motion", 2026-11-24).
  Encoder LED calibration (`CAL`) is required after every mount power-up.
- Don't power the base with its HBX port empty. The bus floats, and the mount moved on
  its own on wall power (2026-11-24). Attach the handbox (or our controller, with
  pull-ups) first.
- Project direction (2026-11-24): all pointing and tracking logic is ours. The AudioStar
  is used only as a dumb motor bridge (move/stop/azimuth readback) until our own
  controller replaces it (documentation/hardware_plan_motor_controller.md). Never use
  its alignment, goto or tracking.
