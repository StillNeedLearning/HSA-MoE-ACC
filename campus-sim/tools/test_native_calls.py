"""Offline contract and one-inference regression tests for the local 2B adapter."""
from copy import deepcopy
import json
import unittest
import httpx

import bench_v2 as bench
from testbench import tb
import model_config
from harness_v2 import inference, validation
from harness_v2.native import Catalog
from parallel import Rejected

D,R='drone-01','rover-01'


def response(*pairs):
    calls=[dict(type='function',function=dict(name=k,arguments=json.dumps(a,ensure_ascii=False)))
           for k,a in pairs]
    return dict(finish_reason='tool_calls',message=dict(role='assistant',content='',tool_calls=calls))


def snapshot():
    return bench.snapshot(dict(battery=[82,77]))


class LocalTools(unittest.TestCase):
    def test_device_and_tool_names(self):
        view=snapshot()
        before=deepcopy(view.links[D][1]['deliver'].inputSchema)
        c=Catalog(view)
        one,two=c.packet('xyz'),c.packet('abc')
        for packet in (one,two):
            self.assertNotIn('grammar',packet)
            self.assertEqual([m['role'] for m in packet['messages']],['system','user'])
            packet['messages'][1]['content']=packet['messages'][1]['content'][:-3]
        self.assertEqual(one,two)
        self.assertEqual(before,view.links[D][1]['deliver'].inputSchema)
        self.assertEqual(set(c.schemas),{'navigate','inspect','recharge','plan_route','pickup','unload','deliver','UNKNOWN'})
        self.assertNotIn('tools',inference.request(view,'xyz',False))
        self.assertIn('MED8', c.state)

    def test_extra_rover_and_limited_capabilities(self):
        v=snapshot()
        uid='cart-43'
        _,tools,p=v.links[R]
        v.links[uid]=(None,{'navigate':tools['navigate']},dict(p,agent_id=uid))
        v.states[uid]=deepcopy(v.states[R])
        v.observed[uid]=v.observed[R]
        c=Catalog(v)
        target=c.decode(response(('navigate',dict(agent_id=uid,sites=['基地']))))
        self.assertEqual(target['tasks'][0]['agent_id'],uid)
        for device in (uid,'小车'):
            with self.assertRaises(Rejected):
                c.decode(response(('recharge',dict(agent_id=device))))

    def test_ordered_routes_and_tasks(self):
        v=snapshot()
        c=Catalog(v)
        plan=c.decode(response(('inspect',dict(agent_id='无人机',sites=['码头','B区'])),
                               ('recharge',dict(agent_id='无人机')),
                               ('navigate',dict(agent_id='小车',sites=['医疗站','基地']))))
        rows=validation.authorize(plan,v)
        self.assertEqual(rows[0]['args']['sites'],['DOCK','ZONE_B'])
        self.assertEqual(rows[2]['args']['sites'],['MEDBAY','BASE'])
        self.assertEqual([[r['tool'] for r in group] for group in validation.batches(rows)],
                         [['inspect','navigate'],['recharge']])

    def test_inventory_and_fresh_authorization(self):
        v=snapshot()
        c=Catalog(v)
        args=dict(agent_id='小车',cargo_id='MED8',source='码头',destination='A区')
        plan=c.decode(response(('deliver',args)))
        call,=validation.authorize(plan,v)
        self.assertEqual(call['args'],dict(cargo_id='MED8',source='DOCK',destination='ZONE_A'))
        heavy=c.decode(response(('deliver',dict(args,agent_id='无人机'))))
        with self.assertRaises(Rejected):
            validation.authorize(heavy,v)
        next(i for i in v.cargo if i['id']=='MED8')['site']='MEDBAY'
        with self.assertRaises(Rejected):
            validation.authorize(plan,v)
        self.assertEqual(plan['tasks'][0]['args']['source'],'DOCK')
        self.assertEqual(Catalog(v).schemas,c.schemas)

    def test_offline_carrier_and_no_stale_alias(self):
        v=snapshot()
        next(i for i in v.cargo if i['id']=='MED8').update(site=None,carrier=R)
        v.links.pop(R)
        c=Catalog(v)
        self.assertIn('@'+R,c.state)
        self.assertNotIn('小车',c.devices)
        with self.assertRaises(Rejected):
            c.decode(response(('recharge',dict(agent_id='小车'))))

    def test_only_explicit_refusal(self):
        c=Catalog(snapshot())
        decline=('UNKNOWN',{})
        go=('navigate',dict(agent_id='小车',sites=['码头']))
        pure=dict(finish_reason='stop',message=dict(content='UNKNOWN'))
        for choice in (response(decline),pure):
            self.assertEqual(c.decode(choice),{'refusal':'UNKNOWN'})
        mixed=response(go)
        mixed['message']['content']='UNKNOWN'
        duplicate=response(go)
        duplicate['message']['tool_calls'][0]['function']['arguments']='{"agent_id":"小车","agent_id":"无人机","sites":["码头"]}'
        for choice in (response(decline,go),response(go,decline),mixed,duplicate,
                       response(('return_home',{})),response(('navigate',dict(go[1],unsafe=True))),
                       response(('navigate',dict(go[1],sites=['不存在']))),
                       response(('inspect',dict(go[1],sites=['基地']))),
                       dict(response(go),finish_reason='length'),response(),
                       dict(pure,message=dict(content='rover-01 navigate DOCK'))):
            with self.assertRaises(Rejected):
                c.decode(choice)


class OfflineInference(unittest.IsolatedAsyncioTestCase):
    async def test_one_post_no_semantic_rewrite_or_retry(self):
        seen=[]
        # Deliberate semantic mismatch. Only the grader should decide if it matches the request.
        choice=response(('navigate',dict(agent_id='小车',sites=['A区'])))
        def send(request):
            self.assertNotIn('authorization',request.headers)
            seen.append(json.loads(request.content))
            return httpx.Response(200,json=dict(model=model_config.LOCAL_MODEL,choices=[choice]))
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
            v=snapshot()
            job=dict(engine='lfm3',metrics={},text='无人机巡检通信塔')
            plan=await inference.infer(job,v,client=client)
            self.assertEqual(seen,[inference.request(v,job['text'])])
            self.assertEqual(plan['tasks'][0]['agent_id'],R)
            self.assertEqual(plan['tasks'][0]['args']['sites'],['ZONE_A'])
            case = dict(battery=[82,77], expect=[[D,'inspect',dict(sites=['TOWER'])]])
            self.assertEqual(tb.grade(case,plan), 'admitted')
            self.assertEqual(job['modelOutput']['choices'][0]['message'], choice['message'])
            choice['message']['tool_calls'][0]['function']['arguments']='{'
            with self.assertRaises(Rejected):
                await inference.infer(job,v,client=client)
            self.assertEqual(len(seen),2)


if __name__=='__main__':
    unittest.main()
