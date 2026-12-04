# Host Pi: deployable configuration

The Raspberry Pi 3B+ that runs roboscope at the telescope (hostname `roboscope`, reached
as `roboscope.local`). It drives the Arduino motor controller over USB serial, and it
runs the **camera hub**: it takes frames from the camera Pi Zero over the Zero's USB
gadget link (by default the Zero's hardware-encoded JPEG stream, passed through; raw
frames for locate and the raw view), runs locate and serves the telescope interface
at http://roboscope.local/ (phones: `/m`), whose Mount panel steers the telescope
through the Uno and whose Network panel moves the Pi between home Wi-Fi and the phone
hotspot. The hub also runs scripted gotos (`POST /api/mount/goto`, used by
`align.HubMount`) within ±10° of where the page last steered. It also serves the camera
Zero's clock (chrony) over the USB link. This folder is the source of
truth for its setup: a freshly flashed card plus `scripts/deploy_host_pi.sh` should
reproduce it. Don't edit config on the Pi directly; edit it here and redeploy.

## Contents

| Path | What it is |
|---|---|
| `provision.sh` | Runs on the Pi as root. Installs packages (unattended-upgrades, git, uhubctl, avrdude), copies `rootfs/` over `/`, validates and reloads sshd, disables Bluetooth, brings up the camera link, moves the Wi-Fi connection out of netplan and fixes the home profile's address (WIFI_ADDRESS; `hotspot-*` profiles are left alone), installs uv and creates an SSH key for the login user, prints `REBOOT NEEDED` when needed. Idempotent. |
| `rootfs/etc/ssh/sshd_config.d/10-roboscope-keyonly.conf` | Key-only SSH, no root login (overrides the Imager's `50-cloud-init.conf`). |
| `rootfs/etc/apt/apt.conf.d/20auto-upgrades` | Automatic apt update and upgrade **off** (since 2026-11-29: they ran just after power-up, while working). Upgrade both Pis with the telescope interface's **Upgrade OS** button or `scripts/upgrade_pis.sh`. |
| `rootfs/etc/update-motd.d/95-roboscope-upgrade-age`, `rootfs/usr/local/lib/roboscope/upgrade-age.py` | Prints "N days since the last OS upgrade" at each SSH login, as a WARNING past 30 days or if none is recorded (stamp `/var/lib/roboscope/last-os-upgrade`, touched by `roboscope-os-upgrade`). The telescope interface shows the same reminder. `upgrade-age.py` is identical on both Pis. Installed mode 755 (the motd hook). |
| `rootfs/etc/apt/apt.conf.d/52roboscope-unattended-upgrades` | Used by `upgrade_pis.sh`: also lets unattended-upgrade install from the Raspberry Pi origin (Debian's is already in the stock config). No automatic reboot. |
| `rootfs/usr/local/sbin/roboscope-wifi` | Switch Wi-Fi to another saved network (the telescope interface's **Network** panel, via `POST /api/network/switch` and `roboscope.camera.network`). `switch <profile>` checks the profile and starts `run` as the transient unit `roboscope-wifi-switch.service`; `run` waits 2 s, brings the profile up (30 s timeout) and, if that fails, brings the previous one back. State in `/var/lib/roboscope/wifi-switch.json` (switching / done / reverted / failed). `provision.sh` adds `/etc/sudoers.d/roboscope-wifi`, so the login user may run this one command as root with no password; anyone who can open the page can therefore move the Pi between its saved networks. Tested 2026-12-04: a switch to the hotspot while it was off returned home after 33 s; the user then switched home → hotspot → home from the phone's page, reconnecting at http://roboscope.local/ each time. |
| `rootfs/usr/local/sbin/roboscope-os-upgrade` | The OS upgrade (`apt-get update` + `unattended-upgrade`; one at a time; log `/var/log/roboscope-os-upgrade.log`, state `/var/lib/roboscope/os-upgrade.json`, touches the stamp on success). `start` runs it in the background as the transient unit `roboscope-os-upgrade.service` (the telescope interface's **Upgrade OS** button, via `POST /api/os_upgrade`); `run` in the foreground (`scripts/upgrade_pis.sh`). `provision.sh` adds `/etc/sudoers.d/roboscope-os-upgrade`, so the login user can run this one command as root with no password. Anyone who can open the telescope interface can therefore start an upgrade (nothing else as root). Identical on both Pis. |
| `rootfs/usr/local/lib/roboscope/maintenance-dropin.conf`, `maintenance-ok.py` | OS maintenance yields to the telescope. `provision.sh` links the drop-in into each maintenance unit (apt-daily, apt-daily-upgrade, man-db, e2scrub_all, fstrim, dpkg-db-backup, logrotate): a run is skipped while the camera hub is not idle (asked with `/api/status?passive=1`; runs anyway if nothing answers), and otherwise runs at the lowest CPU and disk priority. Identical on both Pis (`tests/test_pi_maintenance.py`). To see skips: `journalctl -u apt-daily-upgrade` etc. Deploys no longer run an `unattended-upgrade --dry-run`; run `sudo unattended-upgrade --dry-run` on the Pi to check. |
| `rootfs/etc/NetworkManager/system-connections/roboscope-camlink.nmconnection` | The USB link to the camera Zero: static 10.12.194.2/28, no gateway, bound to the gadget's fixed host-end MAC `02:72:62:00:00:02`. Static because the 3B+ boots faster than the Zero, so DHCP from the Zero could time out. Installed mode 600. |
| `rootfs/etc/rpi/swap.conf.d/90-roboscope.conf` | Swap to zram only, no swap file. |
| `rootfs/etc/systemd/user/roboscope-camera.service` | The camera hub: `~/roboscope/.venv/bin/python -m roboscope.camera.server --source remote --remote-url http://10.12.194.1:47623 --mount /dev/ttyACM0` on 0.0.0.0:47623 (every IPv4 address: Wi-Fi, hotspot, USB link, loopback), so laptops and phones on the same network open it directly; no login. `--network auto` adds the page's Network panel (`roboscope-wifi` below). It fetches frames at the preview's size and rate, capped per size at the measured limits (full 6, half 7, quarter 8 fps), and tells the Zero its rate so the Zero captures only about that fast. With `--mount /dev/ttyACM0` it also steers the mount from the page (`roboscope.mount.jog`) and holds the Uno's port while it runs, so stop the hub before running scripts that open the Uno. It's a user service for `max` (with linger, so it runs from boot), so code-only deploys can restart it without sudo. It retries every 5 s until the Zero's server answers. |
| `rootfs/etc/chrony/conf.d/90-roboscope.conf` | Time: `provision.sh` installs chrony (apt then removes systemd-timesyncd) and fake-hwclock (saves the time hourly and at shutdown, restores it at boot; no RTC). chrony syncs from Debian's pool over whichever Wi-Fi the Pi is on, and serves NTP to the camera Zero on the USB link only (`allow 10.12.194.0/28`), at stratum 10 from its own clock when no source is reachable, so the Zero follows the 3B+ away from home. Tested 2026-12-04: the 3B+ at stratum 3 from the pool; the Zero synced from 10.12.194.2 (0.36 ms delay). |
| `rootfs/etc/systemd/system/roboscope-web-port80.service`, `rootfs/usr/local/lib/roboscope/web-port80.nft` | Redirect TCP port 80 to the hub's 47623 (an nftables NAT rule, IPv4; the hub, a user service, can't bind port 80), so the page is at **http://roboscope.local/** (home: http://192.168.0.197/, hotspot: http://172.20.10.14/). Applies to connections from the network only; on the Pi use 47623. Enabled and restarted by `provision.sh`. |
| `rootfs/etc/systemd/journald.conf.d/90-roboscope.conf` | Journal kept on the SD card (max 100 MB) instead of RAM only, so power events and unclean resets can be traced after a reboot. |
| `rootfs/etc/cloud/cloud-init.disabled` | cloud-init off after provisioning. A fresh card doesn't have this file, so the Imager's first-boot setup still runs. |

`scripts/deploy_host_pi.sh` (on the Mac) pushes this folder and runs `provision.sh`.
It then authorizes the 3B+'s SSH key on the camera Zero and records the Zero's host key
on the 3B+. Last, it syncs the repo to `~/roboscope`, runs `uv sync --dev` and restarts
the camera hub. `--code-only` repeats just the code sync and the restart.

## Phone hotspot (Wi-Fi away from home)
`scripts/add_wifi_host_pi.sh [host]` (on the Mac) asks for a network's name and password
and the Pi's sudo password, and adds the NetworkManager profile `hotspot-<name>`: fixed
address **172.20.10.14** (gateway and DNS the phone, 172.20.10.1), autoconnect priority
10 (home: 0). So when both are in range at boot, or when the Pi
looks for a network after losing one, it joins the hotspot. It doesn't drop a working
home connection by itself: `sudo nmcli connection up hotspot-<name>` switches now. The
name and password stay out of the repo (the password only in the Pi's root-only
keyfile); provision.sh doesn't touch `hotspot-*` profiles. Re-run to change the
password. On the hotspot, reach the Pi at 172.20.10.14 (or `roboscope.local`), not
192.168.0.197. The address assumes an iPhone hotspot: the user's phone gives
172.20.10.0/28 and handed out .5 by DHCP (counting up from .2), so .14, the top of the
range, is unlikely to clash; another phone may need other values in the script.
Tested 2026-12-04: on the hotspot the Pi came up at 172.20.10.14 with internet through
the phone (ping ~90 ms, DNS working), and switched back home to 192.168.0.197.
Browser test the same day (hub serving the network directly): on the phone running the
hotspot, both http://roboscope.local/ and http://172.20.10.14/ loaded the page (the hub
saw the phone as 172.20.10.1, the hotspot's own address). When the user turned the
hotspot off, the Pi was back on home Wi-Fi within about 20–30 s, by NetworkManager's
own fallback. After switching to the hotspot and back, the home profile (IPv6 "ignore", from
the Imager) left wlan0 with no IPv6, and macOS then waited 5 s for an AAAA answer on
every `roboscope.local` lookup. provision.sh now sets IPv6 to "auto" on home profiles
too; lookups take ~10 ms again.
Away-from-home test (2026-12-04, home Wi-Fi left up but the 3B+'s home profile set to
not autoconnect for the test, with a timed safety restore; both undone afterwards):
booted with the hotspot off, the 3B+ stayed disconnected; when the user turned the
hotspot on, NetworkManager joined it about 1 s after it first appeared in the scan.
Rebooted with the hotspot on, it joined 21 s after power-on (boot finishes at ~19 s),
at 172.20.10.14, with its clock synced through the phone. No extra "join the hotspot
when it appears" logic is needed.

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
5. For use away from home: `scripts/add_wifi_host_pi.sh <3B+ IP>` adds the phone
   hotspot (see "Phone hotspot" above).

## Current state (2026-11-26, updated 2026-12-04)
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
  `journalctl --user -u roboscope-camera`. Browsers open http://roboscope.local/
  (phones get `/m`) on home Wi-Fi or the phone hotspot; no key or script needed, and
  no login. On this Pi, `roboscope.camera.connect()` goes to it directly; elsewhere it
  and the SSH-route scripts (`camera_view_via_host.sh`, `camera_view.py`) tunnel in.
- Listening: SSH (22), mDNS (5353), the hub (47623, all addresses; port 80 redirected
  to it), and NTP (chrony, answering the USB link only). No other firewall.
- Wi-Fi: home (192.168.0.197) and the phone hotspot (172.20.10.14, preferred); see
  "Phone hotspot" above. Time: chrony and fake-hwclock (table above).
  - Measured with one viewer (2026-11-26): ~10% CPU here; from the Mac, 30 ms round
    trip, 2 fps preview, locate ~0.5 s.
- **Power was marginal.** At 5.25 V and below, every supply tried tripped the Pi's
  under-voltage flag under load, which slows the CPU from 1.4 GHz to 600 MHz. The bench
  supply was raised to 5.5 V on 2026-11-27, and there have been no under-voltage events
  since (checked again 2026-11-30). The Uno and the Zero are powered from the Pi's USB
  ports. Details: hardware_findings.md, "2026-11-26: host Pi (3B+) bring-up and its
  power supply" and "2026-11-27 06:28 PST: 3B+ supply raised from 5.25 V to 5.5 V".
  Check with `vcgencmd get_throttled` (`0x0` is healthy).
