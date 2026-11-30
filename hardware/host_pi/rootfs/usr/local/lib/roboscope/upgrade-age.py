"""Print how long ago this Pi's OS packages were last upgraded, as a reminder at SSH login.

Summary:
    Deployed from the roboscope repo (hardware/{camera_pi,host_pi}/rootfs, identical
    copies); edit it there, not on the Pi. Automatic upgrades are off on both Pis
    (etc/apt/apt.conf.d/20auto-upgrades), so upgrades happen only when the user starts
    one (the telescope interface's "Upgrade OS" button or scripts/upgrade_pis.sh, both running
    /usr/local/sbin/roboscope-os-upgrade), and this reminds them to.

Details:
    Reads the modification time of STAMP (env ROBOSCOPE_UPGRADE_STAMP overrides it,
    for the tests), which roboscope-os-upgrade touches after a
    successful upgrade. Prints one line: "N days since the last OS upgrade", prefixed
    with "WARNING:" when that is more than WARN_DAYS or no upgrade has been recorded.
    Run by /etc/update-motd.d/95-roboscope-upgrade-age, so it shows at every SSH login.
    The telescope interface shows the same reminder (roboscope.camera.server.os_upgrade_days,
    the same STAMP path and WARN_DAYS). Python 3 stdlib only. Always exits 0, so it
    can't break a login.
"""

import os
import time

STAMP = os.environ.get("ROBOSCOPE_UPGRADE_STAMP", "/var/lib/roboscope/last-os-upgrade")
WARN_DAYS = 30

try:
    days = (time.time() - os.path.getmtime(STAMP)) / 86400
except OSError:
    print("WARNING: no OS upgrade recorded on this Pi; use the telescope interface's Upgrade OS button or scripts/upgrade_pis.sh")
else:
    line = f"{days:.0f} days since the last OS upgrade (Upgrade OS button or scripts/upgrade_pis.sh)"
    print(("WARNING: " + line) if days > WARN_DAYS else line)
