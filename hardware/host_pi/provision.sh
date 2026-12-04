#!/bin/bash
# Configure the roboscope host Pi (Pi 3B+, Raspberry Pi OS Lite 64-bit, Trixie).
#
# The host Pi runs roboscope itself: it drives the Arduino motor controller over USB
# serial and reaches the camera Pi Zero over the Zero's USB gadget link. This script
# runs ON the Pi as root (via sudo), from the folder scripts/deploy_host_pi.sh copies
# over (the folder holding this script and rootfs/). Don't run it by hand on the Mac.
# Idempotent: safe to re-run after any edit in the repo.
#
# What it does:
#   1. Installs packages: chrony and fake-hwclock (time: see etc/chrony below),
#      unattended-upgrades, git, uhubctl (switches power to the
#      USB ports, which can power-cycle the camera Zero; see hardware/host_pi/README.md),
#      avrdude (uploads firmware to the Uno, which is plugged in here;
#      scripts/upload_firmware_host_pi.sh). Waits up to 15 min for the dpkg lock if
#      maintenance holds it.
#   2. Copies rootfs/ over / (owner root; mode 644, or 600 for NetworkManager keyfiles).
#      Every file there says it is deployed from the repo. The files are:
#      - etc/ssh/sshd_config.d/10-roboscope-keyonly.conf: key-only SSH, no root login.
#      - etc/apt/apt.conf.d/20auto-upgrades: automatic apt update and upgrade off (scripts/upgrade_pis.sh upgrades).
#      - etc/update-motd.d/95-roboscope-upgrade-age + usr/local/lib/roboscope/
#        upgrade-age.py: "N days since the last OS upgrade" at each SSH login.
#      - usr/local/sbin/roboscope-wifi (mode 755): switch to a saved Wi-Fi network,
#        back to the previous one if it doesn't come up; the telescope interface's
#        Network panel. Plus /etc/sudoers.d/roboscope-wifi (as for the OS upgrade).
#      - usr/local/sbin/roboscope-os-upgrade (mode 755): the OS upgrade itself, run by
#        the telescope interface's button and scripts/upgrade_pis.sh. Plus
#        /etc/sudoers.d/roboscope-os-upgrade (written here, not in rootfs, for the
#        login user; checked with visudo first): that user may run this one command
#        as root without a password.
#      - etc/apt/apt.conf.d/52roboscope-unattended-upgrades: also allow the Raspberry
#        Pi origin (Debian's is in the stock config); the policy of upgrade_pis.sh,
#        which runs unattended-upgrade.
#      - etc/NetworkManager/system-connections/roboscope-camlink.nmconnection: the USB
#        link to the camera Zero, static 10.12.194.2/28, bound to the gadget's MAC.
#      - Faster boot: etc/rpi/swap.conf.d/90-roboscope.conf (zram only, no swap file),
#        etc/cloud/cloud-init.disabled (cloud-init only matters on a fresh card).
#      - etc/systemd/user/roboscope-camera.service: the camera hub, a user service for
#        the login user (frames from the Zero over USB; preview, locate and UI here).
#      - etc/chrony/conf.d/90-roboscope.conf: serve NTP to the camera Zero on the USB
#        link (10.12.194.0/28), and keep serving at stratum 10 with no internet, so
#        the Zero's clock follows the 3B+'s away from home. chrony is restarted here.
#      - etc/systemd/system/roboscope-web-port80.service + usr/local/lib/roboscope/
#        web-port80.nft: redirect port 80 to the hub (47623), so the telescope
#        interface is at http://roboscope.local/. Enabled and restarted here.
#      - etc/systemd/journald.conf.d/90-roboscope.conf: journal kept on the SD card
#        (max 100 MB), so power events and unclean resets can be traced after a reboot.
#      - OS maintenance yields to the telescope: usr/local/lib/roboscope/
#        maintenance-dropin.conf, linked into the .d folder of each maintenance unit
#        (apt-daily, apt-daily-upgrade, man-db, e2scrub_all, fstrim, dpkg-db-backup,
#        logrotate). Each run is skipped while the camera hub is not idle
#        (maintenance-ok.py, which fails open), and runs at the lowest CPU and disk
#        priority otherwise.
#   3. Validates the sshd config before reloading sshd (a broken config is removed, so
#      SSH is never left unable to start).
#   4. Disables Bluetooth (service off now; dtoverlay=disable-bt from the next boot).
#   5. Brings the camera link up now if the Zero is plugged in.
#   6. Moves the Wi-Fi connection out of netplan into a NetworkManager keyfile (same
#      step as hardware/camera_pi/provision.sh; there it saved ~55 s of every boot),
#      then gives the home Wi-Fi profile(s) the fixed address WIFI_ADDRESS
#      (192.168.0.197) and NetworkManager-managed IPv6 (method auto), whatever the
#      board, from the next boot. Profiles named
#      hotspot-* (a phone's hotspot, added by scripts/add_wifi_host_pi.sh with its own
#      fixed address, 172.20.10.14, and a higher autoconnect priority) are left alone.
#   7. For the login user ($SUDO_USER, normally max): installs uv (official installer,
#      into ~/.local/bin) if missing, creates an SSH key (~/.ssh/id_ed25519) if missing
#      (deploy_host_pi.sh then authorizes it on the camera Zero), turns on linger and
#      enables the camera hub user service. deploy_host_pi.sh (re)starts the hub after
#      syncing the code, which the hub needs.
# Reboot is left to the caller; the script prints whether one is needed.
# Not handled here (known gap): the 3B+'s marginal power supply (see
# documentation/hardware_findings.md, 2026-11-26).
set -euo pipefail
cd "$(dirname "$0")"
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
PI_USER=${SUDO_USER:-max}
export DEBIAN_FRONTEND=noninteractive
# Fixed Wi-Fi address of this Pi (step 6) and the router (gateway and DNS).
WIFI_ADDRESS=192.168.0.197/24
WIFI_GATEWAY=192.168.0.1

