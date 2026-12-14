"""Offline checks for split isolation, inference adapters and automatic release gates."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
import agent
import night_data as data
import night_batch as batch
import night_report
import night_run
from dispatch_profiles import PROFILES, adapt
from verified_profile import eligible, recommended


class NightTests(unittest.TestCase):
    def test_balanced_screen_independent_of_holdout(self):
        sample = batch.test_subset('screen')
        self.assertEqual(len(sample),32)
        self.assertTrue(all(c['split']=='dev' for c in sample))
        self.assertEqual(len(set(c['id'] for c in sample)),32)
        self.assertEqual(len(set(c['group'] for c in sample)),8)
        for c in sample:
            self.assertEqual(sum(d['group']==c['group'] for d in sample),4)

    def test_variants_are_only_model_side_and_never_hide_unknown(self):
        case=data.dataset('dev')[0]
        body,_=data.bench.inputs(case)
        payload=agent.local_request(body)
        saved=deepcopy(payload)
        for name in PROFILES:
            with self.subTest(profile=name):
                out=adapt(payload,name)
                self.assertEqual(payload,saved)
                self.assertEqual(body['tools'],saved['tools'])
                self.assertTrue(out['messages'][-1]['content'].endswith(case['text']))
                self.assertIn('UNKNOWN',[f['function']['name'] for f in out['tools']])
                self.assertEqual(out['model'],payload['model'])
        self.assertEqual(payload,adapt(payload,'baseline'))

    def test_release_gates(self):
        base=dict(n=50,correct=40,false_accept=1,wrong_actions=3,median_ms=4400)
        self.assertTrue(eligible(base,dict(base,median_ms=4100),50))
        for diff in [dict(n=49),dict(correct=39),dict(false_accept=2,correct=43),dict(wrong_actions=4),dict(median_ms=4800)]:
            self.assertFalse(eligible(base,dict(base,**diff),50))
        with patch.dict('os.environ',CAMPUS_LFM3_BASELINE='1'):
            self.assertIsNone(recommended())

    def test_validation_rejects_hallucinated_args_even_with_catalog(self):
        async def run():
            def reply(request):
                self.assertIn('E1=',json.loads(request.content)['messages'][0]['content'])
                call=dict(type='function',function=dict(name='fly',arguments='{"sites":["ABSENT"]}'))
                return httpx.Response(200,json=dict(model=agent.LOCAL_MODEL,usage=dict(prompt_tokens=20,completion_tokens=10),
                                     choices=[dict(finish_reason='tool_calls',message=dict(tool_calls=[call]))]))
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                row=await data.measure(client,data.dataset('dev')[0],profile='catalog')
            self.assertFalse(row['passed'])
            self.assertIsNone(row['actual'])
            self.assertEqual(row['error_stage'],'parse')
        asyncio.run(run())

    def test_timeout_is_never_a_model_refusal(self):
        async def run():
            def timeout(request):
                raise httpx.ReadTimeout('timed out')
            async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
                row=await data.measure(client,next(c for c in data.dataset('dev') if not c['expect']))
            self.assertFalse(row['passed'])
            self.assertEqual(row['error_stage'],'transport')
            self.assertEqual(night_report.stats([row])['refused'],0)
            self.assertEqual(night_report.stats([row])['transport'],1)
        asyncio.run(run())

    def test_checkpoint_resume_and_no_test_before_freeze(self):
        async def run(root):
            from contextlib import asynccontextmanager
            import time
            calls=[]
            @asynccontextmanager
            async def mockserver():
                yield
            async def result(client,case,profile):
                calls.append(case['id'])
                return dict(case=case,actual=None,passed=False,elapsed_ms=50)
            cases=data.dataset('legacy')
            with patch.object(batch,'OUT',root), patch.object(batch.bench,'isolated_server',mockserver), \
                    patch.object(batch,'powered',return_value=True),patch.object(batch,'measure',result), \
                    patch.object(batch.bench,'digest',return_value=batch.WEIGHTS['lfm3'][2]):
                with self.assertRaises(ValueError):
                    await batch.run_batch('test-baseline',phase='test',until=time.time()+60)
                with patch.object(batch,'test_subset',return_value=cases):
                    folder=root/'trial'
                    data.write(folder/'item-000000.json',dict(case=cases[0]))
                    await batch.run_batch('trial',phase='legacy',until=time.time()+60)
                    self.assertEqual(calls,['cold']+[c['id'] for c in cases[1:]])
                    calls.clear()
                    await batch.run_batch('trial',phase='legacy',until=time.time()+60)
                    self.assertFalse(calls)
        with TemporaryDirectory() as d:
            asyncio.run(run(Path(d)))


if __name__=='__main__':
    unittest.main()
