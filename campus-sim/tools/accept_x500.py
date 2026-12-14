"""Short, bounded acceptance flight for the local campus X500 simulation only."""
import math
import time

from drone_port import Flight, require, trace_file
from sitl import RUNTIME, connect

HEIGHT = 2.5
EAST = 1.2


class CampusFlight(Flight):
    def observe(self, phase, state):
        x, y, z = state.position
        require(math.hypot(x, y) < 1.95 and -.1 < z < 3.2, 'Outside acceptance area')
        require(state.reference_xyz and state.motor_commands, 'Expected X500 observations')

    def settle(self, phase, east, duration):
        target = (east, 0, HEIGHT)
        deadline, since = time.monotonic() + 20, None
        while time.monotonic() < deadline:
            s = self.sample(phase)
            if (s.armed and s.in_air and min(s.motor_commands) > 0 and s.speed_m_s < .20
                    and math.dist(s.position, target) < .25 and math.dist(s.xyz, target) < .25):
                since = since or time.monotonic()
                if time.monotonic() - since >= duration:
                    print(f'{phase}: xyz={tuple(round(n, 3) for n in s.position)}, '
                          f'stable {duration}s, motors={tuple(round(n) for n in s.motor_commands)}', flush=True)
                    return
            else:
                since = None
            time.sleep(.1)
        raise RuntimeError(f'{phase} timed out at {s.position}, PX4 estimate {s.xyz}')

    def run(self):
        self.preflight(HEIGHT)
        self.port.arm()
        try:
            self.port.takeoff()
            self.settle('hover', 0, 2)
            self.port.set_target((0., 0., HEIGHT))
            self.settle('prepare', 0, 1.5)
            self.port.start_tracking()
            self.port.set_target((EAST, 0., HEIGHT))
            self.settle('east', EAST, 2)
            self.port.set_target((0., 0., HEIGHT))
            self.settle('return', 0, 2)
        finally:
            self.land()


def main():
    path = RUNTIME / 'logs' / time.strftime('campus-flight-%Y%m%d-%H%M%S.csv')
    with connect() as port, trace_file(path) as record:
        CampusFlight(port, record=record).run()
        print('PASS: campus X500 round trip', path, flush=True)


if __name__ == '__main__':
    main()
