# Camera Pi: deployable configuration

The Pi Zero W + OV5647 camera at the focuser (hostname `roboscopeCam`, reached as
`roboscopeCam.local` over mDNS). This folder is the source of truth for its setup: a
freshly flashed card plus `scripts/deploy_camera_pi.sh` should reproduce it. Don't
edit config on the Pi directly; edit it here and redeploy.

## Contents

| Path | What it is |
|---|---|
| `provision.sh` | Runs on the Pi as root. Installs packages (incl. the camera stack from apt), copies `rootfs/` over `/`, validates and reloads sshd, disables Bluetooth, sets up the USB gadget link (replacing the stock `rpi-usb-gadget` setup), enables I2C for the tube IMU (`dtparam=i2c_arm=on`, i2c-dev, i2c-tools, user in group `i2c`), moves the Wi-Fi connection out of netplan and fixes its address (WIFI_ADDRESS), turns on systemd linger for `max` (so the first SSH login after a gap isn't ~5 s slower), installs the camera server to `/opt/roboscope` and restarts its service, prints `REBOOT NEEDED` when needed. Idempotent. Run it over Wi-Fi: the USB step can drop the USB link. |
| `rootfs/etc/ssh/sshd_config.d/10-roboscope-keyonly.conf` | Key-only SSH, no root login (overrides the Imager's `50-cloud-init.conf`). |
| `rootfs/etc/apt/apt.conf.d/20auto-upgrades` | Automatic apt update and upgrade **off** (since 2026-11-29: they ran just after power-up, while working). Upgrade both Pis with the telescope interface's **Upgrade OS** button or `scripts/upgrade_pis.sh`. |
| `rootfs/etc/update-motd.d/95-roboscope-upgrade-age`, `rootfs/usr/local/lib/roboscope/upgrade-age.py` | Prints "N days since the last OS upgrade" at each SSH login, as a WARNING past 30 days or if none is recorded (stamp `/var/lib/roboscope/last-os-upgrade`, touched by `roboscope-os-upgrade`). The telescope interface shows the same reminder. `upgrade-age.py` is identical on both Pis. Installed mode 755 (the motd hook). |
| `rootfs/etc/apt/apt.conf.d/52roboscope-unattended-upgrades` | Used by `upgrade_pis.sh`: lets unattended-upgrade install from the Raspbian and Raspberry Pi origins (the stock config only matches Debian's, so it would upgrade nothing). No automatic reboot. |
| `rootfs/usr/local/sbin/roboscope-os-upgrade` | The OS upgrade (`apt-get update` + `unattended-upgrade`; one at a time; log `/var/log/roboscope-os-upgrade.log`, state `/var/lib/roboscope/os-upgrade.json`, touches the stamp on success). `start` runs it in the background as the transient unit `roboscope-os-upgrade.service` (the telescope interface's **Upgrade OS** button, via `POST /api/os_upgrade`, forwarded by the hub); `run` in the foreground (`scripts/upgrade_pis.sh`). `provision.sh` adds `/etc/sudoers.d/roboscope-os-upgrade`, so the login user can run this one command as root with no password. Anyone who can open the telescope interface can therefore start an upgrade (nothing else as root). Identical on both Pis. |
| `rootfs/usr/local/lib/roboscope/maintenance-dropin.conf`, `maintenance-ok.py` | OS maintenance yields to the telescope. `provision.sh` links the drop-in into each maintenance unit (apt-daily, apt-daily-upgrade, man-db, e2scrub_all, fstrim, dpkg-db-backup, logrotate): a run is skipped while the camera server is not idle (asked with `/api/status?passive=1`; runs anyway if nothing answers), and otherwise runs at the lowest CPU and disk priority. Identical on both Pis (`tests/test_pi_maintenance.py`). To see skips: `journalctl -u apt-daily-upgrade` etc. Deploys no longer run an `unattended-upgrade --dry-run`; run `sudo unattended-upgrade --dry-run` on the Pi to check. |
| `rootfs/etc/systemd/system/roboscope-camera.service` | Runs `python3 -m roboscope_camera.server --source pi` as `max` on 0.0.0.0:47623 (= `client.PORT`), restart on failure, in group `i2c` too (it samples the tube IMU on `/dev/i2c-1`, served on `/api/imu`). systemd's IP filter (`IPAddressAllow=localhost 10.12.194.2`, `IPAddressDeny=any`) admits only the Zero itself (SSH tunnels) and the host Pi's hub over USB. Tested: refused from the LAN and from the 3B+'s Wi-Fi address. |
| `rootfs/etc/udev/rules.d/87-roboscope-gadget-load.rules`, `rootfs/etc/modprobe.d/g_ether.conf` | Load the USB Ethernet gadget (`g_ether`) once the USB controller appears, **and open `usb0` in the same step**, with fixed MACs (Pi end `02:72:62:00:00:01`, host end `02:72:62:00:00:02`). Opening `usb0` more than a few seconds after the host enumerates the gadget often left the link one-way after a cold power-up; see the USB link section. |
| `rootfs/etc/udev/rules.d/88-roboscope-usb0-up-early.rules` | Opens `usb0` whenever it appears, for other load paths (the watchdog's reload, a manual `modprobe`). |
| `rootfs/etc/NetworkManager/system-connections/roboscope-usb0.nmconnection` | `usb0`: static 10.12.194.1/28, no gateway. Installed mode 600. |
| `rootfs/etc/udev/rules.d/86-roboscope-usb0-managed.rules` | Lets NetworkManager manage `usb0`. Its own `85-nm-unmanaged.rules` ignores every USB gadget interface, which left the link down on every boot. |
| `rootfs/etc/systemd/system/roboscope-usb-dhcp.service` | dnsmasq, DHCP only on `usb0`: gives the host 10.12.194.2, no router, no DNS. Replaces NetworkManager's "shared" mode, which turns on IP forwarding and NAT. |
| `rootfs/etc/systemd/system/roboscope-usb-watchdog.service`, `rootfs/usr/local/lib/roboscope/usb-link-watchdog.sh` | USB link watchdog. Every 10 s, while a host has the gadget configured, it pings 10.12.194.2. After 3 misses it reloads `g_ether`, then backs off (60 s, doubling to 30 min) while the link stays dead. It's a safety net: since rule 87, no cold power-up has needed it (0 of 12). |
| `rootfs/etc/systemd/timesyncd.conf.d/90-roboscope.conf` | Time from the host Pi first (`NTP=10.12.194.2`, its chrony, over the USB link), then Debian's pool: away from home the Zero has no network of its own, so the 3B+'s clock (synced through the phone hotspot) is its only source. timesyncd tries the list in order. |
| `rootfs/etc/NetworkManager/conf.d/90-roboscope-wifi-powersave.conf` | Wi-Fi power save off. With it on, pings over Wi-Fi averaged 1.6 s (max 3.3 s); off, 39 ms. That made any Wi-Fi route to the camera unusable. |
| `rootfs/etc/rpi/swap.conf.d/90-roboscope.conf` | Swap to zram only. The default swap file was re-`mkswap`ed on every boot (~21 s). |
| `rootfs/etc/cloud/cloud-init.disabled` | cloud-init off after provisioning (~45 s per boot). A fresh card doesn't have this file, so the Imager's first-boot setup still runs. |
| (from `src/roboscope/camera/`) | The camera server code. Not kept here: the deploy script copies it from the package to the Pi as `roboscope_camera/`. |
| `legacy_2019/` | Redacted copies of the old Buster setup (UV4L webcam), for reference only. Not deployed. |

## Rebuilding from scratch
1. Raspberry Pi Imager:
   - Device: Raspberry Pi Zero.
   - OS: Raspberry Pi OS Lite (32-bit).
   - Hostname: `roboscopeCam`.
   - User: `max`.
   - Wi-Fi and locale: yours.
   - SSH: on, public-key, with the Mac's `~/.ssh/id_ed25519.pub`.
2. Boot it, then run `ssh max@roboscopeCam.local true` once to accept the host key.
3. `sudo apt update && sudo apt full-upgrade` on the Pi (slow on a Zero: ~20 min).
4. `scripts/deploy_camera_pi.sh <Wi-Fi IP>` from the repo root (asks for the Pi's sudo
   password). Use the Wi-Fi address rather than `roboscopeCam.local`, which can resolve
   to the USB link.
5. Reboot if it prints `REBOOT NEEDED`. From then on Wi-Fi uses the fixed address
   192.168.0.223 (`WIFI_ADDRESS` in provision.sh), whatever the board; DHCP gave a
   replacement board a new address.

## Current state (2026-11-25, updated 2026-12-04)
- Raspberry Pi OS Lite 32-bit, Trixie (Debian 13), kernel 6.18.60+rpt-rpi-v6. Fully
  upgraded, then provisioned with the files above.
- Listening: SSH (22) and mDNS (5353) on all interfaces, plus DHCP (67) on `usb0`
  only, and the camera server (47623) on all interfaces but filtered to loopback and
  the host Pi's USB address by its systemd unit. There's no other firewall. The Pi sits behind the home router's
  NAT (assumed to have no port forwards to it; not checked), and the OS is supported
  but upgraded only by hand (automatic upgrades off since 2026-11-29: the page's
  Upgrade OS button or scripts/upgrade_pis.sh; a reminder after 30 days). So it isn't
  restricted to the LAN; apt needs outbound access, over its Wi-Fi (home only). The
  clock comes from the host Pi over USB (timesyncd row above), so it is right away
  from home. Taking the Zero off Wi-Fi altogether is a TODO (documentation/PLAN.md §6,
  item 7).
- Camera: `rpicam-hello --list-cameras` shows the ov5647. Modes:
  - 640×480 at 62.5 fps
  - 1296×972 at 46 fps (2×2 binned)
  - 1920×1080 at 33 fps (crop)
  - 2592×1944 at 15.6 fps

  `rpicam-still` full-resolution capture takes ~4.7 s wall-clock, including a 2 s
  preview. Fixed exposures of 0.1/1/10 ms at gain 1 give black/dim/bright frames, so
  exposure control works.
- Every test frame was a featureless gradient with magenta corners, so no image was
  being formed (no lens, or not on the telescope at the time). The magenta comes from
  libcamera's lens-shading correction tuned for the stock lens. For astronomy, use raw
  or turn that correction off.

## USB link (2026-11-25)
A micro-USB **data** cable from the Zero's "USB" port (nearest the mini-HDMI, not PWR
IN) to the host powers the Zero and is also an Ethernet link (USB gadget, CDC-ECM on
macOS and Linux). Wi-Fi stays up for management and updates.
- Pi: `10.12.194.1` (`ssh max@10.12.194.1`, same host key as over Wi-Fi). Host:
  always `10.12.194.2`, with no gateway, so its internet route is unaffected.
- No IP forwarding or NAT on the Pi.
- **Fixed issue: one-way link after a cold power-up.**
  - **Symptom:** the host's frames stopped reaching the Zero, in 19 of 32 cold
    power-ups when `usb0` was opened 12–23 s after the host enumerated the gadget.
  - **Fix:** rule 87 opens `usb0` within ~1 s. Since then, 0 of 12 cold power-ups
    have failed, and 0 of 11 with a ~5 s gap.
  - **Likely mechanism (not proven):** the host's 5 s transmit timeout cancels sends
    while the Zero is still refusing them, which wedges the Zero's receive endpoint.
  - The watchdog stays as a safety net.
  - **Link timing:** working ~90–95 s after a cold power-on, all with the 3B+ as host.
    Not yet re-tested with the Mac as host.
  - Details: `documentation/hardware_findings.md`, "2026-11-26 late morning".
- Measured Zero → Mac: plain TCP 14 MB/s (the Zero's CPU is the limit), SSH 4.5 MB/s,
  round trip 0.8 ms. Over Wi-Fi: 0.8–2.6 MB/s plain, ~0.5 MB/s SSH. Details and the
  reboot tests: `documentation/hardware_findings.md` ("2026-11-25 evening: camera Pi USB link…").
- The host Pi's camera hub fetches frames over the link with plain HTTP (`/api/raw`); see
  "Camera server". Before the hub, SSH tunnels from the 3B+ over USB gave a raw frame
  in ~0.35 s, against 4–22 s over the Zero's Wi-Fi (2026-11-26).

## Camera server
- `roboscope-camera.service` owns the camera from boot (only one process can). See
  `src/roboscope/camera/server.py` for the API.
- **Normal use goes through the hub on the host Pi** (`hardware/host_pi`). The hub
  fetches frames from this server's `/api/raw` over USB, at the preview's size
  (`preview_size`: full, half or quarter) and rate, and
  renders the preview, runs locate and serves the UI. Viewers and roboscope talk to the
  hub, never to the Zero's Wi-Fi:
  - browser: http://roboscope.local/ (served by the hub itself; phones get `/m`), or
    the SSH route `scripts/camera_view.py` / `camera_view_via_host.sh`;
  - Python: `roboscope.camera.connect()`.
- **Direct, for debugging:** `camera_view.py --host roboscopeCam.local`, or
  `connect(host="roboscopeCam.local")`, tunnels to this server over the Zero's Wi-Fi.
- To use the camera directly (e.g. `rpicam-still`), first run
  `sudo systemctl stop roboscope-camera`.
- Logs: `journalctl -u roboscope-camera`.
- Python packages come from apt (`python3-picamera2`, `python3-numpy`,
  `python3-simplejpeg`): picamera2 needs the system libcamera, and ARMv6 has no
  prebuilt wheels. So the Pi doesn't use uv.
- Measured (2026-11-25, binned mode unless noted):
  - capture is capped at 10 fps (the frame period is at least 100 ms), where the
    server process uses ~40% of the CPU;
  - idle mode drops to 1 fps (~5% CPU) after 30 s with no requests and no open
    viewer; the next request wakes it;
  - locate takes ≈ 0.6–0.8 s (1 ms exposure), or ≈ 1.5 s at full resolution;
  - the raw-view preview defaults to 2 fps at JPEG quality 70 (rendered by the hub in
    normal use; this server still renders it for direct viewers);
  - since 2026-11-27 the default is the **fast view**: the camera's ISP makes a
    640×480 colour image and the hardware encoder compresses it (picamera2
    `MJPEGEncoder`, ~20 KB per frame), with no raw stream configured. Measured: 30 fps
    end to end at ~87% of the Zero's CPU, frames ~16 ms old at the hub. A locate or raw
    download switches the camera to its raw setup for ~1–2.5 s. With the raw stream
    configured alongside, the Zero maxed out at ~20 fps (hardware_findings.md,
    2026-11-27). Its colour shading is corrected with measured tables by default; see
    "Lens shading" below;
  - the frame stamp (`#<frame number> <capture time>` and the frame's age) is drawn by
    the page from each stream part's headers, no longer into the image (until
    2026-11-26 it was, at 3.4 ms per frame on the Zero).
  - the MJPEG preview reaches ≈ 2 fps through the tunnel (on the Zero, preview rendering
    takes ~90 ms and JPEG encoding ~105 ms per frame);
  - feeding the hub (2026-11-26): binning a frame takes 31 ms and serializing it 6 ms. At
    4 frames/s with one viewer on the hub, this server used 65% CPU (24% idle). With
    the hub idle (passive fetches, 1/s), it used ~12%;
  - **preview size and rate limits** (measured in isolation, twice each): with
    max-pooled smaller frames (`/api/raw?reduce=2|4`, pooling ~12.5 ms here), and
    capturing only ~1.1× as fast as the hub fetches (demand-matched capture), the Zero
    sustains a full-size feed at 6 fps, half at 7 and quarter at 8, each with at least
    10% of the CPU idle. The hub caps `preview_fps` at these (`RemoteSource.
    MAX_PREVIEW_FPS`);
  - at the default (full size, 2 fps, one viewer) the Zero captures at 2.2 fps and is
    ~62% idle (24% before demand-matched capture). Locate through the hub takes
    0.4–0.7 s, about 0.15 s slower, because fresh frames are further apart.
- Sensor facts used by the code:
  - raw SGBRG10 unpacked, right-aligned 0..1023;
  - exposure 0.13 ms to 3.07 s, gain 1 to 63.9, but only up to ~12× is analogue (real):
    above it the sensor multiplies digitally (values step by 2 at 16×, by 4 at 32×) and
    the dark level clips at 0, so use longer exposures instead (2026-11-29,
    `scripts/camera_gain_probe.py`; `cameras.narrow.max_analogue_gain` in
    config/hardware_calibration.json). Read noise at gain 1: 0.52 ADU (10-bit);
  - controls take effect 3 frames after they're set.
  The probe that measured these was a one-off and isn't kept.

## Lens shading (fast view)
- **What it is:** a brightness change across the frame that depends on colour. A small
  lens vignettes, so its corners get less light, and light reaches the edge pixels at
  a steeper angle, where the pixels' microlenses and colour filters pass red, green
  and blue differently. The ISP undoes this with gain tables (`rpi.alsc` in
  `/usr/share/libcamera/ipa/rpi/vc4/ov5647.json`, package `libcamera-ipa`): a 16×12
  luminance table for all colours, red (Cr) and blue (Cb) tables per colour
  temperature, and an adaptive part that adjusts them from the image. They are gains
  per region, so they can't correct chromatic aberration (colours focusing at
  different places), which needs light moved, not scaled.
- **What we found (2026-11-29, hardware_findings.md):** the fast view's green centre
  and magenta edges are **already in the raw sensor data**: red/green rises 1.31× and
  blue/green 1.37× from centre to edge (up to 1.41× and 1.55× in the corners), centred
  on the sensor and fixed in the frame when the scene moves. The stock tables were not
  the cause (an earlier version of this note said they were); they mainly brighten the
  edges (corners up to 2.26× at `luminance_strength` 0.5). The likely cause is the
  sensor's microlenses, made for the steep light of the module's lens, under the
  telescope's near-straight light (not tested). Brightness falloff could not be
  measured from the scene used (it followed the scene's lighting).
- **What the server does (`lens_shading`, page control "Lens shading"):**
  - "measured" (default): tables from that measurement (`lens_shading_ng102.json` in
    the camera package, made by `scripts/flat_field_fit.py` from
    `scripts/flat_field_run.sh` captures), which lower red and blue towards the
    edges to match the centre. libcamera divides each colour table by its own
    minimum, so this comes out as red and blue raised in the centre; the server
    therefore also scales the AWB colour-temperature curve by that boost
    (×1.40 red, ×1.52 blue), or the whole frame turns purple. Luminance 1.0,
    adaptive off;
  - "flat": no correction across the frame (each colour table its own average);
  - "stock": the file as shipped (for the module's own lens).
  A change closes and reopens the camera (the stream pauses 1.2–1.5 s). No file on
  the Pi changes. The raw view and locate don't use the ISP and are unaffected.
- **Checked on the scene (2026-11-29):** with "measured", red/green and blue/green are
  even across the frame (0.64–0.66 and 0.77–0.79, centre to edge), against 0.75 →
  1.11 and 0.71 → 1.14 with "flat". libcamera logs which file each open uses
  (`journalctl -u roboscope-camera | grep "Using tuning"`).
- **Limits:** the overall tint is auto white balance's choice: on a scene that is
  almost all green it picked ~3600 K and the image looked a little teal. The tables
  were measured in one light (morning daylight through a window) and are used at
  every colour temperature; if part of the pattern depends on the light (e.g. infrared),
  they will fit less well in other light. Re-measure with `scripts/flat_field_run.sh`
  (best on an evenly lit target, which would also allow a brightness table).
- Chromatic aberration from the telescope's own objective (coloured halos round bright
  stars, if it is an achromat) is separate and untouched by either setting.
