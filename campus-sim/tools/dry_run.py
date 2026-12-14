"""Deterministic contract double. No network, hardware, pose oracle or motor readings."""
from drone_port import FlightState, require, validate_point


class VirtualClock:
    def __init__(self):
        self.seconds = 0.

    def monotonic(self):
        return self.seconds

    def sleep(self, seconds):
        self.seconds += seconds


class DryRunPort:
    def __init__(self, battery_pct=100.):
        self.battery_pct = battery_pct
        self.position = (0., 0., 0.)
        self.height = None
        self.armed = self.flying = self.tracking = False

    def prepare(self, height_m):
        self.height = height_m

    def read(self):
        return FlightState(self.position, 0., self.battery_pct,
                           self.armed, self.flying, self.tracking)

    def arm(self):
        require(self.height and not self.armed, 'Prepare before arming')
        self.armed = True

    def takeoff(self):
        require(self.armed, 'Not armed')
        self.position = (*self.position[:2], self.height)
        self.flying = True

    def set_target(self, xyz):
        require(self.flying, 'Not flying')
        validate_point(xyz)
        self.position = xyz

    def start_tracking(self):
        require(self.flying, 'Not flying')
        self.tracking = True

    def hold(self):
        self.tracking = False

    def land(self):
        self.position = (*self.position[:2], 0.)
        self.armed = self.flying = self.tracking = False
