"""Offline adapter tests. No key, model, MCP server or flight required."""
import asyncio
import io
import json
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import agent
from parallel import moving_overlap, segment_gap

import httpx
from agent import FLEET_CASES, CASES, Rejected, decide, execute, parse_decision, request_body
import rover_contract
from mcp_contract import PROFILE, TOOLS
from operations import initial


def request(text='飞到通信塔再回来'):
    tools = {k: SimpleNamespace(description=d, inputSchema=s) for k, (d, s) in TOOLS.items()}
    return request_body(text, tools, PROFILE, {'live': False, 'state': 'idle'})


def response(name='fly', args='{"sites":["TOWER"]}', count=1, reason='tool_calls'):
    call = {'type': 'function', 'function': {'name': name, 'arguments': args}}
    return {'choices': [{'finish_reason': reason, 'message': {'tool_calls': [call]*count}}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 5}}


def fleet_request(text):
    def tools(spec):
        return {k:SimpleNamespace(description=d,inputSchema=s) for k,(d,s) in spec.items()}
    state = {'live':False,'state':'idle'}
    return request_body(text,tools(TOOLS),PROFILE,state,
                        (tools(rover_contract.TOOLS),rover_contract.PROFILE,state))


class AdapterTests(unittest.TestCase):
    def test_local_telemetry_changes_do_not_shift_inventory(self):
        tools = {k: SimpleNamespace(description=d,inputSchema=s) for k,(d,s) in TOOLS.items()}
        state = dict(live=False,state='idle',done=True,sim_battery_pct=88.25,
                     position_m=[0,0,0],payload_kg=0,cargo=initial()['cargo'])

        def payload(text,queueable=()):
            body = agent.build_request(text,[(tools,PROFILE,state)],queueable=queueable)
            before = json.dumps(body)
            local = agent.local_request(body)
            self.assertEqual(json.dumps(body),before)
            self.assertEqual(local['tools'],body['tools'])
            self.assertTrue(local['messages'][-1]['content'].endswith(text))
            self.assertEqual([m['role'] for m in local['messages']],['system','user','user'])
            return [m['content'] for m in local['messages']]

        normal = payload('巡检B区')
        state.update(sim_battery_pct=9.12,position_m=[3.5,2,1])
        low = payload('去充电')
        self.assertEqual(normal[:-1],low[:-1])
        self.assertIn('低电量',low[-1])
        self.assertIn('"sim_battery_pct":9.12',low[-1])
        self.assertIn('"position_m":[3.5,2,1]',low[-1])
        self.assertNotIn('88.25',''.join(low))
        self.assertNotIn('巡检B区',''.join(low))
        state.update(state='busy',done=False)
        self.assertIn('可排队',payload('巡检A区',[PROFILE['agent_id']])[-1])
        self.assertIn('不可派单',payload('巡检A区')[-1])

    def test_local_inventory_tracks_pickup_without_retaining_old_permissions(self):
        tools = {k: SimpleNamespace(description=d,inputSchema=s) for k,(d,s) in TOOLS.items()}
        state = dict(live=False,state='idle',done=True,sim_battery_pct=88,
                     payload_kg=0,cargo=initial()['cargo'])
        def snapshot():
            body = request_body('查看库存',tools,PROFILE,state)
            return '\n'.join(m['content'] for m in agent.local_request(body)['messages'][1:])
        before = snapshot()
        self.assertIn('"loadable_ids":["KIT05"]',before)
        next(c for c in state['cargo'] if c['id']=='KIT05').update(site=None,carrier=PROFILE['agent_id'])
        state['payload_kg'] = 0.5
        after = snapshot()
        self.assertIn('"loadable_ids":[]',after)
        self.assertIn('"carrier":"drone-01"',after)
        self.assertIn('"payload_kg":0.5',after)

    def test_local_status_follows_the_current_roster(self):
        tools = {k:SimpleNamespace(description=d,inputSchema=s) for k,(d,s) in rover_contract.TOOLS.items()}
        def rover(uid,position,battery):
            profile = dict(rover_contract.PROFILE,agent_id=uid)
            state = dict(live=False,state='idle',done=True,sim_battery_pct=battery,
                         position_m=position,payload_kg=0,cargo=initial()['cargo'])
            return tools,profile,state
        a = rover('cart-43',[-1.875,0.,0.],8.325)
        b = rover('cart-44',None,92.125)
        def request(devices):
            return agent.local_request(agent.build_request('前往码头',devices))
        first = request([a,b])['messages'][-1]['content']
        self.assertIn('cart-43',first)
        self.assertIn('"position_m":[-1.875,0.0,0.0]',first)
        self.assertIn('"sim_battery_pct":8.325',first)
        single = request([b])
        self.assertNotIn('cart-43',agent.compact(single))
        last = single['messages'][-1]['content']
        self.assertIn('cart-44',last)
        self.assertIn('"sim_battery_pct":92.125',last)
        self.assertNotIn('position_m',last)

    def test_model_sees_capabilities_not_a_fixed_dispatch(self):
        def device(spec,pct,held=0):
            tools = {k:SimpleNamespace(description=d,inputSchema=s) for k,(d,s) in spec.TOOLS.items()}
            return tools,spec.PROFILE,dict(live=False,state='idle',done=True,sim_battery_pct=pct,
                                           payload_kg=held,cargo=initial()['cargo'])
        devices = [device(agent.mcp_contract,10),device(rover_contract,100)]
        req = agent.build_request('立刻去巡检B区。',devices)
        prompt = req['messages'][0]['content']
        self.assertIn('"loadable_ids":["KIT05"]',prompt)
        self.assertIn('"loadable_ids":["MED8","KIT05","BOX1","BOX10"]',prompt)
        self.assertIn('低电量，仅可申请充电',prompt)
        inspect = next(t['function'] for t in req['tools'] if t['function']['name']=='inspect')
        self.assertEqual(inspect['parameters']['properties']['agent_id']['enum'],['drone-01','rover-01'])
        self.assertEqual(prompt,agent.build_request('搬运物资',devices)['messages'][0]['content'])
        self.assertNotIn('states',json.loads(json.dumps(req)))

    def test_fleet_contract(self):
        for text, name, sites in FLEET_CASES:
            body = fleet_request(text)
            args = sites if name=='parallel' else ({'sites':sites} if sites else {})
            with self.subTest(text=text):
                self.assertEqual(parse_decision(response(name,json.dumps(args)),body),(name,sites))

    def test_parallel_not_partially_executed(self):
        req = fleet_request('沿路开到医疗站，同时前往通信塔悬停')
        one = response('drive','{"sites":["MEDBAY"]}')
        two = response('fly')
        two['choices'][0]['message']['tool_calls'].extend(one['choices'][0]['message']['tool_calls'])
        self.assertEqual(parse_decision(two,req),('parallel',{'drive':['MEDBAY'],'fly':['TOWER']}))
        for result in (one,response('fly'),response('drive',count=2),response('plan_drive'),
                       response('parallel','{"drive":["TOWER"],"fly":["MEDBAY"]}'),
                       response('parallel','{"drive":["MEDBAY"]}'),
                       response('parallel','{"drive":["MEDBAY"],"fly":["MARS"]}')):
            with self.assertRaises(Rejected):
                parse_decision(result,req)

    def test_pair_validation(self):
        plan = {'drive':['MEDBAY'],'fly':['TOWER']}
        pair = response('parallel',json.dumps(plan))
        for text in ('小车去医疗站','小车去医疗站，同时让小车去通信塔',
                     '只预览小车去医疗站，同时无人机去通信塔','小车去医疗站，同时无人机去通信塔和 B 区',
                     '小车飞去医疗站，同时无人机去通信塔'):
            with self.subTest(text=text), self.assertRaises(Rejected):
                parse_decision(pair,fleet_request(text))
        self.assertEqual(parse_decision(pair,fleet_request('无人机去通信塔，同时小车去医疗站')),('parallel',plan))

    def test_segment_gap(self):
        self.assertEqual(segment_gap((0,0),(2,0),(1,-1),(1,1)),0)
        self.assertEqual(segment_gap((0,0),(2,0),(0,2),(2,2)),2)
        self.assertEqual(segment_gap((0,0),(0,0),(-2,0),(-1,0)),1)

    def test_overlap_skips_gaps_and_stationary(self):
        air = [dict(time=t,in_air='True',speed_m_s=.8) for t in (0,.1,.2,2,2.1)]
        ground = [dict(time=t,v=.5) for t in (.05,.15,.25,2,2.1)]
        ground[-1]['v']=0
        self.assertEqual(moving_overlap(air,ground),.15)

    def test_high_crossing_dispatches_both(self):
        link = (None,None,dict(backend='dry-run'))
        plans = [[{'points_m':[[0,0,3],[2,0,3]]}],[{'points_m':[[1,-1,0],[1,1,0]]}]]
        with patch.object(agent,'preview',AsyncMock(side_effect=plans)), patch.object(
                agent,'ready',AsyncMock()), patch.object(agent,'start_and_monitor',AsyncMock()) as start:
            result = asyncio.run(agent.run_pair(link,link,{'fly':['TOWER'],'drive':['MEDBAY']}))
        self.assertEqual(start.await_count,2)
        self.assertEqual(result['planned_gap_m'],0)
        plans[0][0]['points_m'][0][2] = 0
        with self.assertRaises(Rejected):
            agent.route_gap(*plans)

    def test_pair_failure_stops_peer(self):
        link = (None,None,dict(backend='dry-run'))
        plans = [[{'points_m':[[0,0,3],[2,0,3]]}],[{'points_m':[[0,3,0],[1,3,0]]}]]
        async def dispatch(_,action,sites):
            if action=='drive':
                raise Rejected('simulated failure')
            await asyncio.sleep(5)
        with patch.object(agent,'preview',AsyncMock(side_effect=plans)), patch.object(
                agent,'ready',AsyncMock()), patch.object(agent,'stop_session',AsyncMock()) as stop, patch.object(
                agent,'start_and_monitor',dispatch), self.assertRaises(ExceptionGroup):
            asyncio.run(agent.run_pair(link,link,{'fly':['TOWER'],'drive':['MEDBAY']}))
        self.assertEqual(stop.await_count,2)

    def test_three_decisions(self):
        for text, name, sites in CASES:
            args = {'sites': sites} if sites else {}
            self.assertEqual(parse_decision(response(name, json.dumps(args)), request(text)), (name, sites))

    def test_forbidden_calls(self):
        for result in [response(count=0), response(count=2), response(reason='length'),
                       response('emergency_stop', '{}'), response('UNKNOWN', '{"sites":[]}')]:
            with self.subTest(result=result), self.assertRaises(Rejected):
                parse_decision(result, request())

    def test_invalid_arguments(self):
        for args in ['{"sites":["TOWER"],"sites":["DOCK"]}', '{"sites":["TOWER"],"timeout_s":10}',
                     '{"sites":["TOWER"],"backend":"sitl"}', '{"sites":["TOWER","TOWER"]}',
                     '{"sites":["MARS"]}', '{"sites":[]}', '{"sites":["BASE"]}', '{"x":1}']:
            with self.subTest(args=args), self.assertRaises(Rejected):
                parse_decision(response(args=args), request())

    def test_preview_cannot_start_flight(self):
        for text in ['去通信塔的路线预览', '看看通信塔怎么走，别起飞', '只规划去通信塔，别执行',
                     '给通信塔送两公斤货物', 'preview route to tower']:
            with self.subTest(text=text), self.assertRaises(Rejected):
                parse_decision(response(), request(text))

    def test_unknown_never_dispatched(self):
        session = AsyncMock()
        with redirect_stdout(io.StringIO()):
            asyncio.run(execute((session, {}, {}), 'UNKNOWN', []))
        self.assertEqual(session.mock_calls, [])

    def test_secret_not_in_prompt(self):
        with self.assertRaises(Rejected):
            request('sk-' + 'x' * 32)

    def test_official_host_only_no_retry_or_error_body(self):
        sent = []
        def handler(req):
            sent.append(req)
            self.assertEqual(str(req.url), 'https://api.deepseek.com/chat/completions')
            self.assertEqual(req.headers['Authorization'], 'Bearer fake-credential')
            self.assertNotIn(b'fake-credential', req.content)
            return httpx.Response(401, text='fake-credential')

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                await decide(client, 'fake-credential', request())

        with self.assertRaises(Rejected) as error:
            asyncio.run(run())
        self.assertEqual(len(sent), 1)
        self.assertNotIn('fake-credential', str(error.exception))

    def test_malformed_output(self):
        async def run():
            def handler(req):
                return httpx.Response(200, json=response(args='{'))
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                await decide(client, 'fake-credential', request())

        with redirect_stdout(io.StringIO()), self.assertRaises(Rejected):
            asyncio.run(run())

    def test_lfm3_dispatch_and_refusals(self):
        body = fleet_request('小车去医疗站')
        async def run():
            result = dict(response('drive','{"sites":["MEDBAY"]}'),model=agent.LOCAL_MODEL)
            def handle(req):
                self.assertEqual(str(req.url),'http://127.0.0.1:8080/v1/chat/completions')
                self.assertNotIn('authorization',req.headers)
                self.assertNotIn(b'fake-credential',req.content)
                payload = json.loads(req.content)
                self.assertNotIn('thinking',payload)
                self.assertEqual(payload['model'],agent.LOCAL_MODEL)
                self.assertEqual(payload['tools'],body['tools'])
                return httpx.Response(200,json=result)
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                stats,trace = {},{}
                async def send():
                    return await decide(client,'fake-credential',body,local=True,metrics=stats,trace=trace)
                self.assertEqual(await send(),('drive',['MEDBAY']))
                self.assertEqual(stats['model'],agent.LOCAL_MODEL)
                result['choices'] = response('drive','{"sites":["CHARGER","MEDBAY"]}')['choices']
                self.assertEqual(await send(),('drive',['CHARGER','MEDBAY']))
                self.assertEqual(trace['choices'],result['choices'])
                result['choices'] = [dict(finish_reason='stop',message=dict(content='UNKNOWN'))]
                self.assertEqual(await send(),('UNKNOWN',[]))
                result['choices'][0]['message']['content']='drive({"sites":["MEDBAY"]})'
                with self.assertRaises(Rejected):
                    await send()
                self.assertEqual(trace['choices'],result['choices'])
                result.update(response('drive','{"sites":["MEDBAY"]}'),model='other')
                with self.assertRaisesRegex(Rejected,'模型'):
                    await send()
        with redirect_stdout(io.StringIO()):
            asyncio.run(run())

    def test_lfm3_offline_never_falls_back(self):
        urls = []
        def offline(req):
            urls.append(str(req.url))
            raise httpx.ConnectError('offline')
        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(offline)) as client:
                await decide(client,None,request(),local=True)
        with self.assertRaisesRegex(Rejected,'lfm3 start'):
            asyncio.run(run())
        self.assertEqual(urls,[agent.LOCAL_URL+'/chat/completions'])


if __name__ == '__main__':
    unittest.main()