echo "== packages"
# Wait up to 15 min for the dpkg lock: maintenance (e.g. unattended-upgrade) may be
# running, often just after boot while the camera is idle.
# chrony (replaces systemd-timesyncd: apt removes it) serves the camera Zero's time over
# the USB link; fake-hwclock restores the last saved time at boot (no RTC), which
# timesyncd's clock file did before.
apt-get -o DPkg::Lock::Timeout=900 install -y -q --no-install-recommends unattended-upgrades git uhubctl avrdude \
    chrony fake-hwclock >/dev/null

echo "== config files"
# Files are listed relative to rootfs/ and installed at the same path under /.
(cd rootfs && find . -type f) | while read -r f; do
    mode=644
    case "$f" in
        */NetworkManager/system-connections/*) mode=600 ;;
        */update-motd.d/*) mode=755 ;;                 # run at each SSH login
        */sbin/*) mode=755 ;;                 # roboscope-os-upgrade, roboscope-wifi
    esac
    install -D -o root -g root -m "$mode" "rootfs/$f" "/${f#./}"
    echo "  /${f#./}"
done
# The login user may run roboscope-os-upgrade and roboscope-wifi (and only those) as
# root without a password: the telescope interface's Upgrade OS button and
# upgrade_pis.sh use the first, its Network panel the second (switch to a saved Wi-Fi
# network). One sudoers file each, checked with visudo before it goes live, since a
# broken sudoers file would lock out sudo.
for cmd in roboscope-os-upgrade roboscope-wifi; do
    rule="$PI_USER ALL=(root) NOPASSWD: /usr/local/sbin/$cmd"
    tmp=/etc/sudoers.d/.$cmd.new
    printf '# Deployed by roboscope provision.sh; edit it there.\n%s\n' "$rule" > "$tmp"
    if visudo -cqf "$tmp"; then
        install -o root -g root -m 440 "$tmp" "/etc/sudoers.d/$cmd"
        echo "  /etc/sudoers.d/$cmd"
    else
        echo "sudoers rule for $cmd invalid; not installed" >&2
    fi
    rm -f "$tmp"
done
# OS maintenance yields to the telescope (usr/local/lib/roboscope/maintenance-dropin.conf
# and maintenance-ok.py): link the drop-in into each maintenance unit present here.
# Linked before the daemon-reload below, which picks them up.
for u in apt-daily apt-daily-upgrade man-db e2scrub_all fstrim dpkg-db-backup logrotate; do
    [ -n "$(systemctl list-unit-files "$u.service" --no-legend)" ] || continue
    mkdir -p "/etc/systemd/system/$u.service.d"
    ln -sfn /usr/local/lib/roboscope/maintenance-dropin.conf \
        "/etc/systemd/system/$u.service.d/90-roboscope-maintenance.conf"
    echo "  maintenance drop-in: $u.service"
done
systemctl daemon-reload
systemctl restart systemd-journald             # picks up the journald drop-in
systemctl restart chrony                       # picks up its drop-in (serve the Zero)
# Port 80 -> the hub's 47623 (http://roboscope.local/); restart reloads the rule file.
systemctl enable roboscope-web-port80.service 2>&1 | grep -v "^Created symlink" || true
systemctl restart roboscope-web-port80.service
journalctl --flush                             # move this boot's RAM journal to disk

echo "== sshd"
if sshd -t; then
    systemctl reload ssh
    sshd -T | grep -Ei '^(passwordauthentication|permitrootlogin) '
else
    rm -f /etc/ssh/sshd_config.d/10-roboscope-keyonly.conf
    echo "sshd config invalid; removed our drop-in, sshd NOT reloaded" >&2
    exit 1
fi

echo "== bluetooth"
systemctl disable --now bluetooth.service hciuart.service 2>/dev/null || true
CFG=/boot/firmware/config.txt
reboot_needed=0
if ! grep -q '^dtoverlay=disable-bt' "$CFG"; then
    # The stock file ends in an [all] section; appending our own [all] keeps this
    # line applying to every model regardless.
    printf '\n# roboscope: Bluetooth off (deployed by provision.sh)\n[all]\ndtoverlay=disable-bt\n' >> "$CFG"
    reboot_needed=1
fi

echo "== camera link"
nmcli connection reload
# The profile binds by MAC; if the Zero is plugged in and booted, activate it now.
if ip -br link | grep -qi '02:72:62:00:00:02'; then
    nmcli -w 10 connection up roboscope-camlink >/dev/null || echo "  camera link not up yet" >&2
    ip -br -4 addr | grep 10.12.194 || true
else
    echo "  camera Zero not attached; the link comes up when it is"
fi

echo "== Wi-Fi: netplan -> NetworkManager keyfile"
# The Imager's Wi-Fi settings land in netplan (/etc/netplan/90-NM-*.yaml), and on every
# boot NetworkManager rewrites them, each write costing a `netplan generate` plus a
# systemd daemon-reload. A plain keyfile avoids that. The generated keyfile in /run
# already holds the full connection (the Wi-Fi password stays on the Pi), so copy it,
# then move the netplan files aside to /root/netplan-backup. Same UUID, so the active
# connection carries on.
shopt -s nullglob
yamls=(/etc/netplan/90-NM-*.yaml)
generated=(/run/NetworkManager/system-connections/netplan-wlan0-*.nmconnection)
if [ ${#yamls[@]} -gt 0 ] && [ ${#generated[@]} -gt 0 ]; then
    for src in "${generated[@]}"; do
        name=$(basename "$src"); dst="/etc/NetworkManager/system-connections/wifi-${name#netplan-wlan0-}"
        sed 's/^id=netplan-wlan0-/id=wifi-/' "$src" > "$dst"
        chmod 600 "$dst"
        echo "  $dst"
    done
    mkdir -p /root/netplan-backup
    mv "${yamls[@]}" /root/netplan-backup/
    rm -f /run/NetworkManager/system-connections/netplan-*.nmconnection
    nmcli connection reload
elif [ ${#yamls[@]} -gt 0 ]; then
    echo "  netplan config found but no generated Wi-Fi keyfile; left alone" >&2
fi
shopt -u nullglob

echo "== Wi-Fi: fixed address $WIFI_ADDRESS"
# A fixed LAN address, independent of the board. The router's DHCP reservations follow
# the Wi-Fi MAC, so a replacement board came up at a new address (2026-12-01). Set on
# every Wi-Fi profile except hotspot-* ones (gateway and DNS: the router; a hotspot is
# a different network, and add_wifi_host_pi.sh gives it its own fixed address). It takes effect at the next
# connection, i.e. after the reboot this asks for, so the SSH session running this
# deploy isn't cut. The address must stay outside other devices' use: keep it reserved
# (or outside the DHCP pool) on the router.
wifi_changed=0
while IFS=: read -r name type; do
    [ "$type" = 802-11-wireless ] || continue
    case "$name" in hotspot-*) continue;; esac    # own address: add_wifi_host_pi.sh
    if [ "$(nmcli -g ipv4.method connection show "$name")" != manual ] \
       || [ "$(nmcli -g ipv4.addresses connection show "$name")" != "$WIFI_ADDRESS" ]; then
        nmcli connection modify "$name" ipv4.method manual ipv4.addresses "$WIFI_ADDRESS" \
            ipv4.gateway "$WIFI_GATEWAY" ipv4.dns "$WIFI_GATEWAY"
        echo "  $name: $WIFI_ADDRESS from the next connection"
        wifi_changed=1
    fi
    # IPv6 managed by NetworkManager (method auto), as on hotspot profiles. The
    # Imager's profile had "ignore" (the kernel's own autoconfiguration), and after a
    # switch to a hotspot and back that left wlan0 with no IPv6 at all: roboscope.local
    # then had no AAAA record and macOS waited 5 s for one on every lookup (2026-12-04).
    if [ "$(nmcli -g ipv6.method connection show "$name")" != auto ]; then
        nmcli connection modify "$name" ipv6.method auto
        echo "  $name: IPv6 auto from the next connection"
        wifi_changed=1
    fi
done < <(nmcli -t -f NAME,TYPE connection show)
if [ $wifi_changed -eq 1 ]; then reboot_needed=1; fi

echo "== user setup ($PI_USER): uv, SSH key"
HOME_DIR=$(getent passwd "$PI_USER" | cut -d: -f6)
if [ ! -x "$HOME_DIR/.local/bin/uv" ]; then
    # Astral's documented installer; puts uv and uvx in ~/.local/bin.
    sudo -u "$PI_USER" -H sh -c 'curl -LsSf https://astral.sh/uv/install.sh | sh' >/dev/null
fi
sudo -u "$PI_USER" -H "$HOME_DIR/.local/bin/uv" --version
if [ ! -f "$HOME_DIR/.ssh/id_ed25519" ]; then
    sudo -u "$PI_USER" -H ssh-keygen -q -t ed25519 -N '' -C "$PI_USER@$(hostname)" \
        -f "$HOME_DIR/.ssh/id_ed25519"
fi
echo "  key: $(cat "$HOME_DIR/.ssh/id_ed25519.pub")"
# Linger keeps the user's systemd manager running from boot, so user services (the
# camera hub) run without a login, and SSH logins don't wait for it to start.
loginctl enable-linger "$PI_USER"
uid=$(id -u "$PI_USER")
for _ in $(seq 1 20); do [ -S "/run/user/$uid/bus" ] && break; sleep 0.5; done
sudo -u "$PI_USER" XDG_RUNTIME_DIR="/run/user/$uid" systemctl --user daemon-reload
sudo -u "$PI_USER" XDG_RUNTIME_DIR="/run/user/$uid" systemctl --user enable roboscope-camera.service 2>&1 | grep -v "^Created symlink" || true

# No unattended-upgrade dry run here any more: on the Zero it downloads over Wi-Fi and
# took minutes (2026-11-27). To check what would be upgraded, run on the Pi:
#   sudo unattended-upgrade --dry-run

# A newer kernel of the running flavour (e.g. -rpi-v8) installed means a reboot is due.
# The image ships several kernel flavours side by side, so compare within the flavour.
running=$(uname -r)
newest=$(ls /lib/modules | grep -- "-${running##*-}\$" | sort -V | tail -1)
if [ $reboot_needed -eq 1 ] || [ -f /var/run/reboot-required ] \
   || [ "$running" != "$newest" ]; then
    echo "REBOOT NEEDED"
fi
echo "provision done"
