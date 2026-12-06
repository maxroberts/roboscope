"""Mount control: our own Uno motor controller (main path), and the older AudioStar handbox.

Details:
    The handbox path (LX200 over RS-232, kept for diagnostics) comes first below, then the
    main path (`controller`, `jog`, `goto`, `guide`). Layers, bottom to top:
      - `protocol`: pure formatting/parsing of LX200 strings and sign conventions
        (east-positive longitude, ISO UTC offset; Meade's opposite conventions are
        converted here).
      - `transport`: serial byte exchange with locking, timeouts, stale-input flushing
        and DEBUG traffic logging. Raises `MountTimeout` / `MountBusy`.
      - `driver`: `Mount`, the typed API (positions, goto, sync, manual motion,
        pulse guide, site/time). It does no safety checks; those belong in a layer above.
      - `sim`: `SimulatedAutostar`, a protocol-level fake handbox used by the tests.
      - `controller`: `MotorController`, the driver for our own Uno motor controller
        (firmware/mount_controller), which replaces the handbox. This is the main
        motion path; `SimulatedController` is its test double.
      - `jog`: `MountJog`, hold-to-move manual steering on top of `MotorController`,
        served by the camera hub (`roboscope.camera.server --mount`) for the camera
        page's Mount panel: a dead man's switch on browser heartbeats, speed clamped
        to the firmware cap, no soft limits (user's choice for this supervised tool).
        It also runs scripted gotos (`goto(az, alt)`): inside a ±10° travel window
        around where the page last steered, held by firmware soft limits too, and
        cancelled by any manual command. And scripted constant rates (`track_*`) in
        the same window, which manual nudges override and Stop ends.
      - `goto`: `run_goto`, the backlash-consistent goto behind it. It slews to a
        pre-point, then always finishes each axis moving in + (the approach
        direction), with slow nudges to a 0.01° tolerance.
      - `guide`: `Guide`, camera-based calibration and tracking in the hub (the page's
        Tracking panel, /api/guide*). Calibration measures the target's drift and each
        axis's image motion (giving plate scale, roll and the rates that cancel the
        drift); tracking runs those rates, open loop or closed on the camera's
        centroid, driving each axis in one direction only. Needs no site or alignment.

    Typical use (main path, our controller):
        with MotorController.open("/dev/cu.usbmodem113301") as mc:
            mc.move_by("alt", 5.0, deg_per_s=0.3)
            print(mc.position().degrees)

    Handbox path (diagnostics):
        with Mount.connect("/dev/cu.usbserial-A9IDYQVP") as m:
            print(m.info(), m.radec())

    Commands marked *unverified* in `driver` still need confirming on the real
    AudioStar (see scripts/probe_mount.py).
"""

from roboscope.mount.driver import (
    AltAz, CommandRejected, Direction, Mount, MountInfo, RaDec, Site, SlewRate,
)
from roboscope.mount.controller import (
    ControllerError, MotorController, SimulatedController,
)
from roboscope.mount.transport import MountBusy, MountError, MountTimeout, Transport

__all__ = [
    "ControllerError", "MotorController", "SimulatedController",
    "AltAz", "CommandRejected", "Direction", "Mount", "MountBusy", "MountError",
    "MountInfo", "MountTimeout", "RaDec", "Site", "SlewRate", "Transport",
]
