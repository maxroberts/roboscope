#!/bin/bash
# Upgrade the OS packages on both Pis (host 3B+ and camera Zero), when the user chooses.
#
# Automatic upgrades are off on both Pis (hardware/*/rootfs/etc/apt/apt.conf.d/
# 20auto-upgrades, since 2026-11-29): they ran right after power-up, while the user was
# working. This script is the replacement. On each Pi it runs `apt-get update` and then
# `unattended-upgrade` (same policy as before: Debian, Debian-Security and the Raspberry
# Pi origins, per 52roboscope-unattended-upgrades; no automatic reboot), then touches
# /var/lib/roboscope/last-os-upgrade. That stamp drives the "N days since the last OS
# upgrade" reminder at SSH login (upgrade-age.py) and on the camera page.
#
# The Zero is reached through the 3B+ (ssh -J, over the USB link), so the Mac doesn't
# need to resolve it, but the Zero still downloads over its own Wi-Fi. It asks for the
# sudo password once (same on both Pis) or reads it from stdin when not run from a
# terminal; the password stays in a shell variable and is never written to a file.
# Moves nothing. Packages being upgraded can briefly slow the camera; run it when the
# telescope is idle. Prints "REBOOT NEEDED on <host>" when a Pi asks for one.
#
# Usage: scripts/upgrade_pis.sh [host_pi] [camera_host]
#        (defaults roboscope.local and 10.12.194.1, the Zero's USB address)
# Exit status: 0 if both Pis upgraded, 1 if either failed (the other is still tried).
set -uo pipefail
HOST=${1:-roboscope.local}
CAMERA=${2:-10.12.194.1}
USER_ON_PI=${USER_ON_PI:-max}

if [ -t 0 ]; then
    read -rsp "sudo password for the Pis: " PW; echo
else
    read -r PW
fi

# Runs as root on the Pi. Waits up to 15 min for the dpkg lock (another apt run).
REMOTE='set -e
export DEBIAN_FRONTEND=noninteractive
apt-get -o DPkg::Lock::Timeout=900 -q update
unattended-upgrade -v
mkdir -p /var/lib/roboscope
touch /var/lib/roboscope/last-os-upgrade
echo "upgrade done on $(hostname)"
if [ -f /var/run/reboot-required ]; then echo "REBOOT NEEDED on $(hostname)"; fi'

status=0
upgrade() {     # $1: label; rest: ssh arguments up to and including user@host
    local label=$1; shift
    echo "== $label"
    if ! printf '%s\n' "$PW" | ssh -o BatchMode=yes "$@" "sudo -S -p '' sh -c '$REMOTE'"; then
        echo "UPGRADE FAILED on $label" >&2
        status=1
    fi
}
upgrade "host Pi ($HOST)" "$USER_ON_PI@$HOST"
upgrade "camera Zero ($CAMERA via $HOST)" -J "$USER_ON_PI@$HOST" "$USER_ON_PI@$CAMERA"
exit $status
