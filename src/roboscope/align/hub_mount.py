"""The real mount for `AlignmentSession`: gotos and positions through the camera hub.

Details:
    `HubMount` adapts a `CameraClient` connected to the hub (`roboscope.camera.connect()`,
    hub run with `--mount`) to the duck-typed mount interface `AlignmentSession` uses:
    `goto(MountAngles)` blocks until the move has settled, and `position()` returns
    `MountAngles`. Both are mount degrees from the controller's zero, which is the
    frame `PointingModel` maps to the sky.

    The motion itself happens on the hub (`roboscope.mount.goto.run_goto` under
    `MountJog.goto`): a backlash-consistent final approach, a travel window around
    where the page last steered (±10° for now), firmware soft limits, and cancellation
    by any manual command from the page. This class adds no safety checks of its own.
    The Sun check belongs to whoever chooses the targets (`AlignmentSession` checks
    each one with `Sky.is_safe` before calling `goto`).
"""

from roboscope.align.model import MountAngles


class HubMount:
    """`AlignmentSession`'s mount, backed by the hub's /api/mount* (see module notes).

    Args:
        client: a `roboscope.camera.CameraClient` for the hub.
        timeout_s: longest a single goto may take before it is stopped and an error
            raised.

    Errors: `goto` and `position` raise `roboscope.camera.client.CameraError` when the
    hub refuses (outside the window, not calibrated, ...), the goto fails or is
    cancelled, or the mount isn't connected.
    """

    def __init__(self, client, timeout_s: float = 120.0):
        self.client = client
        self.timeout_s = timeout_s
        self.last_goto: dict | None = None     # the hub's record of the last goto

    def goto(self, target: MountAngles) -> None:
        """Move to `target` and return once settled (see CameraClient.mount_goto)."""
        self.last_goto = self.client.mount_goto(target.az_deg, target.alt_deg,
                                                timeout_s=self.timeout_s)

    def position(self) -> MountAngles:
        """Current mount angles from the hub's latest encoder poll."""
        from roboscope.camera.client import CameraError

        s = self.client.mount()
        if not s.get("degrees"):
            raise CameraError(f"mount position unknown: {s.get('error') or 'not connected'}")
        return MountAngles(s["degrees"]["az"], s["degrees"]["alt"])
