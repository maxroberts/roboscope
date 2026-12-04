#!/bin/bash
# Configure the roboscope camera Pi (Pi Zero W, Raspberry Pi OS Lite 32-bit, Trixie).
#
# Runs ON the Pi as root, from the folder deploy_camera_pi.sh copies over (the folder
# holding this script and rootfs/). Don't run it by hand on the Mac.
# Idempotent: safe to re-run after any edit in the repo.
#
# What it does:
#   1. Installs the packages roboscope needs on the Pi (unattended-upgrades and the
#      camera stack: python3-picamera2, numpy, simplejpeg), waiting up to 15 min for
#      the dpkg lock if maintenance holds it.
#   2. Copies rootfs/ over / (owner root; mode 644, or 600 for NetworkManager
#      keyfiles). Every file there says it is deployed from the repo. The files are:
#      - etc/ssh/sshd_config.d/10-roboscope-keyonly.conf: key-only SSH, no root login.
#      - etc/apt/apt.conf.d/20auto-upgrades: automatic apt update and upgrade off (scripts/upgrade_pis.sh upgrades).
#      - etc/update-motd.d/95-roboscope-upgrade-age + usr/local/lib/roboscope/
#        upgrade-age.py: "N days since the last OS upgrade" at each SSH login.
#      - usr/local/sbin/roboscope-os-upgrade (mode 755): the OS upgrade itself, run by
#        the telescope interface's button (through the hub) and scripts/upgrade_pis.sh. Plus
#        /etc/sudoers.d/roboscope-os-upgrade (written here, not in rootfs, for the
#        login user; checked with visudo first): that user may run this one command
#        as root without a password.
#      - etc/apt/apt.conf.d/52roboscope-unattended-upgrades: allow Raspbian/RPi origins
#        (the policy of upgrade_pis.sh, which runs unattended-upgrade).
#      - etc/systemd/system/roboscope-camera.service: the camera server.
#      - USB gadget link to the host computer (USB Ethernet over the Zero's data port):
#        etc/udev/rules.d/87-roboscope-gadget-load.rules (load g_ether once the USB
#        controller exists and bring usb0 up at once: opening usb0 late after a cold
#        power-up often left the link one-way; see that rule),
#        etc/udev/rules.d/88-roboscope-usb0-up-early.rules (usb0 up as soon as it
#        appears, for any other load path such as the watchdog's reload),
#        etc/modprobe.d/g_ether.conf (fixed MACs),
#        etc/NetworkManager/system-connections/roboscope-usb0.nmconnection (static
#        10.12.194.1/28), etc/systemd/system/roboscope-usb-dhcp.service (gives the
#        host 10.12.194.2, no gateway), etc/udev/rules.d/86-roboscope-usb0-managed.rules
#        (NetworkManager ignores gadget interfaces unless told otherwise).
#        etc/systemd/system/roboscope-usb-watchdog.service runs
#        usr/local/lib/roboscope/usb-link-watchdog.sh, which reloads g_ether when the
#        host stops reaching the Pi (a safety net; the one-way link it was written for
#        is fixed by rule 87).
#      - etc/systemd/timesyncd.conf.d/90-roboscope.conf: take the time from the host
#        Pi (10.12.194.2, chrony) over the USB link first, then Debian's pool, so the
#        clock is right away from home (no Wi-Fi network there). timesyncd is
#        restarted here.
#      - etc/NetworkManager/conf.d/90-roboscope-wifi-powersave.conf: Wi-Fi power save
#        off (with it on, Wi-Fi pings averaged 1.6 s).
#      - Faster boot: etc/rpi/swap.conf.d/90-roboscope.conf (zram only, no swap file),
#        etc/cloud/cloud-init.disabled (cloud-init only matters on a fresh card).
#      - OS maintenance yields to the telescope: usr/local/lib/roboscope/
#        maintenance-dropin.conf, linked into the .d folder of each maintenance unit
#        (apt-daily, apt-daily-upgrade, man-db, e2scrub_all, fstrim, dpkg-db-backup,
#        logrotate). Each run is skipped while the camera server is not idle
#        (maintenance-ok.py, which fails open), and runs at the lowest CPU and disk
#        priority otherwise.
#   3. Validates the sshd config before reloading sshd (a broken config is removed, so
#      SSH is never left unable to start).
#   4. Disables Bluetooth (service off now; dtoverlay=disable-bt from the next boot).
#   5. USB gadget: turns off the stock rpi-usb-gadget setup if it is on (its "shared"
#      mode enables IP forwarding + NAT), adds dtoverlay=dwc2,dr_mode=peripheral, and
#      enables roboscope-usb-dhcp.service and roboscope-usb-watchdog.service. The link
#      comes up from the next boot.
#   5b. I2C for the tube IMU (documentation/hardware_plan_imu.md): dtparam=i2c_arm=on
#      (from the next boot), i2c-dev loaded now and at boot
#      (/etc/modules-load.d/roboscope-i2c.conf), i2c-tools for `i2cdetect -y 1`, and
#      the login user in group i2c. The camera server samples the IMU (imu.py).
#   6. Moves the Wi-Fi connection out of netplan into a NetworkManager keyfile (see the
#      comment at that step: it cost ~55 s of every boot), then gives Wi-Fi the fixed
#      address WIFI_ADDRESS (192.168.0.223), whatever the board, from the next boot.
#   7. Turns on systemd "linger" for the login user ($SUDO_USER, normally max), so their
#      user manager keeps running between SSH sessions. Without it, the first login
#      after a gap started user@1000.service from scratch (3.1 s, >4 s CPU on the Zero),
#      and the camera tunnel's first request waited ~5-7 s for it (2026-11-26).
#   8. Installs the camera server code (staged roboscope_camera/ → /opt/roboscope) and
#      (re)starts roboscope-camera.service (unit in rootfs/etc/systemd/system).
# Reboot is left to the caller; the script prints whether one is needed.
# Run it over Wi-Fi, not over the USB link: step 5 can drop the USB link mid-run.
set -euo pipefail
cd "$(dirname "$0")"
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive
# Fixed Wi-Fi address of this Pi (step 6) and the router (gateway and DNS).
WIFI_ADDRESS=192.168.0.223/24
WIFI_GATEWAY=192.168.0.1

