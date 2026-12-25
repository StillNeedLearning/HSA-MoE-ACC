"""Check archived request hashes and the carrier-source decoder without inference."""
from hashlib import sha256
import json
import unittest

import httpx

from carrier_source import benchmark, CarrierSource, compact, literal, verified_cases, tb, Candidate
from harness_v2.native import PLACES
from parallel import Rejected


def xml(name, **fields):
    lines = ['<tool_call>', f'<function={name}>']
    for key, value in fields.items():
        lines.extend([f'<parameter={key}>', literal(value) if isinstance(value, list) else value,
                      '</parameter>'])
    return '\n'.join([*lines, '</function>', '</tool_call>'])


def answer(raw, finish='stop'):
    return dict(finish_reason=finish, message=dict(role='assistant', content=raw))


class Baseline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = verified_cases()
        cls.codec = CarrierSource(tb.scene(cls.cases[0]))

    def test_runner_selects_the_requested_format(self):
        case = self.cases[0]
        view = tb.scene(case)
        expected = {
            'B-neutral': Candidate(view).packet(case['text']),
            'carrier-source': CarrierSource(view).packet(case['text']),
            'carrier-cold512': CarrierSource(view).packet(case['text'], cold=True),
        }
        sent = []

        def reply(request):
            self.assertEqual(request.url.path, '/v1/chat/completions')
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={'choices': [answer('UNKNOWN')]})

        with httpx.Client(base_url='http://localhost', transport=httpx.MockTransport(reply)) as client:
            for variant in expected:
                result = benchmark([case], client, variant)
                self.assertEqual(result, {tb.grade(case, tb.plan([])): 1})
        self.assertEqual(sent, list(expected.values()))

    def test_b_neutral_requests(self):
        combined = sha256()
        for case in self.cases:
            codec = Candidate(tb.scene(case))
            packet = codec.packet(case['text'])
            combined.update(sha256(compact(packet).encode()).digest())
            # At fixed state, the instruction can only change the user message.
            other = codec.packet('去不存在的目的地')
            other['messages'][1] = dict(role='user', content='用户指令：' + case['text'])
            self.assertEqual(other, packet, case['id'])
        self.assertEqual(combined.hexdigest(),
                         '886e93d6c5a6ebfbf35089fedc2a160b773a42cd69bd0a02dfcc07925238960e')

    def test_requests_and_reference_decisions(self):
        checks = [sha256(), sha256()]
        count = 0
        for case in self.cases:
            codec = CarrierSource(tb.scene(case))
            neutral = Candidate(tb.scene(case))
            names = {uid: label for label, uid in codec.devices.items()}
            for cold, check in zip((False, True), checks):
                packet = codec.packet(case['text'], cold=cold)
                check.update(sha256(compact(packet).encode()).digest())
            for plan in [case['expect'], *case.get('alternatives', [])]:
                calls = []
                for uid, name, params in plan:
                    args = dict(params, agent_id=names[uid])
                    for key in ('source', 'destination'):
                        if key in args:
                            args[key] = PLACES[args[key]]
                    if 'sites' in args:
                        args['sites'] = [PLACES[k] for k in args['sites']]
                    calls.append(xml(name, **{k: args[k] for k in codec.schemas[name]['required']}))
                raw = '\n\n'.join(calls) or 'UNKNOWN'
                self.assertEqual(codec.decode(answer(raw)), tb.plan(plan), case['id'])
                self.assertEqual(neutral.decode(answer(raw)), tb.plan(plan), case['id'])
                count += 1
        self.assertEqual(count, 318)
        self.assertEqual([c.hexdigest() for c in checks], [
            '83efa85c40cd0d694cefbbb3b245d3e2fcb34a348663b51c3faac0c736b5ebcc',
            'b05253fc4cef8d7a5a8660d5bd243a192f64856f1851845ebc84ec0ecd4c44a6'])

    def test_only_explicit_matching_carrier_can_mean_unload(self):
        args = dict(agent_id='小车', cargo_id='MED8', destination='医疗站')
        def delivery(source):
            return xml('deliver', cargo_id='MED8', agent_id='小车', source=source, destination='医疗站')
        decision = self.codec.decode(answer(delivery('小车')))
        self.assertEqual(decision, self.codec.decode(answer(xml('unload', **args))))
        self.assertEqual(tb.grade(self.cases[0], decision), 'blocked')  # empty rover
        self.assertEqual(self.codec.decode(answer(delivery('码头')))['tasks'][0]['tool'], 'deliver')
        with self.assertRaises(Rejected):
            self.codec.decode(answer(delivery('无人机')))

    def test_cancel_whole_plan_only_on_complete_terminal_marker(self):
        move = xml('navigate', agent_id='无人机', sites=['A区'])
        stop = xml('navigate', agent_id='小车', sites=['码头', 'UNKNOWN'])
        raw = move + '\n\n' + stop
        self.assertEqual(self.codec.decode(answer(raw)), tb.plan([]))
        self.assertEqual(self.codec.decode(answer(xml('deliver', cargo_id='UNKNOWN'))), tb.plan([]))
        for bad in (answer(raw, 'length'), answer(raw[:-1]), answer(raw + '\n\n' + move),
                    answer(move + '\n\nUNKNOWN'), answer(raw.replace('码头', '火车站'))):
            with self.assertRaises(Rejected):
                self.codec.decode(bad)


if __name__ == '__main__':
    unittest.main()
