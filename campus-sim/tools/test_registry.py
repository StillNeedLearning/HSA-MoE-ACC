"""Validate the checked-in registry and reject invalid manifests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from jsonschema import Draft202012Validator
from parallel import Rejected
import registry

MODE = 'dry-run'
ORIGINAL = [{'id':'drone-01','server':'drone-mcp','modes':[MODE]},
            {'id':'rover-01','server':'rover-mcp','modes':[MODE]}]
SECOND = {'id':'rover-02','server':'rover-mcp','modes':[MODE],'home_xy':[-6,0]}
FOURTH = {'id':'cart-43','server':'rover-mcp','modes':[MODE],'home_xy':[0,-6]}


def write(path,devices):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(version=1,devices=devices)))
    tmp.replace(path)


class ContractTests(unittest.TestCase):
    def test_export(self):
        schema = json.loads((registry.ROOT/'docs/if-mcp-registry-v1.json').read_text())
        self.assertEqual(schema,registry.export())
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(json.loads(registry.DEFAULT.read_text()))

    def test_reject_invalid_manifest(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/'devices.json'
            for extra in [ORIGINAL[1],dict(SECOND,modes=['sitl']),dict(SECOND,home_xy=[0,0]),
                          dict(SECOND,server='../rover-mcp'),dict(SECOND,id='../rover-02'),
                          dict(SECOND,args=['--backend','sitl']),dict(SECOND,server='drone-mcp')]:
                write(path,[*ORIGINAL,extra])
                with self.subTest(extra=extra), self.assertRaises((Rejected,ValueError)):
                    registry.load(path)
            write(path,[SECOND,dict(FOURTH,home_xy=SECOND['home_xy'])])
            with self.assertRaises(Rejected):
                registry.load(path)
