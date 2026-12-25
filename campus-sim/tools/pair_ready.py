"""Read fresh simulated positions before concurrent dispatch. No motor commands."""
import time
import sys

from drone_port import Flight, require
from sitl import connect
from campus_map import HOME as PAD
from rover_gz import GazeboPort
from trip import launch_pad


class StationaryCheck(Flight):
    def observe(self,phase,state):
        require(state.speed_m_s<.2, "Expected stationary X500")


def main():
    car = GazeboPort()
    with connect() as air:
        origin = launch_pad(tuple(map(float,sys.argv[1:]))) if len(sys.argv)>1 else PAD
        StationaryCheck(air).preflight(PAD[2],origin[:2])
        deadline = time.monotonic()+4
        while not car.ready() and time.monotonic()<deadline:
            time.sleep(.05)
        rover = car.sample()
        drone = air.read()
        require(rover.stopped(), 'Expected stationary rover')
        require(drone.battery_pct is not None and drone.battery_pct>=25, 'Check simulated battery')
        print(f'PX4 {drone.battery_pct:.0f}% • rover parked • X500 disarmed',flush=True)


if __name__=='__main__':
    main()
