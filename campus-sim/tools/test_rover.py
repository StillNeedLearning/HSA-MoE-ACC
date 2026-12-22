"""Offline regression for road access, turn limits and recovery from stopped positions."""
from itertools import pairwise, permutations
import math
import unittest
from xml.etree import ElementTree as ET

from campus_map import WORLD
from rover import DryPort, HOME, PAD, STOPS, MAX_V, MAX_W, TOL, pad_occupied, projection, route, steering, plan, Sample


class RoverTests(unittest.TestCase):
    def test_pad_access(self):
        west,east = STOPS['MEDBAY'],STOPS['DOCK']
        direct = route(west,east)
        self.assertIn(PAD,direct)
        self.assertIn(PAD,route(east,west))
        self.assertLess(sum(math.dist(a,b) for a,b in pairwise(direct)),16.2)
        self.assertTrue(pad_occupied((.1,-.1,0)))
        self.assertTrue(pad_occupied((0,0,2.5),descending=True))
        self.assertFalse(pad_occupied((0,0,2.5)))
        self.assertFalse(pad_occupied((0,8,3),descending=True))
        self.assertTrue(pad_occupied(None))
        for p in (PAD,(0,2),(.8,.8)):
            Sample(p,0,0,0).validate()
        self.assertLess(sum(math.dist(a,b) for a,b in pairwise(route(west,east,occupied=True))),18)

    def test_occupied_pad(self):
        for a,b in permutations(STOPS.values(),2):
            path = route(a,b,occupied=True)
            self.assertEqual((path[0],path[-1]),(a,b))
            for u,v in pairwise(path):
                self.assertGreaterEqual(math.dist(PAD,projection(PAD,u,v)),.95)

    def test_all_destinations(self):
        for site in STOPS.keys()-{'BASE'}:
            port = DryPort()
            for _,leg in plan([site]):
                for point in leg[1:]:
                    for _ in range(400):
                        sample = port.sample()
                        if math.dist(sample.xy,point) <= TOL:
                            break
                        v,w = steering(sample,point)
                        self.assertTrue(0<=v<=MAX_V and abs(w)<=MAX_W)
                        port.velocity(v,w)
                    else:
                        self.fail(f'Failed to follow road to {point}')
            self.assertLessEqual(math.dist(port.sample().xy,HOME),TOL)

    def test_rejoin(self):
        p = (-4.2,.04)
        self.assertEqual(route(p,HOME), [p,(-4.2,0.),HOME])
        with self.assertRaises(ValueError):
            route((3,3),HOME)

    def test_invalid(self):
        for sites in ([],['BASE'],['ZONE_C','ZONE_C'],['MARS'],['MEDBAY','TOWER']*9):
            with self.assertRaises(ValueError):
                plan(sites)
        for xy in ((3,3), (math.nan,0), (1,2)):
            with self.assertRaises(RuntimeError):
                Sample(xy,0,0,0).validate()

    def test_stop_requires_all_wheels(self):
        self.assertFalse(Sample(HOME,0,0,0,(0,0,.9,0)).stopped())

    def test_model(self):
        include = ET.parse(WORLD).find("world/include[name='rover_01']")
        self.assertEqual(include.find('pose').get('relative_to'),'rover_spawn')
        model = ET.parse(WORLD.parent/include.findtext('uri')).find('model')
        joints = {x.get('name') for x in model.findall('joint')}
        drive = model.find("plugin[@name='gz::sim::systems::DiffDrive']")
        self.assertEqual(len(joints),4)
        self.assertEqual(joints,{n.text for side in ('left','right') for n in drive.findall(side+'_joint')})
