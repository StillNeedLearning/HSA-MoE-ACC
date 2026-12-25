"""Driver boundary. All positions use the campus east/north/up frame in metres."""
import csv
from contextlib import contextmanager
from dataclasses import dataclass
import math
import time
from typing import Protocol

Point = tuple[float, float, float]


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def validate_point(p):
    require(len(p) == 3 and all(math.isfinite(v) for v in p), 'Invalid ENU position')


@dataclass(frozen=True)
class FlightState:
    xyz: Point
    speed_m_s: float
    battery_pct: float | None
    armed: bool
    in_air: bool
    tracking: bool
    # Independent observations if the driver has them. Never synthesize missing readings.
    reference_xyz: Point | None = None
    motor_commands: tuple[float, ...] | None = None

    def __post_init__(self):
        validate_point(self.xyz)
        if self.reference_xyz is not None:
            validate_point(self.reference_xyz)
        require(math.isfinite(self.speed_m_s) and self.speed_m_s >= 0, 'Invalid speed')
        require(self.battery_pct is None or 0 <= self.battery_pct <= 100, 'Invalid battery')
        if self.motor_commands is not None:
            require(bool(self.motor_commands) and all(map(math.isfinite, self.motor_commands)),
                    'Invalid motor readings')

    @property
    def position(self):
        return self.reference_xyz if self.reference_xyz is not None else self.xyz


class DronePort(Protocol):
    """One connected vehicle. Readers reject stale samples. Commands raise on failure."""
    def prepare(self, height_m: float) -> None: ...
    def read(self) -> FlightState: ...
    def arm(self) -> None: ...
    def takeoff(self) -> None: ...
    def set_target(self, xyz: Point) -> None: ...
    def start_tracking(self) -> None: ...
    def hold(self) -> None: ...
    def land(self) -> None: ...


class Flight:
    """Checks and observation hooks shared by the short flight and route runner."""
    def __init__(self, port: DronePort, clock=time, record=None):
        self.record = record
        self.port = port
        self.clock = clock

    def sample(self, phase):
        state = self.port.read()
        if self.record:
            self.record(phase, state)
        self.observe(phase, state)
        return state

    def observe(self, phase, state):
        raise NotImplementedError

    def preflight(self, height_m, origin=(0.,0.)):
        self.port.prepare(height_m)
        state = self.sample('ready')
        require(not state.armed and not state.in_air, 'Expected a parked, disarmed vehicle')
        require(math.dist(state.position, (*origin,0)) < .35, 'Unexpected departure pad')
        require(state.motor_commands is None or max(map(abs, state.motor_commands)) < 1,
                'Expected stopped motors')

    def land(self, require_home=True):
        self.port.land()
        deadline = self.clock.monotonic() + 30
        while self.clock.monotonic() < deadline:
            s = self.sample('landing')
            if not s.armed and not s.in_air and (
                    s.motor_commands is None or max(map(abs, s.motor_commands)) < 1):
                if require_home:
                    require(math.dist(s.position, (0, 0, 0)) < .3, 'Landed outside H tolerance')
                return
            self.clock.sleep(.1)
        raise RuntimeError('Automatic landing/disarm not confirmed')


@contextmanager
def trace_file(path, clock=time):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open('x', newline='', buffering=1) as out:
        writer = csv.writer(out)
        writer.writerow(['seconds', 'phase', 'x', 'y', 'z', 'px4_e', 'px4_n', 'px4_up',
                         'speed_m_s', 'armed', 'in_air', 'motor0', 'motor1', 'motor2', 'motor3', 'time'])
        start = clock.monotonic()

        def record(phase, state):
            writer.writerow([round(clock.monotonic()-start, 3), phase, *state.position, *state.xyz,
                             state.speed_m_s, state.armed, state.in_air,
                             *(state.motor_commands or (None,)*4), time.time()])
        yield record
