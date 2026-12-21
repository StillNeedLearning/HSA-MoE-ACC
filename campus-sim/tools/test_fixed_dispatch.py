"""Regression tests for the frozen TB-240 runner."""
import copy
import json
import unittest
import testbench as runner

tb = runner.tb


class FrozenDispatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = tb.verify()

    def test_integrity(self):
        self.assertEqual(tb.digest(json.loads((tb.ROOT/'freeze.json').read_text())),
                         '99019641425963436142d99a129d11e02ea41a3e60db92313e442316f32b890d')
        self.assertEqual(len(set(c['text'] for c in self.cases)), 226)
        self.assertEqual(len(set(c['source'] for c in self.cases)), 240)
        self.assertEqual(len({(c['text'], *c['battery'], c['med8']) for c in self.cases}), 240)

    def test_order_and_rejection(self):
        for c in self.cases:
            tasks = c['expect']
            if not tasks:
                self.assertEqual(tb.grade(c, None), 'parse')
                self.assertEqual(tb.grade(c, tb.plan([])), 'refused')
                continue
            self.assertEqual(tb.grade(c, tb.plan([])), 'false_refusal')
            if len(tasks) > 1:
                swapped = tb.grade(c, tb.plan(tasks[::-1]))
                self.assertEqual(swapped == 'good', tasks[0][0] != tasks[1][0])
                self.assertNotEqual(tb.grade(c, tb.plan(tasks[:1])), 'good')

    def test_inputs_ignore_reference(self):
        for c in self.cases:
            blind = copy.deepcopy(c)
            for field in ['id','source','group','expect','alternatives','reason']:
                blind.pop(field, None)
            for local in [False, True]:
                request = runner.inference.request
                self.assertEqual(request(tb.scene(c), c['text'], local),
                                 request(tb.scene(blind), blind['text'], local))

    def test_empty_and_loaded(self):
        c = self.cases[-1]
        empty = dict(c)
        empty.pop('onboard')
        self.assertEqual(tb.grade(empty, tb.plan(c['expect'])), 'blocked')
        self.assertEqual(tb.grade(c, tb.plan(c['expect'])), 'good')
