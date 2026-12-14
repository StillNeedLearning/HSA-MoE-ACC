"""Scripted tool decisions through the real agent and both MCP servers. No network API."""
import argparse
import asyncio
from scenario_test import isolated
import json
from unittest.mock import patch

import agent
from check_agent import response


async def check(text, name, goal, rejected=False):
    async def scripted(client,key,body):
        assert {t['function']['name'] for t in body['tools']} == {
            'drive','fly','plan_drive','plan_route','parallel','UNKNOWN','deliver_and_inspect',*agent.SKILLS}
        assert all(k in body['messages'][0]['content'] for k in ('drone-01','rover-01'))
        args = goal if name=='parallel' else {'sites':[goal]}
        return agent.parse_decision(response(name,json.dumps(args)),body)

    args = argparse.Namespace(check=False,fleet=True,instruction=text,backend='dry-run')
    with patch.object(agent,'decide',scripted):
        try:
            await agent.run(args,None)
        except BaseExceptionGroup as err:
            leaf = err
            while isinstance(leaf,BaseExceptionGroup):
                leaf = leaf.exceptions[0]
            if rejected and isinstance(leaf,agent.Rejected) and '冲突' in str(leaf):
                print('PASS conflicting dispatch rejected',flush=True)
                return
            raise
        assert not rejected


async def main():
    await check(*agent.FLEET_CASES[-1])
    await check('小车去医疗站再回来','drive','MEDBAY')
    await check('无人机去通信塔上空','fly','TOWER')
    await check('预览小车去码头的路线','plan_drive','DOCK')
    await check('无人机去通信塔上空','drive','TOWER',True)
    await check('让小车去 C 区','fly','ZONE_C',True)


if __name__ == '__main__':
    with isolated():
        asyncio.run(main())
