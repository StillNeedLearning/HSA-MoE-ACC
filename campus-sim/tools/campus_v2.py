"""Development entry for both the local dashboard and one-shot simulation jobs."""
import argparse
import asyncio
import json
import os
import sys

import registry
from harness_v2.scheduler import Harness


async def run(args,hub):
    try:
        await hub.start((args.mode,))
        deadline=asyncio.get_running_loop().time()+15
        while True:
            state=hub.snapshot(args.mode)
            if state['registryReady']:
                if all(d['online'] for d in state['devices'].values()):
                    break
                deadline=min(deadline,asyncio.get_running_loop().time()+1.5)
            if asyncio.get_running_loop().time()>=deadline:
                if not state['registryReady']:
                    print('没有在线设备',file=sys.stderr)
                    return 1
                break
            await asyncio.sleep(.1)
        if not hub.submit(args.command,args.mode,args.engine,preview_only=args.preview_only):
            print('本进程没有活动任务')
            return 0
        await hub.task
        print(json.dumps(hub.current,ensure_ascii=False,allow_nan=False))
        return 0 if hub.current['stage'] in ('complete','preview') else 1
    finally:
        await hub.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',nargs='?')
    parser.add_argument('--engine',choices=['mock','lfm3','deepseek'],default='mock')
    parser.add_argument('--preview-only',action='store_true',help='只请求路线，禁止启动任务')
    parser.add_argument('--mode',choices=registry.MODES,default='dry-run')
    parser.add_argument('--devices',type=type(registry.DEFAULT),default=registry.DEFAULT)
    parser.add_argument('--port',type=int,default=8782)
    args=parser.parse_args()
    hub=Harness(os.environ.pop('DEEPSEEK_API_KEY','').strip(),args.devices)
    if args.command:
        sys.exit(asyncio.run(run(args,hub)))
    import uvicorn
    from web_api import make_app
    uvicorn.run(make_app(args.port,hub),host='127.0.0.1',port=args.port,
                access_log=False,proxy_headers=False,timeout_graceful_shutdown=45)
