# Host Pi: deployable configuration

The Raspberry Pi 3B+ that runs roboscope at the telescope (hostname `roboscope`, reached
as `roboscope.local`). It drives the Arduino motor controller over USB serial, and it
runs the **camera hub**: it takes frames from the camera Pi Zero over the Zero's USB
gadget link (by default the Zero's hardware-encoded JPEG stream, passed through; raw
frames for locate and the raw view), runs locate and serves the camera UI, whose
Mount panel steers the telescope through the Uno. The hub also runs scripted gotos
(`POST /api/mount/goto`, used by `align.HubMount`) within ±10° of where the page last
steered. This folder is the source of
truth for its setup: a freshly flashed card plus `scripts/deploy_host_pi.sh` should
reproduce it. Don't edit config on the Pi directly; edit it here and redeploy.

## Contents

| Path | What it is |
|---|---|
| `provision.sh` | Runs on the Pi as root. Installs packages (unattended-upgrades, git, uhubctl, avrdude), copies `rootfs/` over `/`, validates and reloads sshd, disables Bluetooth, brings up the camera link, moves the Wi-Fi connection out of netplan and fixes its address (WIFI_ADDRESS), installs uv and creates an SSH key for the login user, prints `REBOOT NEEDED` when needed. Idempotent. |
| `rootfs/etc/ssh/sshd_config.d/10-roboscope-keyonly.conf` | Key-only SSH, no root login (overrides the Imager's `50-cloud-init.conf`). |
| `rootfs/etc/apt/apt.conf.d/20auto-upgrades` | Automatic apt update and upgrade **off** (since 2026-11-29: they ran just after power-up, while working). Upgrade both Pis with the telescope interface's **Upgrade OS** button or `scripts/upgrade_pis.sh`. |
| `rootfs/etc/update-motd.d/95-roboscope-upgrade-age`, `rootfs/usr/local/lib/roboscope/upgrade-age.py` | Prints "N days since the last OS upgrade" at each SSH login, as a WARNING past 30 days or if none is recorded (stamp `/var/lib/roboscope/last-os-upgrade`, touched by `roboscope-os-upgrade`). The telescope interface shows the same reminder. `upgrade-age.py` is identical on both Pis. Installed mode 755 (the motd hook). |
| `rootfs/etc/apt/apt.conf.d/52roboscope-unattended-upgrades` | Used by `upgrade_pis.sh`: also lets unattended-upgrade install from the Raspberry Pi origin (Debian's is already in the stock config). No automatic reboot. |
| `rootfs/usr/local/sbin/roboscope-os-upgrade` | The OS upgrade (`apt-get update` + `unattended-upgrade`; one at a time; log `/var/log/roboscope-os-upgrade.log`, state `/var/lib/roboscope/os-upgrade.json`, touches the stamp on success). `start` runs it in the background as the transient unit `roboscope-os-upgrade.service` (the telescope interface's **Upgrade OS** button, via `POST /api/os_upgrade`); `run` in the foreground (`scripts/upgrade_pis.sh`). `provision.sh` adds `/etc/sudoers.d/roboscope-os-upgrade`, so the login user can run this one command as root with no password. Anyone who can open the telescope interface can therefore start an upgrade (nothing else as root). Identical on both Pis. |
| `rootfs/usr/local/lib/roboscope/maintenance-dropin.conf`, `maintenance-ok.py` | OS maintenance yields to the telescope. `provision.sh` links the drop-in into each maintenance unit (apt-daily, apt-daily-upgrade, man-db, e2scrub_all, fstrim, dpkg-db-backup, logrotate): a run is skipped while the camera hub is not idle (asked with `/api/status?passive=1`; runs anyway if nothing answers), and otherwise runs at the lowest CPU and disk priority. Identical on both Pis (`tests/test_pi_maintenance.py`). To see skips: `journalctl -u apt-daily-upgrade` etc. Deploys no longer run an `unattended-upgrade --dry-run`; run `sudo unattended-upgrade --dry-run` on the Pi to check. |
| `rootfs/etc/NetworkManager/system-connections/roboscope-camlink.nmconnection` | The USB link to the camera Zero: static 10.12.194.2/28, no gateway, bound to the gadget's fixed host-end MAC `02:72:62:00:00:02`. Static because the 3B+ boots faster than the Zero, so DHCP from the Zero could time out. Installed mode 600. |
| `rootfs/etc/rpi/swap.conf.d/90-roboscope.conf` | Swap to zram only, no swap file. |
| `rootfs/etc/systemd/user/roboscope-camera.service` | The camera hub: `~/roboscope/.venv/bin/python -m roboscope.camera.server --source remote --remote-url http://10.12.194.1:47623 --mount /dev/ttyACM0` on 127.0.0.1:47623. It fetches frames at the preview's size and rate, capped per size at the measured limits (full 6, half 7, quarter 8 fps), and tells the Zero its rate so the Zero captures only about that fast. With `--mount /dev/ttyACM0` it also steers the mount from the page (`roboscope.mount.jog`) and holds the Uno's port while it runs, so stop the hub before running scripts that open the Uno. It's a user service for `max` (with linger, so it runs from boot), so code-only deploys can restart it without sudo. It retries every 5 s until the Zero's server answers. |
| `rootfs/etc/systemd/journald.conf.d/90-roboscope.conf` | Journal kept on the SD card (max 100 MB) instead of RAM only, so power events and unclean resets can be traced after a reboot. |
| `rootfs/etc/cloud/cloud-init.disabled` | cloud-init off after provisioning. A fresh card doesn't have this file, so the Imager's first-boot setup still runs. |

`scripts/deploy_host_pi.sh` (on the Mac) pushes this folder and runs `provision.sh`.
It then authorizes the 3B+'s SSH key on the camera Zero and records the Zero's host key
on the 3B+. Last, it syncs the repo to `~/roboscope`, runs `uv sync --dev` and restarts
the camera hub. `--code-only` repeats just the code sync and the restart.

## Rebuilding from scratch
1. Raspberry Pi Imager:
   - Device: Raspberry Pi 3.
   - OS: Raspberry Pi OS Lite (64-bit).
   - Hostname: `roboscope`.
   - User: `max`.
   - Wi-Fi and locale: yours.
   - SSH: on, public-key, with the Mac's `~/.ssh/id_ed25519.pub`.
2. Boot it, then run `ssh max@roboscope.local true` once to accept the host key.
3. `scripts/deploy_host_pi.sh <3B+ IP> <Zero Wi-Fi IP>` from the repo root. It asks for
   the 3B+'s sudo password.
4. Reboot if it prints `REBOOT NEEDED`. From then on Wi-Fi uses the fixed address
   192.168.0.197 (`WIFI_ADDRESS` in provision.sh), whatever the board.

## Current state (2026-11-26)
- Raspberry Pi OS Lite 64-bit, Trixie, kernel 6.18.50+rpt-rpi-v8. SD card: the
  32 GB "test" card (checked with f3; slow writes; see
  `documentation/hardware_findings.md`).
- USB: the Uno at `/dev/ttyACM0`, and the camera Zero (link 10.12.194.1 ↔ .2). The 3B+
  logs in to the Zero as `ssh max@10.12.194.1` with its own key.
- Boot takes ~18 s.
- The camera link works ~90–95 s after a cold power-on. The earlier one-way failure is
  fixed on the Zero's side (`hardware/camera_pi`, udev rule 87), with its watchdog as a
  safety net.
- **Firmware for the Uno:** `scripts/upload_firmware_host_pi.sh` (from the Mac)
  compiles `firmware/mount_controller` there and uploads it here with avrdude, stopping
  the camera hub meanwhile because it holds the Uno's port.
- `uhubctl -l 1-1 -p 2 -a off` / `on` switches power to **all** the 3B+'s USB ports
  together, so it cold-boots the Zero, and also cuts the Uno. Port-level switching
  (`-l 1-1.1 -p 3`) doesn't actually cut the power.
- `uv run pytest` passes here: the full suite takes ~5 min, against ~26 s on the Mac.
- **Camera hub:** check it with `systemctl --user status roboscope-camera` and
  `journalctl --user -u roboscope-camera`. On this Pi, `roboscope.camera.connect()`
  goes to it directly. From other machines, use `scripts/camera_view_via_host.sh` or
  `camera_view.py`, which need an SSH key on this Pi only. The shell script shares its
  tunnel on the LAN by default, so further computers need no key, just the printed URL.
  - Measured with one viewer (2026-11-26): ~10% CPU here; from the Mac, 30 ms round
    trip, 2 fps preview, locate ~0.5 s.
- **Power was marginal.** At 5.25 V and below, every supply tried tripped the Pi's
  under-voltage flag under load, which slows the CPU from 1.4 GHz to 600 MHz. The bench
  supply was raised to 5.5 V on 2026-11-27, and there have been no under-voltage events
  since (checked again 2026-11-30). The Uno and the Zero are powered from the Pi's USB
  ports. Details: hardware_findings.md, "2026-11-26: host Pi (3B+) bring-up and its
  power supply" and "2026-11-27 06:28 PST: 3B+ supply raised from 5.25 V to 5.5 V".
  Check with `vcgencmd get_throttled` (`0x0` is healthy).
