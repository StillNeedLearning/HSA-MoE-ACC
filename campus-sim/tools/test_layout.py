"""Offline checks for the campus map and its consumers. Uses no live inventory."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET

import layout
import campus_map
import operations
import rover
import trip


class MapTests(unittest.TestCase):
    def test_default_contract(self):
        expected = ['BASE', 'CHARGER', 'ZONE_A', 'ZONE_B', 'ZONE_C', 'TOWER', 'MEDBAY', 'DOCK']
        self.assertEqual(list(layout.SITES), expected)
        self.assertEqual(list(rover.STOPS), expected)
        self.assertEqual(operations.POINTS, expected[2:])
        self.assertEqual(layout.ALIASES['医疗点'], layout.LABELS['医疗站'])
        self.assertEqual(layout.ALIASES['MEDBAY'], 'MEDBAY')
        self.assertNotIn('BASE', layout.ALIASES)
        self.assertEqual(operations.capabilities(True)['inspection_sites'], expected[2:])
        self.assertEqual(list(trip.PADS), list(layout.LANDING_XY))
        self.assertEqual(trip.PADS['BASE'], campus_map.HOME)
        self.assertEqual(trip.PADS['CHARGER'], (-7., 7.5, 2.5))
        self.assertEqual(rover.HOME, (-1.85, 0.))
        self.assertEqual(len(rover.RIM), 8)

    def test_inventory_is_a_template(self):
        initial = operations.initial()
        self.assertEqual([item['id'] for item in initial['cargo']], ['MED8', 'KIT05', 'BOX1', 'BOX10'])
        initial['cargo'][0]['site'] = 'MEDBAY'
        self.assertEqual(operations.initial()['cargo'][0]['site'], 'DOCK')
        self.assertEqual(layout.MAP['initial_inventory']['MED8']['site'], 'DOCK')

    def test_configuration_load_isolated(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'trial.json'
            config = layout.load_map(layout.MAP_PATH)
            config['initial_inventory']['MED8']['site'] = 'MEDBAY'
            path.write_text(json.dumps(config))
            self.assertEqual(layout.load_map(path)['initial_inventory']['MED8']['site'], 'MEDBAY')
            self.assertEqual(operations.initial()['cargo'][0]['site'], 'DOCK')

    def test_invalid_maps_fail_closed(self):
        mutations = [
            ('duplicate key', lambda m: m),
            ('world path', lambda m: m.update(world='../other.sdf')),
            ('off grid', lambda m: m['sites']['DOCK'].update(xy=[1.01, 2])),
            ('invalid altitude', lambda m: m['flight'].update(altitude_m=[2.5, 1])),
            ('unknown landing site', lambda m: m['landing_xy'].pop('ZONE_B')),
            ('unknown cargo site', lambda m: m['initial_inventory']['MED8'].update(site='MARS')),
            ('non-finite kg', lambda m: m['initial_inventory']['MED8'].update(kg=float('nan'))),
            ('alias collision', lambda m: m['aliases'].update({'医疗站':'DOCK'})),
            ('bad no fly limits', lambda m: m['no_fly'][0].update(max_xy=[1, 1])),
            ('unknown inspection site', lambda m: m['inspection_sites'].append('UNKNOWN')),
            ('zero road', lambda m: m['roads'].append([[0,0],[0,0]])),
            ('road island', lambda m: m['roads'].append([[9,9],[10,10]])),
            ('bad dimensions', lambda m: m['blocks'].update(A=[1,1,1,-2])),
        ]
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'trial.json'
            for title, change in mutations:
                with self.subTest(title=title):
                    data = layout.load_map(layout.MAP_PATH)
                    change(data)
                    content = json.dumps(data)
                    if title == 'duplicate key':
                        content = '{"version": 1,' + content[1:]
                    path.write_text(content)
                    with self.assertRaises(ValueError):
                        layout.load_map(path)

    def test_floor_and_building_match_geometry(self):
        campus_map.read_world(layout.WORLD)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'trial.sdf'
            for model, field, replacement in [
                ('ground','link/collision/geometry/box/size','24 23 0.4'),
                ('EAST_BUILDING','pose','0 0 0 0 0 0'),
                ('MEDBAY','pose','1 1 0 0 0 0')
            ]:
                with self.subTest(model=model):
                    tree = ET.parse(layout.WORLD)
                    tree.find(f"./world/model[@name='{model}']/{field}").text = replacement
                    tree.write(path)
                    with self.assertRaises(ValueError):
                        campus_map.read_world(path)


if __name__ == '__main__':
    unittest.main()
