"""Check the local SITL feed without sending flight commands."""
import math
import time

from px4_port import connection
from sitl import telemetry_lock
from mavsdk.plugins.telemetry import Telemetry


def check():
    with telemetry_lock(), connection('udpin://127.0.0.1:14540', 1) as system:
        telemetry = Telemetry(system)
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            health = telemetry.health()
            gps = telemetry.position()
            if (system.is_connected() and health.is_local_position_ok
                    and health.is_global_position_ok and health.is_home_position_ok
                    and math.isfinite(gps.relative_altitude_m)):
                print(f"PX4 system {system.get_system_id()} • local/global/home OK • "
                      f"height {gps.relative_altitude_m:.2f} m • armed={telemetry.armed()}")
                return
            time.sleep(.4)
        raise SystemExit(f"Waiting for position timed out: {vars(health)}")


if __name__ == "__main__":
    check()
