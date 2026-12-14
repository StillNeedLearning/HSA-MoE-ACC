"""One pass over synthetic development inputs only. Key is read without echo."""
import asyncio
import getpass
import json
import sys
import fcntl

import httpx
import agent
from night_data import OUT, dataset, measure, now, write


async def main():
    if agent.ENDPOINT!='https://api.deepseek.com/chat/completions' or agent.MODEL!='deepseek-flash':
        raise RuntimeError('Unexpected cloud endpoint or model')
    folder=OUT/'cloud-dev'
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'attempts.jsonl').open('a+') as log:
        fcntl.flock(log,fcntl.LOCK_EX|fcntl.LOCK_NB)
        log.seek(0)
        seen={json.loads(l)['id'] for l in log}
        inputs=[c for c in dataset('dev') if c['id'] not in seen]
        if not inputs:
            print('No new development requests')
            return
        if not sys.stdin.isatty():
            raise SystemExit('Requires an interactive, hidden prompt')
        key=getpass.getpass('DeepSeek API (hidden): ')
        if not key or not key.startswith('sk-'):
            raise SystemExit('Missing credential')
        async with httpx.AsyncClient(timeout=45.,follow_redirects=False) as client:
            for c in inputs:
                log.write(json.dumps(dict(id=c['id'],started=now()))+'\n')
                log.flush()
                row=await measure(client,c,key=key)
                write(folder/(c['id']+'.json'),row)
                print(c['id'],row.get('http'),row['passed'],row['elapsed_ms'],flush=True)
                if row.get('error_stage')=='transport':
                    print('Cloud stopped on first transport failure. No retries.')
                    break


if __name__=='__main__':
    asyncio.run(main())
