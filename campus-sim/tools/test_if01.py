"""Offline tests. Add the directory containing inference_backend.py to PYTHONPATH
to also run the upstream IF-01 MockRuleBackend and PCGPUBackend contract checks.
"""
from email.message import Message
from functools import partial
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from bench_v2 import snapshot
from harness_v2.if01 import infer_if01
from harness_v2.scheduler import Harness
from parallel import Rejected

try:
    import inference_backend as api
except ModuleNotFoundError as e:
    if e.name != 'inference_backend':
        raise
    api = None


GO = '{"tasks":[{"device":"rover","action":"navigate","sites":["DOCK"]}]}'
UNKNOWN = '{"refusal":"UNKNOWN"}'


class IF01(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.job = dict(text='无人机去通信塔。', metrics={})
        self.view = snapshot(dict(battery=[85, 85]))
        caps = SimpleNamespace(backend_name='fixture', interface_version='IF-01',
                               messages=True, json_schema_mode='client-validation')
        self.backend = Mock(capabilities=caps)
        data = dict(interface_version='IF-01', backend_name='fixture', request_id='qid',
                    ok=True, error=None, text=GO, parsed_json=json.loads(GO), model_id='model',
                    prompt_tokens=None, completion_tokens=None, total_ms=20.0,
                    tok_per_s=None, ttft_ms=None, tpot_ms=None)
        self.backend.generate.return_value = SimpleNamespace(**data, to_dict=lambda: data)
        self.planner = partial(infer_if01, backend=self.backend,
                               request_cls=partial(SimpleNamespace, request_id='qid'))

    async def test_one_call_no_semantic_override(self):
        decision = await self.planner(self.job, self.view)
        self.backend.generate.assert_called_once()
        request, = self.backend.generate.call_args.args
        self.assertTrue(request.messages[-1]['content'].endswith(self.job['text']))
        self.assertTrue(request.grammar_or_schema)
        self.assertEqual(request.temperature, 0)
        self.assertEqual(decision, dict(tasks=[dict(agent_id='rover-01', tool='navigate', args=dict(sites=['DOCK']))]))
        self.assertEqual(self.job['modelOutput']['text'], GO)
        self.assertIsNone(self.job['metrics']['prompt_tokens'])
        self.assertIsNone(self.job['metrics']['decode_tps'])

    async def test_scheduler_revalidates_current_state(self):
        with patch('dispatch_runtime.World.read', return_value={}):
            hub = Harness(backend=self.planner)
        job = dict(self.job, mode='dry-run')
        changed = snapshot(dict(battery=[85, 5]))
        with patch('harness_v2.world.capture', side_effect=[self.view, changed]) as capture:
            with self.assertRaisesRegex(Rejected, '电量'):
                await hub.decide(job, self.view.links)
        self.assertEqual(capture.await_count, 2)
        self.backend.generate.assert_called_once()
        self.assertNotIn('calls', job)

    async def test_no_silent_fallback(self):
        for variant in ('BA', 'BB'):
            with self.assertRaises(Rejected):
                await self.planner(self.job, self.view, variant=variant)
        self.backend.capabilities.interface_version = 'IF-99'
        with self.assertRaises(Rejected):
            await self.planner(self.job, self.view)
        self.backend.generate.assert_not_called()

    async def test_mismatched_response_rejected_without_retry(self):
        original = self.backend.generate.return_value
        for change in (dict(request_id='other'), dict(interface_version='IF-02'), dict(ok=False),
                       dict(backend_name='other'), dict(parsed_json=json.loads(UNKNOWN)),
                       dict(error={'code': 'timeout'}), dict(text='malformed'), dict(completion_tokens=256)):
            with self.subTest(change=change):
                self.backend.generate.reset_mock()
                self.backend.generate.return_value = SimpleNamespace(**(vars(original) | change))
                with self.assertRaises(Rejected):
                    await self.planner(self.job, self.view)
                self.backend.generate.assert_called_once()

    @unittest.skipUnless(api, 'Add IF-01 host directory to PYTHONPATH')
    async def test_upstream_mock_response_and_schema_failure(self):
        for variant in ('AA', 'AB'):
            plan = await infer_if01(self.job, self.view, api.MockRuleBackend(UNKNOWN),
                                    api.GenerateRequest, variant=variant)
            self.assertEqual(plan, {'refusal': 'UNKNOWN'})
            self.assertEqual(self.job['modelOutput']['evidence'], 'mock')
        with self.assertRaises(Rejected):
            await infer_if01(self.job, self.view, api.MockRuleBackend('{"invalid":true}'), api.GenerateRequest)
        self.assertFalse(self.job['modelOutput']['ok'])

    @unittest.skipUnless(api, 'Add IF-01 host directory to PYTHONPATH')
    async def test_upstream_pc_http_payload_and_usage(self):
        response = BytesIO(json.dumps(dict(model='fixture', choices=[dict(message=dict(content=GO))],
                                           usage=dict(prompt_tokens=345, completion_tokens=21))).encode())
        response.headers = Message()
        response.headers['Content-Type'] = 'application/json'
        with patch.object(api, '_post', return_value=response) as post:
            plan = await infer_if01(self.job, self.view, api.PCGPUBackend('fixture', stream=False),
                                    api.GenerateRequest, max_new_tokens=96)
        post.assert_called_once()
        payload = post.call_args.args[1]
        self.assertEqual(payload['max_tokens'], 96)
        self.assertEqual(payload['response_format']['type'], 'json_schema')
        self.assertIs(payload['response_format']['json_schema']['strict'], True)
        self.assertEqual(plan['tasks'][0]['agent_id'], 'rover-01')
        self.assertEqual(self.job['metrics']['prompt_tokens'], 345)
        self.assertIsNone(self.job['metrics']['ttft_ms'])


if __name__ == '__main__':
    unittest.main()
