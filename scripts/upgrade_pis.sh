#!/bin/bash
# Upgrade the OS packages on both Pis (host 3B+ and camera Zero), when the user chooses.
#
# Automatic upgrades are off on both Pis (hardware/*/rootfs/etc/apt/apt.conf.d/
# 20auto-upgrades, since 2026-11-29): they ran right after power-up, while the user was
# working. This script and the telescope interface's "Upgrade OS" button replace them. Both run
# /usr/local/sbin/roboscope-os-upgrade (hardware/*/rootfs) on each Pi through sudo -n:
# the provisioning gives the login user a passwordless sudoers rule for that one
# command, so no password is asked. Here it runs in the foreground (`run`), printing the
# output: apt-get update, then unattended-upgrade (Debian, Debian-Security and the
# Raspberry Pi origins, per 52roboscope-unattended-upgrades; no automatic reboot). On
# success it touches /var/lib/roboscope/last-os-upgrade, which drives the "N days since
# the last OS upgrade" reminder at SSH login (upgrade-age.py) and on the telescope interface.
# A Pi provisioned before the rule existed (2026-11-29) fails with "a password is
# required": re-run its deploy script first.
#
# One Pi after the other; the Zero is reached through the 3B+ (ssh -J, over the USB
# link), so the Mac doesn't need to resolve it, but it still downloads over its own
# Wi-Fi. A foreground run stops if the SSH connection drops; the page's button runs it
# in the background instead. If an upgrade is already running on a Pi (e.g. from the
# page), that Pi reports so and counts as failed here. Moves nothing. Packages being
# upgraded can briefly slow the camera; run it when the telescope is idle. Prints
# "REBOOT NEEDED on <host>" when a Pi asks for one.
#
# Usage: scripts/upgrade_pis.sh [host_pi] [camera_host]
#        (defaults roboscope.local and 10.12.194.1, the Zero's USB address)
# Exit status: 0 if both Pis upgraded, 1 if either failed (the other is still tried).
set -uo pipefail
HOST=${1:-roboscope.local}
CAMERA=${2:-10.12.194.1}
USER_ON_PI=${USER_ON_PI:-max}

status=0
upgrade() {     # $1: label; rest: ssh arguments up to and including user@host
    local label=$1; shift
    echo "== $label"
    if ! ssh -n -o BatchMode=yes "$@" "sudo -n /usr/local/sbin/roboscope-os-upgrade run"; then
        echo "UPGRADE FAILED on $label" >&2
        status=1
    fi
}
upgrade "host Pi ($HOST)" "$USER_ON_PI@$HOST"
upgrade "camera Zero ($CAMERA via $HOST)" -J "$USER_ON_PI@$HOST" "$USER_ON_PI@$CAMERA"
exit $status
