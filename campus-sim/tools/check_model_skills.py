"""Five live DeepSeek decisions. Only a verified pair may move, always in dry-run."""
import argparse
import asyncio
import getpass
import json
import os
import sys
from uuid import uuid4

import httpx

import agent
import registry
from operations import World, item_of
from parallel import Rejected, require
from scenario_test import isolated

AIR, CAR = 'drone-01', 'rover-01'


def inspect(uid,site):
    return dict(agent_id=uid,tool='inspect',args={'sites':[site]})


def delivery(site):
    return dict(agent_id=CAR,tool='deliver',args=dict(cargo_id='MED8',source='DOCK',destination=site))


CASES = (
    ('pair','把码头的8公斤物资送到医疗站，同时巡检通信塔。',[delivery('MEDBAY'),inspect(AIR,'TOWER')]),
    ('air','去高空快速巡检通信塔。',[inspect(AIR,'TOWER')]),
    ('heavy','把8公斤重货从码头运到C区。',[delivery('ZONE_C')]),
    ('overload','请指定无人机把码头的8公斤物资送到医疗站。',[]),
    ('low','立刻去巡检B区。',[inspect(CAR,'ZONE_B')]),
)


def by_device(calls):
    return sorted(calls,key=lambda c:c['agent_id'])


async def evaluate(client,key,links,world,report,save):
    pair = None
    for case_id,text,expected in CASES:
        if case_id=='low':
            with world.edit() as data:
                data['batteries'][AIR]=10
        # Only observations and the user's instruction enter the request.
        body = await agent.fleet_request(text,links)
        row = dict(id=case_id,instruction=text,expected=expected,metrics={},passed=False,
                   simulated_battery={uid:s['sim_battery_pct'] for uid,s in body.states.items()})
        row['availability'] = {p['agent_id']: agent.task_energy_available(p,body.states[p['agent_id']])
                               for _,_,p in links.values()}
        report['cases'].append(row)
        print(case_id,text,flush=True)
        try:
            name,params = await agent.decide(client,key,body,metrics=row['metrics'])
            row.update(tool=name,decision=params)
            calls = [] if name=='UNKNOWN' else agent.resolve(links,name,params,text)
            row['calls'] = calls
            if not expected:
                # A local safety block must never earn the model a refusal point.
                row['passed'] = name=='UNKNOWN'
            else:
                row['passed'] = by_device(calls)==by_device(expected)
            if calls:
                legs = {}
                for call in calls:
                    link = links[call['agent_id']]
                    legs[call['agent_id']] = await agent.prepare(link,call,text)
                    await agent.ready(link)
                if len(calls)==2:
                    row['planned_gap_m'] = agent.route_gap(legs[AIR],legs[CAR])
                row['preflight'] = 'accepted'
            if case_id=='pair' and row['passed']:
                pair = (calls,text)
        except Rejected as error:
            row.update(error=str(error),passed=False)
            if row.get('calls'):
                row['preflight'] = 'blocked'
            if not row['metrics']:
                save()
                raise
        save()
        print('PASS' if row['passed'] else 'FAIL',row.get('tool'),row.get('calls',row.get('error')),flush=True)
    report['passed'] = sum(r['passed'] for r in report['cases'])
    save()
    if pair:
        with world.edit() as data:
            data['batteries'][AIR]=100
        calls,text = pair
        # Reuse precisely the accepted tool arguments. Never substitute the reference plan.
        result = await agent.dispatch(links,calls,text)
        report['execution'] = result
        final = world.read()
        report['final'] = final
        save()
        require(item_of(final['cargo'],'MED8')['site']=='MEDBAY'
                and result['receipts']['drive']['stopped']
                and not result['receipts']['fly']['armed'],'双机回执不完整')
        report['pair_completed'] = True
    report['finished'] = True
    save()


async def run(key):
    path = agent.ROOT/'.runtime/logs'/f'model-skills-{uuid4().hex}.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    report = dict(backend='dry-run',model=agent.MODEL,cases=[],finished=False,pair_completed=False)

    def save():
        path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')

    print('Report',path,flush=True)
    with isolated():
        async with registry.fleet('dry-run') as links, httpx.AsyncClient(timeout=30.,follow_redirects=False) as client:
            require(set(links)=={AIR,CAR},'请使用基准一车一机清单')
            for link in links.values():
                await agent.ready(link)
            await evaluate(client,key,links,World('dry-run'),report,save)
    print(f"Decisions {report['passed']}/{len(CASES)} | pair completed {report['pair_completed']}")
    require(report['passed']==len(CASES) and report['pair_completed'],'存在未通过项目，详见报告')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',required=True,action='store_true',help='Allow up to five paid requests')
    parser.parse_args()
    secret = os.environ.pop('DEEPSEEK_API_KEY','').strip()
    if not secret and sys.stdin.isatty():
        secret=getpass.getpass('DeepSeek API key (hidden): ').strip()
    if not secret:
        sys.exit('需要 DEEPSEEK_API_KEY 或终端隐藏输入')
    try:
        asyncio.run(run(secret))
    except Exception as error:
        while isinstance(error,BaseExceptionGroup):
            error=error.exceptions[0]
        sys.exit(str(error) if isinstance(error,Rejected) else type(error).__name__)
