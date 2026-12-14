"""Offline IF-MCP contract, hot reload and dispatch tests against real stdio servers."""
import asyncio
from scenario_test import isolated
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from jsonschema import Draft202012Validator
import httpx

import agent
from check_agent import response
from console_server import Console, make_app
from parallel import Rejected
import registry
from rover_drive import status_path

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


class FleetTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_registry(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/'devices.json'
            original = status_path(MODE)
            baseline = original.read_bytes() if original.exists() else None
            write(path,ORIGINAL)
            hub = Console(path=path)
            url = 'http://127.0.0.1:8782'
            app = make_app(8782,hub)
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),base_url=url,headers={'Origin':url}) as client:
                async def wait(predicate):
                    async with asyncio.timeout(30):
                        while True:
                            state = (await client.get('/api/state')).raise_for_status().json()
                            if predicate(state):
                                return state
                            await asyncio.sleep(.08)

                async def online(n):
                    return await wait(lambda s:s['registryReady'] and len(s['devices'])==n)

                async def send(text,stage):
                    job = (await client.post('/api/jobs',json=dict(text=text,engine='mock',mode=MODE)))
                    uid = job.raise_for_status().json()['id']
                    s = await wait(lambda s: s['job']['id']==uid and
                                   (s['job']['stage']=='running' if stage=='running' else not s['busy']))
                    self.assertEqual(s['job']['stage'],stage,s['job']['error'])
                    return s['job']

                await online(2)
                first = hub.links[MODE]['rover-01']
                write(path,[*ORIGINAL,SECOND])
                s = await online(3)
                self.assertEqual(s['devices']['rover-02']['position'],[-6,0,0])
                self.assertNotIn('rover-02',hub.snapshot('sitl')['devices'])
                self.assertIs(first,hub.links[MODE]['rover-01'])
                link = hub.links[MODE]['rover-02']
                self.assertEqual(link[2]['state_uri'],'agent://rover-02/state')
                self.assertNotEqual(status_path(MODE,'rover-02'),original)
                for bad in ('小车去医疗站','rover-99去医疗站','rover-02飞往通信塔'):
                    self.assertFalse((await send(bad,'rejected'))['tasks'])
                preview = await send('只预览rover-02去码头的路线','preview')
                self.assertEqual(preview['plans']['rover-02'][0]['points_m'][0],[-6,0,0])
                self.assertFalse(preview['tasks'])
                links = hub.links[MODE]
                text = 'rover-02去医疗站'
                body = await agent.fleet_request(text,links)
                schemas = {t['function']['name']:t['function']['parameters'] for t in body['tools']}
                self.assertEqual(set(schemas['drive']['properties']['agent_id']['enum']),{'rover-01','rover-02'})
                self.assertIn('rover-02',body['messages'][0]['content'])
                for bad in ({},{'agent_id':'unknown-01'},{'agent_id':'rover-01'},{'agent_id':'drone-01'}):
                    with self.assertRaises(Rejected):
                        decision = agent.parse_decision(response('drive',json.dumps(dict(sites=['MEDBAY'],**bad))),body)
                        agent.resolve(links,*decision,text)
                tools = deepcopy(list(link[1].values()))
                tools[0].meta['hsa/device']['agent_id']='rover-01'
                with self.assertRaises(Rejected):
                    registry.discover(hub.roster['rover-02'],MODE,tools,(await link[0].list_resources()).resources)
                def scripted(req):
                    self.assertIn('rover-02',req.content.decode())
                    return httpx.Response(200,json=response('drive','{"agent_id":"rover-02","sites":["MEDBAY"]}'))
                async with httpx.AsyncClient(transport=httpx.MockTransport(scripted)) as model:
                    decision = await agent.decide(model,'offline',body)
                calls = agent.resolve(links,*decision,text)
                receipt = await agent.dispatch(links,calls)
                self.assertEqual(receipt['agent_id'],'rover-02')
                self.assertEqual(receipt['visited'],['MEDBAY','BASE'])
                self.assertTrue(receipt['stopped'])
                write(path,[*ORIGINAL,SECOND,FOURTH])
                await online(4)
                paired = '让cart-43去B区，同时让无人机去通信塔'
                pair_body = await agent.fleet_request(paired,links)
                pair = {'drive_id':'cart-43','drive':['ZONE_B'],'fly':['TOWER']}
                decision = agent.parse_decision(response('parallel',json.dumps(pair)),pair_body)
                plan = agent.resolve(links,*decision,paired)
                self.assertEqual({c['agent_id'] for c in plan},{'cart-43','drone-01'})
                another = await send('cart-43去B区','complete')
                self.assertEqual(set(another['tasks']),{'cart-43'})
                self.assertEqual(another['states']['cart-43']['visited'],['ZONE_B'])
                write(path,[*ORIGINAL,SECOND,SECOND])
                await wait(lambda s: not s['registryReady'])
                self.assertEqual((await client.post('/api/jobs',json=dict(text=text,mode=MODE,engine='mock'))).status_code,400)
                write(path,[*ORIGINAL,SECOND])
                await online(3)
                returning = await send('rover-02去码头','running')
                await wait(lambda s:s['devices']['rover-02']['phase']=='driving')
                self.assertEqual((await client.post('/api/return',json={'id':'stale'})).status_code,400)
                self.assertEqual((await client.post('/api/return',json={'id':returning['id']})).status_code,202)
                returned = (await wait(lambda s:not s['busy']))['job']
                self.assertEqual(returned['stage'],'returned',returned.get('error'))
                self.assertTrue(returned['states']['rover-02']['stopped'])
                self.assertEqual(returned['states']['rover-02']['visited'],['BASE'])
                running = await send('rover-02去码头','running')
                write(path,ORIGINAL)
                await asyncio.sleep(.9)
                self.assertIs(hub.links[MODE]['rover-02'],link)
                self.assertTrue(hub.busy)
                self.assertEqual((await client.post('/api/stop',json={'id':running['id']})).status_code,202)
                s = await online(2)
                self.assertEqual(s['job']['stage'],'stopped')
                self.assertTrue(s['job']['states']['rover-02']['stopped'])
                self.assertIs(first,hub.links[MODE]['rover-01'])
                self.assertFalse((await send(text,'rejected'))['tasks'])
                self.assertEqual(original.read_bytes() if original.exists() else None,baseline)
                print('PASS 2 → 3 → 4 → 3 → 2, discovery, model routing, isolated vehicles, stop and unload')


if __name__=='__main__':
    with isolated():
        unittest.main()
