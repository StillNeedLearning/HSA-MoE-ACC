"""Offline checks of the FPGA workload model. No server or inference required."""
import csv
from itertools import product
import json
import unittest

import fpga_workload as workload


class WorkloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meta = json.loads((workload.OUTPUT / 'model.json').read_text())
        cls.g = cls.meta['geometry']

    def test_window_eviction_and_kv_capacity(self):
        # Below the window all 11 attention layers retain full history.
        self.assertEqual(workload.kv_bytes(self.g, 256), 256*2048*11)
        self.assertEqual(workload.kv_bytes(self.g, 257), 256*2048*11 + 2048*6)
        self.assertEqual(workload.kv_bytes(self.g, 8192), int(98.5*workload.MIB))
        self.assertEqual(workload.kv_bytes(self.g, 8192, False), 176*workload.MIB)

    def test_cached_work_scales_with_prefix(self):
        linear = self.g['block_mac'] + self.g['vocab_mac']
        expected = linear + (6*300+5*256)*16*256
        self.assertEqual(workload.macs(self.g, 300, 299), expected)
        with self.assertRaises(ValueError):
            workload.macs(self.g, 300, 300)

    def test_full_factorial_and_sums(self):
        wanted = {(n, s, i, t) for n, s, i, t in product(
            workload.FLEETS, workload.SITES, workload.ITEMS, workload.COMMANDS)
            if n > 1 or t != 'parallel'}
        with (workload.OUTPUT / 'workload.csv').open(encoding='utf-8-sig') as stream:
            for row in csv.DictReader(stream):
                wanted.remove((int(row['devices']),int(row['sites']),int(row['items']),row['task']))
                n = int(row['prompt_tokens'])
                inventory = int(row['inventory_tokens'])
                dynamic = int(row['status_command_tokens'])
                self.assertEqual(n, int(row['system_tools_tokens'])+inventory+dynamic)
                self.assertEqual(inventory+dynamic, int(row['inventory_change_tokens']))
                self.assertEqual(n+self.meta['reserved_output']<=self.meta['context_limit'],
                                 row['fits_context']=='True')
                self.assertEqual(float(row['kv_fp16_MiB']),
                                 round(workload.kv_bytes(self.g, n)/workload.MIB,3))
                self.assertLess(float(row['warm_GMAC']),float(row['inventory_change_GMAC']))
                self.assertLess(float(row['inventory_change_GMAC']),float(row['cold_GMAC']))
        self.assertFalse(wanted)

    def test_synthetic_schema_is_isolated(self):
        before = workload.request(2,8,4,'single')
        expanded = workload.request(16,64,32,'multi')
        schema = json.dumps(expanded['tools'])
        for uid in ('SITE_64','PKG32','rover-08','drone-08'):
            self.assertIn(uid,schema)
            self.assertNotIn(uid,json.dumps(before))
        self.assertEqual(workload.request(2,8,4,'single'),before)
        with self.assertRaises(ValueError):
            workload.request(1,8,4,'parallel')


if __name__ == '__main__':
    unittest.main()
