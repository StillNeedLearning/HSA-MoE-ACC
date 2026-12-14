"""Common, simulator-only PX4 telemetry, preflight and connection checks."""
from contextlib import contextmanager
import fcntl
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from drone_port import require
from px4_port import Px4Port, connection

# Gazebo Harmonic ships its Python bindings through Ubuntu.
sys.path.append('/usr/lib/python3/dist-packages')
from gz.msgs10.actuators_pb2 import Actuators
from gz.msgs10.pose_v_pb2 import Pose_V
from gz.transport13 import Node

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.runtime'
BIN = RUNTIME / 'PX4-Autopilot/build/px4_sitl_default/bin'
PARTITION = f'hsa_x500_{os.getuid()}'
now = time.monotonic


def verify_sitl():
    """Require the project's own PX4 process on the expected local MAVLink port."""
    sockets = subprocess.check_output(['ss', '-Hunap', 'sport = :14580'], text=True)
    match = re.search(r'"px4",pid=(\d+),', sockets)
    require(match and len(sockets.splitlines()) == 1, 'Expected one PX4 SITL on UDP 14580')
    proc = Path('/proc') / match[1]
    require((proc / 'exe').resolve() == (BIN / 'px4').resolve(), 'Unexpected PX4 executable')
    env = (proc / 'environ').read_bytes().split(b'\0')
    for item in ['PX4_GZ_WORLD=campus', 'PX4_SIM_MODEL=gz_x500', 'PX4_GZ_STANDALONE=1',
                 'PX4_SYS_AUTOSTART=4001', f'GZ_PARTITION={PARTITION}']:
        require(item.encode() in env, f'Not the campus simulation: missing {item}')
    return proc, proc.stat().st_ino


class Gazebo:
    """Collect simulator truth independently of the controller's navigation estimate."""
    def __init__(self):
        os.environ.update(GZ_IP='127.0.0.1', GZ_PARTITION=PARTITION)
        self.pose = self.motors = self.rover = None
        self.node = Node()
        self.node.subscribe(Pose_V, '/world/campus/pose/info', self.on_pose)
        self.node.subscribe(Actuators, '/x500_0/command/motor_speed', self.on_motors)

    def on_pose(self, msg):
        for item in msg.pose:
            if item.name == 'x500_0':
                p = item.position
                self.pose = now(), (p.x, p.y, p.z)
            elif item.name == 'rover_01':
                p = item.position
                self.rover = now(), (p.x, p.y)

    def on_motors(self, msg):
        self.motors = now(), tuple(msg.velocity)

    def sample(self):
        pose, motors = self.pose, self.motors
        require(pose and motors and now() - min(pose[0], motors[0]) < 0.7,
                'Stale Gazebo pose or motor commands')
        require(len(motors[1]) == 4 and all(map(math.isfinite, (*pose[1], *motors[1]))),
                'Invalid X500 readings')
        return pose[1], motors[1]


class GazeboPort(Px4Port):
    def __init__(self, system, identity, gz):
        self.identity, self.gz = identity, gz
        super().__init__(system)

    def verify_identity(self):
        require(verify_sitl() == self.identity, 'SITL process changed')

    def register(self):
        deadline = now() + 6
        while not (self.gz.pose and self.gz.motors) and now() < deadline:
            time.sleep(.1)
        position, _ = self.gz.sample()
        self.floor = position[2]
        require(abs(self.floor) < .15, 'Unexpected ground height')
        return (position[0], position[1], 0.)

    def reference(self):
        (x, y, z), motors = self.gz.sample()
        return (x, y, z-self.floor), motors

    def landing_clear(self):
        rover = self.gz.rover
        position, _ = self.gz.sample()
        return bool(rover and now()-rover[0] < .7 and math.dist(position[:2],rover[1]) > .8)


@contextmanager
def telemetry_lock():
    # Do not let a second mission or probe take over the local MAVSDK stream.
    with (RUNTIME / 'telemetry.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Telemetry busy. Use drone status during a mission.') from None
        yield


@contextmanager
def system_connection():
    with telemetry_lock():
        identity = verify_sitl()
        with connection('udpin://127.0.0.1:14540', 1) as system:
            require(verify_sitl() == identity, 'SITL process changed')
            yield system, identity


@contextmanager
def connect():
    with system_connection() as (system, identity):
        yield GazeboPort(system, identity, Gazebo())
