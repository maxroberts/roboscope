"""roboscope: self-calibrating, camera-guided control for a Meade StarNavigator NG telescope.

Details:
    Status (2026-11-30): `mount` runs the real mount through our own Arduino motor
    controller (handbox no longer needed), including backlash-consistent gotos served by
    the camera hub. `camera` runs the real Pi camera. `sky`, `align` and `calibration`
    exist and are tested. `align.HubMount` connects alignment to the hub's gotos, but no
    alignment session has run on the hardware yet.

    The telescope is a Meade StarNavigator NG (single-arm alt-az mount). Its AudioStar
    handbox has been replaced: an Arduino Uno (firmware/mount_controller) is master of
    the base's motor bus, and this package commands it over USB serial. All pointing
    and tracking logic lives here. Camera feedback will provide absolute pointing.

    Modules:
      - mount:    (exists) `MotorController` for our own Uno motor controller (main
                  path: speeds, encoder positions, limits); `MountJog`, the hub's
                  steering and gotos; `run_goto`, the backlash-consistent goto; plus
                  the older LX200/handbox driver (`Mount`) and simulators for both.
      - sky:      (exists) site, Skyfield/DE421 positions with refraction, alt/az <->
                  J2000, Sun-safety check, bright-star catalog with alignment-star
                  selection for wide or narrow cameras.
      - align:    (exists) pointing model fitted from observations (any camera), camera
                  frame geometry, spiral search, star-alignment session
                  (simulation-tested); `HubMount`, the hub's gotos as its mount.
      - calibration: (exists) the instrument's measured properties (counts/°,
                  backlash, pointing hardware terms, camera frames) from
                  config/hardware_calibration.json, with uncertainty and provenance.
      - camera:   (exists) the same server on the camera Zero (owns the camera) and on
                  the 3B+ as the hub (live view, locate, and with --mount the mount
                  API); a client over an SSH tunnel whose `locate()` is align's star
                  finder and whose `mount_goto()` moves the mount.
    Planned:
      - motion:   cable-wrap limits, slip detection, tracking.
      - solve:    multi-star detection and plate solving (image -> where the scope
                  points), for the wide camera.

    Deployment: the 3B+ next to the telescope runs this package (the hub) with the motor
    controller on USB. The camera Zero runs only roboscope.camera's server.
    Development and analysis happen over SSH.
"""
