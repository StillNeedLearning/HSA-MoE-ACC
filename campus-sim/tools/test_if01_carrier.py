"""IF-01 carrier-source tests with no server or device. Optionally use host/inference_backend.py."""
from functools import partial
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from bench_v2 import snapshot
from harness_v2.carrier import CarrierSource, preset
from harness_v2.if01 import infer_if01
from harness_v2.if01_llama import CarrierLlamaBackend
from harness_v2.scheduler import Harness
from model_config import LOCAL_MODEL
from parallel import Rejected

try:
    import inference_backend as api
except ModuleNotFoundError as exc:
    if exc.name != 'inference_backend':
        raise
    api = None


class Reply(SimpleNamespace):
    def to_dict(self):
        return vars(self).copy()


class Fixture:
    BackendCapabilities = staticmethod(lambda name, **kw: SimpleNamespace(
        backend_name=name, interface_version='IF-01', messages=True, **kw))
    GenerateRequest = staticmethod(lambda **kw: SimpleNamespace(
        request_id=uuid4().hex, simulated_tok_per_s=None, validate=lambda: None, **kw))
    GenerateResponse = staticmethod(lambda **kw: Reply(
        ok=True, error=None, text='', parsed_json=None, interface_version='IF-01',
        backend_metrics={}, metric_sources={}, prompt_tokens=None, completion_tokens=None,
        ttft_ms=None, tpot_ms=None, tok_per_s=None, **kw))


MOVE = ('<tool_call>\n<function=navigate>\n<parameter=agent_id>\n小车\n</parameter>\n'
        '<parameter=sites>\n["码头"]\n</parameter>\n</function>\n</tool_call>')
ABORT = '<tool_call>\n<function=deliver>\n<parameter=cargo_id>\nUNKNOWN\n</parameter>\n</function>\n</tool_call>'


def response(text=MOVE, finish='stop', **fields):
    msg = dict(role='assistant', content=text, **fields)
    return httpx.Response(200, request=httpx.Request('POST', 'http://127.0.0.1'),
                          json=dict(model=LOCAL_MODEL, choices=[dict(finish_reason=finish, message=msg)],
                                    usage=dict(prompt_tokens=445, completion_tokens=28)))


class CarrierIF01(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.job = dict(text='让小车去码头', mode='dry-run', metrics={})
        self.view = snapshot(dict(battery=[85, 85]))
        self.api = api or Fixture
        self.backend = CarrierLlamaBackend(self.api)
        self.planner = partial(infer_if01, backend=self.backend, request_cls=self.api.GenerateRequest)
        self.post = self.enterContext(patch('harness_v2.if01_llama.httpx.post', return_value=response()))

    async def test_real_preset_and_decision(self):
        result = await self.planner(self.job, self.view, variant='carrier-source')
        self.post.assert_called_once()
        payload = self.post.call_args.kwargs['json']
        self.assertEqual(payload['messages'], CarrierSource(self.view).messages(self.job['text']))
        self.assertEqual(payload['grammar'], preset())
        self.assertNotIn('response_format', payload)
        self.assertEqual(result, dict(tasks=[dict(agent_id='rover-01', tool='navigate', args=dict(sites=['DOCK']))]))
        self.assertEqual(self.job['modelOutput']['text'], MOVE)
        self.assertEqual(self.job['metrics']['prompt_tokens'], 445)
        self.assertIsNone(self.job['metrics']['ttft_ms'])

    async def test_whole_plan_refusal(self):
        for raw in ('UNKNOWN', MOVE + '\n\n' + ABORT):
            self.post.return_value = response(raw)
            self.assertEqual(await self.planner(self.job, self.view), {'refusal': 'UNKNOWN'})

    async def test_no_partial_or_mixed_execution(self):
        for reply in (response(finish='length'), response(finish=None), response(MOVE[:-1]),
                      response(tool_calls=[{}]), response('{"tasks":[]}'), response(MOVE + '\n\n' + ABORT[:-1])):
            self.post.reset_mock()
            self.post.return_value = reply
            with self.assertRaises(Rejected):
                await self.planner(self.job, self.view)
            self.post.assert_called_once()

    async def test_no_fallback(self):
        with self.assertRaises(Rejected):
            await self.planner(self.job, self.view, variant='AB')
        old = Mock(capabilities=SimpleNamespace(interface_version='IF-01', messages=True,
                                               json_schema_mode='client-validation'))
        with self.assertRaises(Rejected):
            await self.planner(self.job, self.view, backend=old, variant='carrier-source')
        old.generate.assert_not_called()
        self.backend.carrier_preset_sha256 = 'different'
        with self.assertRaises(Rejected):
            await self.planner(self.job, self.view)
        self.post.assert_not_called()

    async def test_changed_catalog_and_timeout(self):
        self.view.links.pop('rover-01')
        with self.assertRaises(Rejected):
            await self.planner(self.job, self.view)
        self.post.assert_not_called()
        self.post.side_effect = httpx.ReadTimeout('timeout')
        with self.assertRaises(Rejected):
            await self.planner(self.job, snapshot(dict(battery=[85, 85])))
        self.post.assert_called_once()
        self.assertFalse(self.job['modelOutput']['ok'])
        self.assertEqual(self.job['modelOutput']['text'], '')

    async def test_end_evidence_and_budget(self):
        original = self.backend.generate
        for change in (dict(backend_metrics={}), dict(completion_tokens=256),
                       dict(request_id='other'), dict(parsed_json={})):
            def altered(request):
                result = original(request)
                for key, value in change.items():
                    setattr(result, key, value)
                return result
            with patch.object(self.backend, 'generate', altered), self.assertRaises(Rejected):
                await self.planner(self.job, self.view)

    async def test_scheduler_still_checks_new_state(self):
        with patch('dispatch_runtime.World.read', return_value={}):
            hub = Harness(backend=self.planner)
        changed = snapshot(dict(battery=[85, 5]))
        with patch('harness_v2.world.capture', side_effect=[self.view, changed]) as capture:
            with self.assertRaisesRegex(Rejected, '电量'):
                await hub.decide(self.job, self.view.links)
        self.assertEqual(capture.await_count, 2)
        self.assertNotIn('calls', self.job)


if __name__ == '__main__':
    unittest.main()
