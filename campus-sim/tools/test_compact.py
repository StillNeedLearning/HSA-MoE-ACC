"""Offline contract checks only. Reference calls never enter planner input."""
import json
import unittest

from jsonschema import Draft202012Validator

from harness_v2.compact import Compact, VARIANTS
from harness_v2.validation import authorize
from parallel import Rejected
from testbench import tb


def answer(calls, as_json):
    if not calls:
        return '{"refusal":"UNKNOWN"}' if as_json else 'UNKNOWN'
    objects, lines = [], []
    for uid, action, args in calls:
        device = uid.split('-')[0]
        obj = dict(device=device, action=action)
        words = [device, action]
        for k in ('sites', 'cargo_id', 'source', 'destination'):
            if k in args:
                obj['cargo' if k == 'cargo_id' else k] = args[k]
                words.extend(args[k] if k == 'sites' else [args[k]])
        objects.append(obj)
        lines.append(' '.join(words))
    return json.dumps(dict(tasks=objects), separators=(',', ':')) if as_json else '\n'.join(lines)


class CompactTest(unittest.TestCase):
    def setUp(self):
        self.view = tb.scene(dict(battery=[85,80]))

    def test_all_frozen_plans_round_trip(self):
        cases = tb.verify()
        for variant in VARIANTS:
            obj = variant[0] == 'A'
            schema = Draft202012Validator(Compact(tb.scene(cases[0]), variant).schema()) if obj else None
            count = 0
            for case in cases:
                codec = Compact(tb.scene(case), variant)
                for calls in [case['expect'], *case.get('alternatives', [])]:
                    raw = answer(calls, obj)
                    if obj:
                        schema.validate(json.loads(raw))
                    self.assertEqual(codec.decode(raw), tb.plan(calls))
                    count += 1
            self.assertEqual(count, 318)

    def test_separate_axes_and_verbatim_user(self):
        for first in 'AB':
            a,b = (Compact(self.view, first+last) for last in 'AB')
            self.assertEqual(a.state, b.state)
            self.assertEqual(a.grammar(), b.grammar())
            self.assertEqual(a.system.rsplit('\n',1)[0], b.system.rsplit('\n',1)[0])
            self.assertIn('drone<1kg rover≤10kg', a.system)
            self.assertIn('KIT05=drone/rover MED8,BOX1,BOX10=rover', b.system)
            for c in (a,b):
                text = '  只让小车去火车站。 \n不要改成码头。'
                self.assertEqual(c.messages(text)[1]['content'], c.messages('')[1]['content']+text)
                self.assertEqual(c.messages(text)[0], c.messages('')[0])

    def test_mass_not_dispatch(self):
        v = tb.scene(dict(battery=[8,80], onboard=['KIT05','rover-01']))
        c = Compact(v, 'BB')
        self.assertIn('KIT05=drone/rover', c.system)
        self.assertIn('@rover', c.state)
        self.assertIn('低电量8%', c.state)
        for raw in ['drone deliver MED8 DOCK ZONE_C', 'rover pickup BOX10 ZONE_C',
                    'drone navigate DOCK', 'rover plan_route DOCK\ndrone recharge']:
            plan = c.decode(raw)
            with self.assertRaises(Rejected):
                authorize(plan, v)

    def test_no_repair_or_partial_tasks(self):
        for fmt, bad in [
            ('AB', ['{}', '{"tasks":[]}', '{"refusal":"UNKNOWN","tasks":[]}',
                    '{"tasks":[{"device":"drone","action":"recharge","action":"recharge"}]}',
                    '{"tasks":[{"device":"drone","action":"recharge","sites":["DOCK"]}]}',
                    '{"tasks":[{"device":"drone","action":"deliver","cargo_id":"KIT05"}]}',
                    '{"tasks":[{"device":[],"action":"recharge"}]}', '{"tasks":[null]}',
                    '{"tasks":[{"device":"rover","action":"inspect","sites":["BASE"]}]}',
                    '{"refusal":"UNKNOWN"} text']),
            ('BB', ['drone navigate DOCK\nUNKNOWN', 'rover recharge\nrover pickup KIT09 DOCK',
                    'rover recharge\n\n', 'rover  inspect DOCK', 'rover return_home',
                    'drone navigate BASE DOCK', 'drone navigate', 'rover pickup MED8',
                    'drone deliver KIT05 DOCK DOCK', 'rover recharge\n'*9])]:
            codec = Compact(self.view, fmt)
            for raw in bad:
                with self.subTest(raw=raw), self.assertRaises(Rejected):
                    codec.decode(raw)

    def test_registered_devices_only(self):
        uid = 'extra-02'
        _, tools, profile = self.view.links['rover-01']
        self.view.links[uid] = (None, {'navigate':tools['navigate']}, dict(profile,agent_id=uid))
        self.view.states[uid] = self.view.states['rover-01'].copy()
        self.view.observed[uid] = self.view.observed['rover-01']
        codec = Compact(self.view, 'BA')
        self.assertIn('extra-02 navigate', codec.grammar())
        self.assertNotIn('extra-02 recharge', codec.grammar())
        self.assertEqual(codec.decode('extra-02 navigate BASE')['tasks'][0]['agent_id'], uid)
        for raw in ('rover navigate BASE', 'extra-02 recharge'):
            with self.assertRaises(Rejected):
                codec.decode(raw)


if __name__ == '__main__':
    unittest.main()
