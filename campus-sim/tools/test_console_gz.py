"""Reproduce 80 ms pose throttling against the 100 ms traffic check, offline."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from harness_v2.traffic import Watch


def load_monitor():
    # Exercise the callback without importing the simulator or opening a node.
    stubs = {name: MagicMock() for name in (
        'gz.msgs10.actuators_pb2', 'gz.msgs10.model_pb2', 'gz.msgs10.odometry_pb2',
        'gz.msgs10.pose_v_pb2', 'gz.transport13', 'rover_gz')}
    spec = importlib.util.spec_from_file_location('console_gz', Path(__file__).with_name('console_gz.py'))
    module = importlib.util.module_from_spec(spec)
    with patch.dict('sys.modules', stubs), patch('sys.path', sys.path.copy()):
        spec.loader.exec_module(module)
    return module


class PoseSampling(unittest.TestCase):
    def test_guard_sees_latest_frame_between_speed_updates(self):
        gz = load_monitor()
        with patch.dict('os.environ'):
            sensor = gz.Monitor()
        watch = Watch()
        def pose(name, x):
            return SimpleNamespace(name=name, position=SimpleNamespace(x=x, y=0, z=0))

        # At t=.07 the old reader still had t=0. At t=.17 it had t=.17,
        # making 170 ms of movement look like 100 ms to the guard.
        for t in (0, .07, .09, .17):
            x = -1.58 + .72 * t
            with patch.object(gz, 'CLOCK', return_value=t):
                sensor.pose(SimpleNamespace(pose=[pose('x500_0', 0), pose('rover_01', x)]))
            if t in (.07, .17):
                poses = {uid: (uid == gz.AIR, point) for uid, (_, point) in sensor.poses.items()}
                self.assertFalse(list(watch.risks(poses, t)))
        self.assertEqual(sensor.velocity[gz.AIR][1], 0)
        # A real closing conflict still requests a stop.
        poses[gz.GROUND] = (False, (-.95, 0, 0))
        self.assertTrue(list(watch.risks(poses, .4)))
