"""Driver and public API checks. Run without MAVSDK, Gazebo, sockets or a real vehicle."""
from contextlib import nullcontext
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from drone_api import Drone, Mission, probe_px4
from drone_port import FlightState
from dry_run import DryRunPort, VirtualClock
from px4_port import LocalFrame, serial_url
from x500_nav import Navigator


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for key, value in [('RUNTIME', self.root), ('STATUS', self.root / 'mission.json')]:
            override = patch('drone_api.' + key, value)
            override.start()
            self.addCleanup(override.stop)
        self.drone = Drone('dry-run')

    def test_dry_run_no_simulator_or_socket(self):
        with patch.dict(sys.modules, {'mavsdk': None, 'gz': None, 'sitl': None}), \
                patch('socket.socket', side_effect=AssertionError('unexpected socket')):
            result = self.drone.fly('zone_a', 'tower')
        self.assertEqual(result['state'], 'completed')
        self.assertEqual(result['visited'], ['ZONE_A', 'TOWER', 'BASE'])
        self.assertEqual(result, self.drone.get_state())
        self.assertFalse(result['armed'] or result['in_air'] or result['live'])
        self.assertIsNone(result['motor_commands'])
        self.assertFalse((self.root / 'mission.json').exists())
        self.assertEqual(Drone().get_state()['state'], 'idle')

    def test_all_landmarks(self):
        for name in self.drone.campus.sites.keys() - {'BASE'}:
            with self.subTest(name=name):
                self.assertEqual(self.drone.goto(name)['visited'], [name, 'BASE'])

    def test_invalid_requests_never_connect(self):
        with patch.dict(sys.modules, {'sitl': None}):
            for name in ('FAKE', 'BASE', '', 7):
                with self.assertRaises(ValueError):
                    Drone().goto(name)
            with self.assertRaises(ValueError):
                Drone('serial')
            for delay in (0, -1, True, 1801):
                with self.assertRaises(ValueError):
                    self.drone.goto('TOWER', timeout=delay)

    def test_no_duplicate_run(self):
        mission = Mission(self.drone.plan('TOWER'), 60, backend='dry-run')
        with mission.serve():
            with self.assertRaisesRegex(RuntimeError, 'already active'):
                self.drone.goto('ZONE_A')
            self.assertEqual(self.drone.get_state()['state'], 'connecting')

    def test_timeout_is_virtual_and_returns(self):
        result = self.drone.goto('TOWER', timeout=4)
        self.assertEqual(result['state'], 'timed_out')
        self.assertEqual(result['visited'], ['BASE'])
        self.assertFalse(result['armed'])

    def test_low_battery_before_takeoff(self):
        for soc in (None, 0., 24.99):
            driver = DryRunPort(soc)
            mission = Mission(self.drone.plan('ZONE_A'), 60, clock=VirtualClock())
            with self.assertRaisesRegex(RuntimeError, 'Battery'):
                Navigator(driver, self.drone.campus, mission).run()
            self.assertFalse(driver.armed)

    def test_inflight_interruptions(self):
        for cmd, expected in (('low_battery','low_battery'), ('return','returned'),
                              ('cancel','cancelled')):
            driver = DryRunPort()
            mission = Mission(self.drone.plan('ZONE_A'), 60, clock=VirtualClock())
            def interrupt(phase, state):
                if phase == 'flying' and state.xyz[0] > 3:
                    if cmd == 'low_battery':
                        driver.battery_pct = 15
                    else:
                        mission.command(cmd)

            Navigator(driver, self.drone.campus, mission, interrupt).run()
            self.assertEqual(mission.status['state'], expected)
            self.assertEqual(mission.status['visited'], ['BASE'])
            self.assertFalse(driver.armed)
            self.assertGreater(len(mission.status['return_path']), 2)

    def test_landing_waits_for_rover(self):
        for blocked in (False,True):
            driver = DryRunPort()
            m = Mission(self.drone.plan('TOWER'), 60, backend='dry-run', clock=VirtualClock())
            samples = []
            def clear():
                samples.append(m.clock.monotonic())
                return not blocked and len(samples)>5
            driver.landing_clear = clear
            nav = Navigator(driver,self.drone.campus,m)
            if blocked:
                with self.assertRaisesRegex(RuntimeError,'Landing area'):
                    nav.run()
                self.assertTrue(m.status['requires_intervention'])
                self.assertTrue(driver.armed)
            else:
                nav.run()
                self.assertFalse(driver.armed)
                self.assertGreater(len(samples),5)

    def test_no_tracking(self):
        class BadTracker(DryRunPort):
            def start_tracking(self):
                self.tracking = False

        driver = BadTracker()
        m = Mission(self.drone.plan('ZONE_A'), 60, backend='dry-run', clock=VirtualClock())
        with self.assertRaisesRegex(RuntimeError, 'tracking stopped'), m.serve():
            Navigator(driver, self.drone.campus, m).run()
        self.assertEqual(self.drone.get_state()['state'], 'failed')
        self.assertFalse(driver.armed)

    def test_frame_with_displaced_origin(self):
        frame = LocalFrame((40., 10., -8.), (.1, -.2, 0.))
        self.assertEqual(frame.to_ned((1.1, 2.8, 3.)), (43., 11., -11.))
        for target in ((0, 0, 2.5), (6, 6, 3), (-7, 6, 3)):
            self.assertLess(math.dist(frame.to_enu(frame.to_ned(target)), target), 1e-9)

    def test_invalid_telemetry(self):
        for field, value in (('xyz',(1,2,math.nan)), ('battery_pct', 101), ('speed_m_s', -1),
                             ('reference_xyz', (0, math.inf, 1)), ('motor_commands', (math.nan,))):
            args = dict(xyz=(0.,0.,0.), speed_m_s=0, battery_pct=None, armed=False,
                        in_air=False, tracking=False)
            args[field] = value
            with self.assertRaises(RuntimeError):
                FlightState(**args)

    def test_serial_probe_only_reads_explicit_device(self):
        system = object()
        with patch('px4_port.serial_url', return_value='serial://test:57600') as resolve, \
                patch('px4_port.connection', return_value=nullcontext(system)) as connect, \
                patch('px4_port.probe', return_value={'armed': False}) as read, \
                patch.dict(sys.modules, {'gz': None, 'sitl': None}):
            self.assertEqual(probe_px4(device='/dev/ttyACM0', system_id=5),
                             {'backend': 'serial', 'armed': False})
            resolve.assert_called_once_with('/dev/ttyACM0', 57600)
            connect.assert_called_once_with('serial://test:57600', 5)
            read.assert_called_once_with(system)

    def test_serial_probe_requires_usb_device(self):
        for device in ('udpin://127.0.0.1:14540', '/dev/null', '/dev/tty', 'ttyUSB0', ''):
            with self.assertRaises(ValueError):
                serial_url(device, 57600)
