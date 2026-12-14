"""Confirm actual samples from the four X500 sensors on Gazebo Harmonic."""
import argparse
import os
import time
from collections import Counter

from gz.msgs10.fluid_pressure_pb2 import FluidPressure
from gz.msgs10.imu_pb2 import IMU
from gz.msgs10.magnetometer_pb2 import Magnetometer
from gz.msgs10.navsat_pb2 import NavSat
from gz.msgs10.pose_v_pb2 import Pose_V
from gz.transport13 import Node


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--world", default="campus", choices=("campus", "default"))
    world = args.parse_args().world
    os.environ.update(GZ_IP="127.0.0.1", GZ_PARTITION=f"hsa_x500_{os.getuid()}")
    node = Node()
    counts = Counter()
    pose = None
    last = {}

    def receive(message):
        nonlocal pose
        if isinstance(message, Pose_V):
            for item in message.pose:
                if item.name == "x500_0":
                    pose = item.position
                    break
        else:
            name = type(message).__name__
            stamp = (message.header.stamp.sec, message.header.stamp.nsec)
            if last.get(name) != stamp:
                counts[name] += 1
                last[name] = stamp

    prefix = f"/world/{world}"
    node.subscribe(Pose_V, prefix + "/pose/info", receive)
    sensors = {"imu_sensor/imu": IMU, "navsat_sensor/navsat": NavSat,
               "magnetometer_sensor/magnetometer": Magnetometer,
               "air_pressure_sensor/air_pressure": FluidPressure}
    for path, message_type in sensors.items():
        node.subscribe(message_type, prefix + "/model/x500_0/link/base_link/sensor/" + path, receive)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if pose is not None and all(counts[t.__name__] >= 3 for t in sensors.values()):
            print(f"{world}/x500_0 (m) = ({pose.x:.3f}, {pose.y:.3f}, {pose.z:.3f})")
            print("Fresh samples:", dict(counts))
            return
        time.sleep(.1)
    raise SystemExit(f"No live X500 or missing data: pose={pose}, samples={dict(counts)}")


if __name__ == "__main__":
    main()
