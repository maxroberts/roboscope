#!/bin/bash
# Open the telescope interface (camera, mount, Pi status) and the IMU page in a browser,
# from any machine with an SSH key on the host Pi.
# Needs only ssh (not the repo or uv), so it suits a second computer. It prints the
# page's URL and opens it in this machine's browser (`open` on macOS, `xdg-open` on
# Linux; `--no-browser` skips that). When shared on the LAN (the default) that URL is
# this machine's LAN address, e.g. http://192.168.0.50:47623/, which works the same from
# this machine, from a remote-desktop viewer and from any other computer on the LAN
# (user's choice, 2026-12-01: 127.0.0.1 confused which machine was meant).
#
# Usually not needed any more: since 2026-12-04 the camera hub serves the network
# itself at http://roboscope.local/ (port 80 redirected to 47623). This script is the
# SSH route, for when only SSH reaches the 3B+.
# The camera hub (roboscope-camera.service on the host Pi, 3B+) listens on port 47623
# (all its addresses, loopback included). It gets frames from the camera Zero over the USB link and
# renders the preview itself. This script opens one SSH local port forward:
#     this machine 0.0.0.0:47623 -> 3B+ (Wi-Fi) -> hub on 127.0.0.1:47623
# so nothing touches the Zero's Wi-Fi. It waits until the forward is up, prints and
# opens the URL (the LAN one when shared, http://127.0.0.1:47623/ with --private), and
# keeps the tunnel open until Ctrl-C (or until SSH drops). Everything the hub serves comes through the same forward,
# including the tube IMU page at /imu; both URLs are printed.
#
# By default the forward listens on all interfaces, so other computers on the LAN can
# open http://<this machine's IP>:47623/ and .../imu (printed at start) with no SSH key
# or script. While it runs, ANYONE on the LAN can view the camera and IMU, change camera
# settings, and steer the mount from the Mount panel (when the hub runs with --mount, as
# its unit does): the pages have no login. Closing the script closes it. The user chose
# this default (2026-11-26). `--private` listens on loopback only. macOS may ask once
# whether to allow incoming connections for ssh. With the repo, `uv run python
# scripts/camera_view.py` opens the same shared tunnel (also `--private`).
#
# Usage: scripts/camera_view_via_host.sh [--private] [--no-browser] [host_pi] [local_port]
#   --private     listen on this machine's loopback only (no LAN access)
#   --no-browser  only print the URL
#   host_pi     the 3B+ (default roboscope.local)
#   local_port  default 47623 (= roboscope.camera.client.PORT); change it if another
#               camera view already holds that port
# Needs: this machine's SSH key authorized on the 3B+, and the 3B+'s host key known here
# (run `ssh max@<host_pi> true` once and accept it).
set -euo pipefail

BIND=0.0.0.0                         # open to the LAN by default; see above
BROWSER=1
while [ $# -gt 0 ]; do
    case "$1" in
        --private) BIND=127.0.0.1; shift ;;
        --no-browser) BROWSER=0; shift ;;
        *) break ;;
    esac
done
HOST_PI=${1:-roboscope.local}
LPORT=${2:-47623}
REMOTE_PORT=47623                    # roboscope.camera.client.PORT
USER_ON_PI=${USER_ON_PI:-max}
URL="http://127.0.0.1:$LPORT/"

if nc -z 127.0.0.1 "$LPORT" 2>/dev/null; then
    echo "port $LPORT is already in use on this machine (another camera view?)." >&2
    echo "Close it, or pass another port: $0 $HOST_PI 47624" >&2
    exit 1
fi

echo "tunnel: this machine:$LPORT -> $HOST_PI -> camera hub"
ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ConnectTimeout=8 \
    -o ServerAliveInterval=10 -o ServerAliveCountMax=3 \
    -L "$BIND:$LPORT:127.0.0.1:$REMOTE_PORT" "$USER_ON_PI@$HOST_PI" &
SSH_PID=$!
# Close the tunnel however the script ends (Ctrl-C, kill, or error).
trap 'kill "$SSH_PID" 2>/dev/null || true' EXIT INT TERM

# Wait up to 20 s for the forward to accept connections.
for _ in $(seq 1 40); do
    if ! kill -0 "$SSH_PID" 2>/dev/null; then
        echo "ssh exited; check that $HOST_PI is up and its host key is known" >&2
        echo "(ssh max@$HOST_PI true), and that roboscope-camera runs there." >&2
        exit 1
    fi
    nc -z 127.0.0.1 "$LPORT" 2>/dev/null && break
    sleep 0.5
done
nc -z 127.0.0.1 "$LPORT" 2>/dev/null || { echo "tunnel did not come up within 20 s" >&2; exit 1; }

if [ "$BIND" = 0.0.0.0 ]; then
    # This machine's LAN address: the interface of the default route. If it can't be
    # found, fall back to the loopback URL (still works on this machine).
    ifc=$(route -n get default 2>/dev/null | awk '/interface:/{print $2}')
    ip=$( (ipconfig getifaddr "$ifc" || hostname -I | cut -d" " -f1) 2>/dev/null || true)
    [ -n "$ip" ] && URL="http://$ip:$LPORT/"
fi
echo "telescope interface: $URL  tube IMU: ${URL}imu  (Ctrl-C to close)"
if [ "$BIND" = 0.0.0.0 ]; then
    echo "  SHARED on the LAN: no login; anyone on the LAN can change camera settings and"
    echo "  steer the mount"
fi
if [ $BROWSER -eq 1 ]; then
    if command -v open >/dev/null; then open "$URL"
    elif command -v xdg-open >/dev/null; then xdg-open "$URL" >/dev/null 2>&1 || true
    fi
fi
wait "$SSH_PID"
