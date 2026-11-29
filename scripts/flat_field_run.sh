#!/bin/bash
# Flat-field calibration of the camera's colour shading: capture (run from the Mac).
#
# MOVES THE MOUNT (small offsets) and stops the camera server on the Zero for a few
# minutes (no live view meanwhile). For each offset in a 4x4 grid (az -0.3..+0.3 deg,
# alt -0.2..+0.2 deg, snake order) it moves the mount through the 3B+'s camera hub
# (scripts/flat_field_move.py, guarded to 0.5 deg from the start), then captures raw
# frames on the Zero (scripts/flat_field_capture.py). Afterwards, also after a failure
# or Ctrl-C, it moves the mount back to the start and restarts the camera server.
# The scene should be bright and in view; its texture averages out across positions
# because the offsets move it by up to about a frame. Then copy the captures and fit:
#   mkdir -p data/flat_field_<date> && scp '<camera>:/tmp/ff_*.npz' data/flat_field_<date>/
#   uv run python scripts/flat_field_fit.py data/flat_field_<date>
#
# Asks for the sudo password once (same on both Pis), or reads it from stdin when not
# run from a terminal; it stays in a shell variable. Needs the hub running with the
# mount connected and calibrated.
# Usage: scripts/flat_field_run.sh [host_pi] [camera_host]
#        (defaults roboscope.local and roboscopeCam.local; IPs work too)
set -uo pipefail
HOST=${1:-roboscope.local}
CAMERA=${2:-roboscopeCam.local}
USER_ON_PI=${USER_ON_PI:-max}
DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -t 0 ]; then read -rsp "sudo password for the camera Pi: " PW; echo; else read -r PW; fi

scp -q "$DIR/flat_field_move.py" "$USER_ON_PI@$HOST:/tmp/" || exit 1
scp -q "$DIR/flat_field_capture.py" "$USER_ON_PI@$CAMERA:/tmp/" || exit 1
ssh -n "$USER_ON_PI@$HOST" 'rm -f /tmp/ff_start.json'
printf '%s\n' "$PW" | ssh "$USER_ON_PI@$CAMERA" \
    'read -r P; echo "$P" | sudo -S -p "" systemctl stop roboscope-camera && rm -f /tmp/ff_*.npz' || exit 1
cleanup() {
    ssh -n "$USER_ON_PI@$HOST" 'python3 /tmp/flat_field_move.py 0 0'
    printf '%s\n' "$PW" | ssh "$USER_ON_PI@$CAMERA" \
        'read -r P; echo "$P" | sudo -S -p "" systemctl start roboscope-camera; sleep 2; systemctl is-active roboscope-camera'
}
trap cleanup EXIT
i=0; ok=1
for alt in -0.2 -0.067 0.067 0.2; do
    if [ $((i % 2)) -eq 0 ]; then azs=(-0.3 -0.1 0.1 0.3); else azs=(0.3 0.1 -0.1 -0.3); fi
    for az in "${azs[@]}"; do
        ssh -n "$USER_ON_PI@$HOST" "python3 /tmp/flat_field_move.py $az $alt" || { ok=0; break 2; }
        ssh -n "$USER_ON_PI@$CAMERA" "python3 /tmp/flat_field_capture.py a${az}_e${alt} 2>&1 | grep -E '^a|Error'" \
            || { ok=0; break 2; }
    done
    i=$((i + 1))
done
echo "grid complete: $ok (1 = all 16 positions captured)"
[ "$ok" = 1 ]