echo "== packages"
# Camera stack from apt, not pip/uv: picamera2 binds to the system libcamera, and
# armv6 wheels for numpy etc. would have to be compiled on the Zero. No recommends:
# they pull in Qt/GUI preview packages.
# Wait up to 15 min for the dpkg lock: maintenance (e.g. unattended-upgrade) may be
# running, often just after boot while the camera is idle.
apt-get -o DPkg::Lock::Timeout=900 install -y -q --no-install-recommends unattended-upgrades \
    python3-picamera2 python3-numpy python3-simplejpeg i2c-tools >/dev/null

echo "== USB gadget: stock setup off"
# rpi-usb-gadget (preinstalled on Trixie) is replaced by our files. Its `off` removes its
# NetworkManager profiles, ICS watcher, modules-load file and the dwc2 overlay line; we
# add our own versions below. Run before installing rootfs so it can't remove ours.
if [ -f /etc/modules-load.d/usb-gadget.conf ] \
   || systemctl -q is-enabled rpi-usb-gadget-ics.service 2>/dev/null; then
    rpi-usb-gadget off >/dev/null
fi

echo "== config files"
# Files are listed relative to rootfs/ and installed at the same path under /.
(cd rootfs && find . -type f) | while read -r f; do
    mode=644
    case "$f" in
        */NetworkManager/system-connections/*) mode=600 ;;
        */update-motd.d/*) mode=755 ;;                 # run at each SSH login
        */sbin/*) mode=755 ;;                          # roboscope-os-upgrade
    esac
    install -D -o root -g root -m "$mode" "rootfs/$f" "/${f#./}"
    echo "  /${f#./}"
done
# The login user may run roboscope-os-upgrade (and only that) as root without a
# password: the telescope interface's upgrade button and upgrade_pis.sh use it. Checked with
# visudo before it goes live, since a broken sudoers file would lock out sudo.
rule="${SUDO_USER:-max} ALL=(root) NOPASSWD: /usr/local/sbin/roboscope-os-upgrade"
printf '# Deployed by roboscope provision.sh; edit it there.\n%s\n' "$rule" > /etc/sudoers.d/.roboscope-os-upgrade.new
if visudo -cqf /etc/sudoers.d/.roboscope-os-upgrade.new; then
    install -o root -g root -m 440 /etc/sudoers.d/.roboscope-os-upgrade.new /etc/sudoers.d/roboscope-os-upgrade
    echo "  /etc/sudoers.d/roboscope-os-upgrade"
else
    echo "sudoers rule invalid; not installed" >&2
fi
rm -f /etc/sudoers.d/.roboscope-os-upgrade.new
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
systemctl restart systemd-timesyncd    # picks up its drop-in (time from the host Pi)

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
    # The stock file ends in an [all] section, so a line appended there applies to
    # every model.
    printf '\n# roboscope: Bluetooth off (deployed by provision.sh)\n[all]\ndtoverlay=disable-bt\n' >> "$CFG"
    reboot_needed=1
fi

echo "== USB gadget: roboscope setup"
# g_ether is loaded by udev rule 87 once the USB controller exists. Remove the earlier
# modules-load.d file, which loaded it before the controller was ready.
rm -f /etc/modules-load.d/roboscope-usb-gadget.conf
# Peripheral mode for the Zero's USB data port (the one nearest the mini-HDMI).
if ! grep -q '^dtoverlay=dwc2,dr_mode=peripheral' "$CFG"; then
    printf '\n# roboscope: USB gadget link to the host (deployed by provision.sh)\n[all]\ndtoverlay=dwc2,dr_mode=peripheral\n' >> "$CFG"
    reboot_needed=1
fi
systemctl enable roboscope-usb-dhcp.service >/dev/null 2>&1
systemctl restart roboscope-usb-dhcp.service

echo "== I2C for the tube IMU"
if ! grep -q '^dtparam=i2c_arm=on' "$CFG"; then
    printf '\n# roboscope: I2C for the tube IMU (deployed by provision.sh)\n[all]\ndtparam=i2c_arm=on\n' >> "$CFG"
    reboot_needed=1
fi
echo i2c-dev > /etc/modules-load.d/roboscope-i2c.conf
modprobe i2c-dev || true
groupadd -f i2c
usermod -aG i2c "${SUDO_USER:-max}"
systemctl enable roboscope-usb-watchdog.service >/dev/null 2>&1
systemctl restart roboscope-usb-watchdog.service
nmcli connection reload
# Apply the udev rule that lets NetworkManager manage usb0 (it ignores gadget
# interfaces by default), then bring usb0 up now if the gadget is already loaded
# (otherwise both happen at the next boot).
udevadm control --reload
if [ -e /sys/class/net/usb0 ]; then
    udevadm trigger --action=change /sys/class/net/usb0
    udevadm settle
    sleep 2                                 # NetworkManager reacts asynchronously
    nmcli -w 10 connection up roboscope-usb0 >/dev/null || echo "  usb0 not up yet" >&2
fi

echo "== Wi-Fi: power save off"
# Global conf.d settings are read on reload; the active connection picks them up the next
# time it (re)activates, at the latest at the next boot.
nmcli general reload conf

echo "== Wi-Fi: netplan -> NetworkManager keyfile"
# The Imager's Wi-Fi settings land in netplan (/etc/netplan/90-NM-*.yaml). On every boot
# NetworkManager rewrote those files, and each write ran `netplan generate` plus a
# systemd daemon-reload, which takes ~13 s on the Zero: 4 of them added ~55 s to boot
# (measured 2026-11-25). A plain keyfile in /etc/NetworkManager avoids that. The
# generated keyfile in /run already holds the full connection (including the Wi-Fi
# password, which stays on the Pi), so copy it, then move the netplan files aside to
# /root/netplan-backup. Same UUID, so the active connection carries on.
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
    echo "  netplan Wi-Fi config found but no generated keyfile; left alone" >&2
fi
shopt -u nullglob

echo "== Wi-Fi: fixed address $WIFI_ADDRESS"
# A fixed LAN address, independent of the board. The router's DHCP reservations follow
# the Wi-Fi MAC, so a replacement board came up at a new address (2026-12-01). Set on
# every Wi-Fi profile (gateway and DNS: the router). It takes effect at the next
# connection, i.e. after the reboot this asks for, so the SSH session running this
# deploy isn't cut. The address must stay outside other devices' use: keep it reserved
# (or outside the DHCP pool) on the router.
wifi_changed=0
while IFS=: read -r name type; do
    [ "$type" = 802-11-wireless ] || continue
    if [ "$(nmcli -g ipv4.method connection show "$name")" != manual ] \
       || [ "$(nmcli -g ipv4.addresses connection show "$name")" != "$WIFI_ADDRESS" ]; then
        nmcli connection modify "$name" ipv4.method manual ipv4.addresses "$WIFI_ADDRESS" \
            ipv4.gateway "$WIFI_GATEWAY" ipv4.dns "$WIFI_GATEWAY"
        echo "  $name: $WIFI_ADDRESS from the next connection"
        wifi_changed=1
    fi
done < <(nmcli -t -f NAME,TYPE connection show)
if [ $wifi_changed -eq 1 ]; then reboot_needed=1; fi

echo "== linger"
loginctl enable-linger "${SUDO_USER:-max}"
loginctl show-user "${SUDO_USER:-max}" -p Linger

echo "== camera server"
# Code: src/roboscope/camera from the repo, staged by deploy_camera_pi.sh as
# roboscope_camera/ (it uses relative imports, so the package name doesn't matter).
if [ -d roboscope_camera ]; then
    rm -rf /opt/roboscope/roboscope_camera
    mkdir -p /opt/roboscope
    cp -r roboscope_camera /opt/roboscope/
    chown -R root:root /opt/roboscope
    chmod -R u=rwX,go=rX /opt/roboscope
    systemctl daemon-reload
    systemctl enable roboscope-camera.service >/dev/null 2>&1
    systemctl restart roboscope-camera.service
    sleep 5
    systemctl is-active roboscope-camera.service \
        || journalctl -u roboscope-camera.service -n 20 --no-pager
fi

# No unattended-upgrade dry run here any more: on the Zero it downloads over Wi-Fi and
# took minutes (2026-11-27). To check what would be upgraded, run on the Pi:
#   sudo unattended-upgrade --dry-run

# A newer kernel of the running flavour (e.g. -rpi-v6) installed means a reboot is due.
# The image ships v6/v7/v8 kernels side by side, so compare within the flavour only.
running=$(uname -r)
newest=$(ls /lib/modules | grep -- "-${running##*-}\$" | sort -V | tail -1)
if [ $reboot_needed -eq 1 ] || [ -f /var/run/reboot-required ] \
   || [ "$running" != "$newest" ]; then
    echo "REBOOT NEEDED"
fi
echo "provision done"
