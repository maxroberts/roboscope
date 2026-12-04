#!/bin/bash
# Add a Wi-Fi network (e.g. a phone's hotspot) to the host Pi 3B+, preferred over home.
#
# Run from the Mac. Asks on the terminal for the network's name (SSID) and password, and
# for the Pi's sudo password (or reads the three, one per line, from stdin when not run
# from a terminal). It then writes the NetworkManager keyfile
# /etc/NetworkManager/system-connections/hotspot-<SSID>.nmconnection on the Pi (root,
# mode 600) and reloads NetworkManager. The profile:
#   - has the fixed address HOTSPOT_ADDRESS (172.20.10.14/28; gateway and DNS the
#     phone, 172.20.10.1). That is an iPhone hotspot's network, as measured on the
#     user's phone 2026-12-04 (it handed out 172.20.10.5/28 by DHCP, counting up from
#     .2), so .14, the top of the range, is unlikely to clash. Other phones may use
#     other ranges: then edit these values (or set ipv4 method=auto) first. The home
#     profile is pinned separately, to 192.168.0.197, by hardware/host_pi/provision.sh,
#     which leaves profiles named hotspot-* alone, so redeploying doesn't change this one;
#   - has autoconnect-priority 10 (the home profile has 0), so when both networks are
#     in range at boot, or when the Pi is choosing a network after losing one, it joins
#     this one. NetworkManager doesn't leave a working connection on its own because a
#     higher-priority network appears; `nmcli connection up hotspot-<SSID>` switches now.
# Re-running with the same SSID replaces the profile (e.g. a new password).
#
# Why a script and not a file in hardware/host_pi/rootfs: the SSID and password are
# personal, so they stay out of the repo. The password travels to the Pi only over SSH
# on stdin (never as a command-line argument), and is kept only in that root-only
# keyfile (as the home network's password already is) after a few milliseconds in a
# private temp file.
#
# Usage: scripts/add_wifi_host_pi.sh [host]   (default roboscope.local)
set -euo pipefail
HOST=${1:-roboscope.local}
USER_ON_PI=${USER_ON_PI:-max}
HOTSPOT_ADDRESS=172.20.10.14/28   # see the header: an iPhone hotspot's range
HOTSPOT_GATEWAY=172.20.10.1       # the phone (also its DNS)
if [ -t 0 ]; then
    read -rp "Wi-Fi network name (SSID): " SSID
    read -rsp "Wi-Fi password: " PSK; echo
    read -rsp "sudo password for the Pi: " PW; echo
else
    read -r SSID; read -r PSK; read -r PW
fi
[ -n "$SSID" ] || { echo "empty SSID" >&2; exit 1; }
[ ${#PSK} -ge 8 ] || { echo "WPA passwords are at least 8 characters" >&2; exit 1; }
case "$SSID" in */*) echo "SSIDs with / aren't supported (file name)" >&2; exit 1;; esac
NAME="hotspot-$SSID"
# Everything goes over stdin: the sudo password, the profile name, then the keyfile.
# So neither password appears in a process list on the Pi, and the name never passes
# through a shell command line (SSIDs like "Max's iPhone"). On the Pi the keyfile is
# staged in a mktemp file (mode 600, the login user's), installed as root, then deleted.
{
    printf '%s\n%s\n' "$PW" "$NAME"
    cat <<EOF
[connection]
id=$NAME
type=wifi
autoconnect=true
autoconnect-priority=10

[wifi]
mode=infrastructure
ssid=$SSID

[wifi-security]
key-mgmt=wpa-psk
psk=$PSK

[ipv4]
method=manual
address1=$HOTSPOT_ADDRESS,$HOTSPOT_GATEWAY
dns=$HOTSPOT_GATEWAY;

[ipv6]
method=auto
EOF
} | ssh "$USER_ON_PI@$HOST" '
    read -r P; read -r N
    F="/etc/NetworkManager/system-connections/$N.nmconnection"
    T=$(mktemp); trap "rm -f \"\$T\"" EXIT    # mode 600, owner the login user
    cat > "$T"                                     # the keyfile: the rest of stdin
    echo "$P" | sudo -S -p "" install -m 600 -o root -g root "$T" "$F" || exit 1
    echo "$P" | sudo -S -p "" nmcli connection reload
    if nmcli -t -f NAME,AUTOCONNECT-PRIORITY connection show | grep -F -- "$N"; then
        echo "added; joined at the next boot or network change"
    else
        echo "NetworkManager did not load the profile" >&2; exit 1
    fi'
