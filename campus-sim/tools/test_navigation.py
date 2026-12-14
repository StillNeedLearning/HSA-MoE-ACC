"""Regression tests with no Gazebo or PX4 dependencies."""
from itertools import pairwise, permutations
import math
import time
import unittest

from campus_map import Box, Campus, HOME, SITES
from drone_api import Mission
import trip


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.map = Campus()

    def test_station_departures_and_landings(self):
        self.assertEqual(set(trip.PADS),set(SITES))
        for origin,site in permutations(trip.PADS,2):
            with self.subTest(origin=origin,site=site):
                legs,approach = trip.flight(self.map,[site],trip.PADS[origin][:2])
                self.assertEqual([name for name,_ in legs],[site])
                self.assertEqual(legs[0][1][0],trip.PADS[origin])
                self.assertEqual(approach[-1],trip.PADS[site])
                for a,b in pairwise(legs[0][1]+approach[1:]):
                    self.assertTrue(self.map.clear(a,b))

    def test_all_directed_pairs(self):
        for a,b in permutations(SITES, 2):
            start, end = self.map.target(a), self.map.target(b)
            with self.subTest(a=a, b=b):
                path = self.map.route(start, end)
                self.assertEqual((path[0], path[-1]), (start, end))
                for first, second in pairwise(path):
                    self.assertTrue(self.map.clear(first, second))
                    self.map.check_trace(first, second)

    def test_detour(self):
        plan = self.map.plan(['ZONE_A','TOWER'])
        self.assertEqual([name for name,_ in plan], ['ZONE_A','TOWER','BASE'])
        self.assertFalse(self.map.clear(HOME, self.map.target('ZONE_A')))
        self.assertGreater(len(plan[0][1]), 2)
        self.assertEqual(plan[-1][1][-1], HOME)

    def test_roof_and_mast(self):
        self.assertFalse(self.map.clear((0,0,3), (8,0,3)))
        self.assertTrue(self.map.clear((0,0,4), (8,0,4)))
        self.assertGreater(self.map.target('DOCK')[2], 3)
        self.assertFalse(self.map.clear((-2,9.5,4), (2,9.5,4)))

    def test_full_height_no_fly_area(self):
        a,b = (0.,0.,4.5),(7.,-6.,4.5)
        self.assertFalse(self.map.clear(a,b))
        with self.assertRaises(RuntimeError):
            self.map.check_trace(a,b)
        path = self.map.route(a,b)
        self.assertGreater(len(path),2)
        for u,v in pairwise(path):
            self.assertTrue(self.map.clear(u,v))
            self.map.check_trace(u,v)

    def test_no_corner_cut(self):
        box = Box('test',(0,0,1),(1,1,2))
        self.assertTrue(box.intersects((-1,1,1), (1,-1,1)))
        self.assertTrue(box.intersects((.5,.5,0), (.5,.5,3)))
        self.assertFalse(box.intersects((-1,1,2.01),(1,-1,2.01)))

    def test_avoid_roof_landing(self):
        self.assertTrue(self.map.descent_clear(HOME))
        self.assertFalse(self.map.descent_clear((5, 3, 4)))

    def test_return_cannot_be_paused_or_reclassified(self):
        m = Mission([], 1)
        m.returning = True
        m.command('pause')
        m.command('cancel')
        self.assertFalse(m.paused)
        self.assertIsNone(m.ending)

    def test_invalid_request(self):
        for names in ([], ['BASE'], ['ZONE_A','ZONE_A'], ['TOWER','MARS']):
            with self.assertRaises(ValueError):
                self.map.plan(names)
        for point in ((float('nan'),0,3), (0,0,5), (0,20,3), (4,3,3), (1.25,0,3)):
            with self.assertRaises(ValueError):
                self.map.route(HOME, point)

    def test_blocked(self):
        self.map.padded.append(Box('wall', (.1,-12,0),(.2,12,6)))
        with self.assertRaisesRegex(ValueError, 'No route'):
            self.map.route(HOME, (1,0,3))

    def test_unsafe_trace(self):
        for end in [(6,6,2.5), (0,0,8), (math.nan,0,0)]:
            with self.assertRaises(RuntimeError):
                self.map.check_trace(HOME, end)

    def test_commands(self):
        for command in ('return','cancel'):
            m = Mission([], 60)
            m.command('pause')
            self.assertTrue(m.paused)
            m.command('resume')
            self.assertFalse(m.paused)
            m.command('pause')
            m.command(command)
            m.command('resume')
            self.assertFalse(m.paused)
            self.assertEqual(m.ending, command)

    def test_timeout_during_pause(self):
        m = Mission([], 1)
        m.started = time.monotonic() - 2
        m.command('pause')
        m.poll()
        self.assertEqual(m.ending, 'timeout')
        self.assertFalse(m.paused)


if __name__ == '__main__':
    unittest.main()
