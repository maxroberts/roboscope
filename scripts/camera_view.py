"""Open the telescope interface (camera view, mount, Pi status) in a browser, through an SSH tunnel.

Details:
    Usually not needed any more: the camera hub (roboscope.camera.server with --source
    remote, the host Pi's roboscope-camera.service) serves the network itself at
    http://roboscope.local/ (since 2026-12-04). This script is the SSH route, for when
    only SSH reaches the 3B+, and the way to run the synthetic preview. It opens an SSH
    port forward to the hub (`-L 0.0.0.0:47623:127.0.0.1:47623
    max@roboscope.local`, key auth; the local port can be changed with `--port`), prints
    and opens the page's URL, and keeps the tunnel up until Ctrl-C. `--host` reaches
    another server instead, e.g. the Zero's own (`--host roboscopeCam.local`) for
    debugging. The page shows the stream, exposure/gain/mode and display settings, star
    locate, and snapshot/raw downloads.

    `--synthetic` instead runs a local server with the simulated camera, a simulated
    mount (the page's Mount panel then works against SimulatedController), a
    simulated IMU (the /imu page) and a pretend Wi-Fi for the Network panel
    (network.FakeNetwork), for trying the UI without the Pis.

    Shared on the LAN by default, like `scripts/camera_view_via_host.sh` (the same
    tunnel with plain ssh, for machines without the repo): the forward (or the synthetic
    server) listens on all interfaces, and the URL printed and opened is this machine's
    LAN address, e.g. http://192.168.0.50:47623/. That one URL works here, over remote
    desktop and from other computers (user's choice, 2026-12-01: 127.0.0.1 confused
    which machine was meant). The page has no login, so anyone on the LAN can change
    camera settings and steer the mount while it runs. `--private` listens on loopback
    only and uses http://127.0.0.1:<port>/. If the LAN address can't be found, the URL
    falls back to 127.0.0.1 (the tunnel is still shared).

Usage:
    uv run python scripts/camera_view.py [--private] [--no-browser] [--host H] [--port N]
    uv run python scripts/camera_view.py --synthetic
"""

import argparse
import signal
import sys
import time
import webbrowser

from roboscope.camera.client import DEFAULT_HOST, DEFAULT_USER, PORT, SshTunnel, lan_address


def main() -> None:
    p = argparse.ArgumentParser(description="Camera Pi live view in the browser.")
    p.add_argument("--host", default=DEFAULT_HOST,
                   help="the server's machine (default: the hub on the host Pi)")
    p.add_argument("--user", default=DEFAULT_USER)
    p.add_argument("--port", type=int, default=PORT,
                   help=f"local port (default {PORT}, same every run; 0 = any free port)")
    p.add_argument("--synthetic", action="store_true",
                   help="local simulated camera, mount and IMU")
    p.add_argument("--private", action="store_true",
                   help="listen on this machine's loopback only (no LAN access)")
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()
    bind = "127.0.0.1" if a.private else "0.0.0.0"

    # Fixed port by default, so the URL is the same every run; --port 0 picks a free one.
    if a.synthetic:
        from roboscope.camera.network import FakeNetwork
        from roboscope.camera.server import CameraServer, make_imu, make_mount
        from roboscope.camera.sources import SyntheticSource

        srv = CameraServer(SyntheticSource(), bind, a.port,
                           mount=make_mount("sim"),
                           imu=make_imu("synthetic", ""), network=FakeNetwork()).start()
        port, closer = srv.address[1], srv.stop
    else:
        tunnel = SshTunnel(a.host, a.user, local_port=a.port, bind=bind)
        port, closer = tunnel.local_port, tunnel.close
    # SIGTERM (e.g. pkill) must also close the tunnel, not just Ctrl-C.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    ip = None if a.private else lan_address()
    url = f"http://{ip or '127.0.0.1'}:{port}/"
    print(f"telescope interface: {url}  tube IMU: {url}imu  (Ctrl-C to close)", flush=True)
    if not a.private:
        print("  SHARED on the LAN: no login; anyone on the LAN can change camera settings"
              " and steer the mount", flush=True)
    if not a.no_browser:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        closer()


if __name__ == "__main__":
    main()
