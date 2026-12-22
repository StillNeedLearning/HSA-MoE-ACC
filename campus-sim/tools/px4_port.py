"""PX4 via MAVSDK. No imports of Gazebo, map or mission code."""
from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
from pathlib import Path
import stat
import time

from drone_port import FlightState, Point, require, validate_point


@dataclass(frozen=True)
class LocalFrame:
    """The same stationary point measured in local NED and campus ENU."""
    origin_ned: Point
    spawn_enu: Point

    def __post_init__(self):
        validate_point(self.origin_ned)
        validate_point(self.spawn_enu)

    def to_ned(self, enu):
        validate_point(enu)
        n, e, d = self.origin_ned
        x, y, z = (a-b for a,b in zip(enu, self.spawn_enu))
        return n+y, e+x, d-z

    def to_enu(self, ned):
        validate_point(ned)
        x, y, z = self.spawn_enu
        n, e, d = (a-b for a,b in zip(ned, self.origin_ned))
        return x+e, y+n, z-d


@contextmanager
def connection(url, system_id):
    from mavsdk import Autopilot, ComponentType, Configuration, ConnectionResult, Mavsdk
    sdk = Mavsdk(Configuration.create_with_component_type(ComponentType.COMPANION_COMPUTER))
    try:
        result = sdk.add_any_connection(url)
        require(result == ConnectionResult.SUCCESS, f'MAVSDK connection failed: {result.name}')
        system = sdk.first_autopilot(10.)
        require(system and system.autopilot_type() == Autopilot.PX4
                and system.get_system_id() == system_id, f'Expected PX4 system {system_id}')
        yield system
    finally:
        sdk.destroy()


def serial_url(device, baud):
    if not device or not os.path.isabs(device) or type(baud) is not int or not 9600 <= baud <= 3000000:
        raise ValueError('Provide an absolute serial device path and valid baud rate')
    port = Path(device).resolve(strict=True)
    if (port.parent != Path('/dev') or not port.name.startswith(('ttyUSB','ttyACM'))
            or not stat.S_ISCHR(port.stat().st_mode)):
        raise ValueError('Expected a USB serial device under /dev')
    return f'serial://{port}:{baud}'


def battery(telemetry):
    soc = telemetry.battery().remaining_percent
    return float(soc) if math.isfinite(soc) and 0 <= soc <= 100 else None


def probe(system):
    """Observe only. No Action, Offboard, parameter changes or coordinate assumptions."""
    from mavsdk.plugins.telemetry import Telemetry
    t = Telemetry(system)
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        h = t.health()
        if battery(t) is not None and h.is_local_position_ok:
            break
        time.sleep(.1)
    require(system.is_connected(), 'PX4 disconnected')
    return dict(system_id=system.get_system_id(), connected=True, armed=t.armed(), in_air=t.in_air(),
                battery_pct=battery(t), local_position_ok=h.is_local_position_ok,
                global_position_ok=h.is_global_position_ok, home_position_ok=h.is_home_position_ok,
                armable=h.is_armable)


def ned(position):
    return position.north_m, position.east_m, position.down_m


class Px4Port:
    """PX4 operations shared by transports. Subclasses supply registration and identity checks."""
    def __init__(self, system):
        from mavsdk.plugins.action import Action
        from mavsdk.plugins.offboard import Offboard
        from mavsdk.plugins.telemetry import Telemetry
        self.system = system
        self.t = Telemetry(system)
        self.action = Action(system)
        self.offboard = Offboard(system)
        self.local = self.frame = None
        self.t.subscribe_position_velocity_ned(self.on_local)
        self.t.set_rate_position_velocity_ned(10)

    def on_local(self, data, _):
        self.local = time.monotonic(), data

    def reference(self):
        return None, None

    def register(self):
        raise NotImplementedError('Missing surveyed ENU origin')

    def verify_identity(self):
        raise NotImplementedError('Missing vehicle binding')

    def prepare(self, height_m):
        self.verify_identity()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            h = self.t.health()
            if (h.is_armable and h.is_local_position_ok and h.is_global_position_ok
                    and h.is_home_position_ok and self.local and battery(self.t) is not None):
                break
            time.sleep(.2)
        else:
            raise RuntimeError(f'Check ground station and PX4 health: {h}')
        require(not self.t.armed() and not self.t.in_air(), 'Expected disarmed PX4 on ground')
        require(abs(self.action.get_takeoff_altitude() - height_m) < .01, 'Unexpected takeoff height')
        spawn = self.register()
        self.frame = LocalFrame(ned(self.local[1].position), spawn)
        self.yaw = self.t.attitude_euler().yaw_deg
        require(math.isfinite(self.yaw) and time.monotonic() - self.local[0] < .7, 'No fresh PX4 pose')

    def read(self):
        from mavsdk.plugins.telemetry import FlightMode
        stamp, data = self.local
        require(self.system.is_connected() and time.monotonic()-stamp < .8, 'Lost PX4 telemetry')
        v = data.velocity
        speed = math.hypot(v.north_m_s, v.east_m_s, v.down_m_s)
        reference, motors = self.reference()
        tracking = self.t.flight_mode() == FlightMode.OFFBOARD or self.offboard.is_active()
        return FlightState(self.frame.to_enu(ned(data.position)), speed, battery(self.t),
                           self.t.armed(), self.t.in_air(), tracking, reference, motors)

    def arm(self):
        require(self.frame is not None, 'Missing registration')
        self.verify_identity()
        self.action.arm()

    def takeoff(self):
        self.action.takeoff()

    def set_target(self, xyz):
        from mavsdk.plugins.offboard import PositionNedYaw
        self.offboard.set_position_ned(PositionNedYaw(*self.frame.to_ned(xyz), self.yaw))

    def start_tracking(self):
        self.offboard.start()

    def hold(self):
        if self.offboard.is_active():
            self.offboard.stop()
        elif self.t.in_air():
            self.action.hold()

    def land(self):
        try:
            self.hold()
        except Exception as error:
            print('Offboard stop failed, requesting landing:', error, flush=True)
        self.action.land()
