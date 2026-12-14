"""Run one explicit delivery + inspection via the local console. Moves MED8 between DOCK and MEDBAY."""
import argparse
import time

import httpx


def run(port,mode):
    url = f'http://127.0.0.1:{port}'
    with httpx.Client(base_url=url,headers={'Origin':url},timeout=10,trust_env=False) as client:
        def snapshot():
            return client.get('/api/state',params=dict(mode=mode)).raise_for_status().json()
        state = snapshot()
        assert state['registryReady'] and not state['busy']
        assert all(d['online'] for d in state['devices'].values())
        item = next(c for c in state['cargo'] if c['id']=='MED8')
        assert item['site'] in ('DOCK','MEDBAY') and not item['carrier']
        src = item['site']
        dst = 'MEDBAY' if src=='DOCK' else 'DOCK'
        names = client.get('/api/map').raise_for_status().json()['names']
        text = f"把{names[src]}的8公斤物资送到{names[dst]}，同时巡检通信塔"
        print(mode,text,flush=True)
        uid = client.post('/api/jobs',json=dict(mode=mode,text=text,engine='mock')).raise_for_status().json()['id']
        deadline = time.monotonic()+260
        previous = None
        while time.monotonic()<deadline:
            state = snapshot()
            job = state['job']
            assert job['id']==uid
            progress = {k:(v['phase'],v['target'],v['payload_kg']) for k,v in job['states'].items()}
            if progress!=previous:
                print(progress,flush=True)
                previous = progress
            if not state['busy']:
                assert job['stage']=='complete',(job['stage'],job['error'])
                assert next(c for c in state['cargo'] if c['id']=='MED8')['site']==dst
                receipts = job['result']['receipts']
                assert receipts['drive']['visited']==[src,dst]
                assert receipts['fly']['visited']==['TOWER']
                if mode=='sitl':
                    assert job['result']['moving_overlap_s']>0
                print('PASS',job['result'])
                return
            time.sleep(.35)
        raise TimeoutError('Check current task at the console')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',default=8780,type=int)
    parser.add_argument('--sitl',action='store_true')
    options=parser.parse_args()
    run(options.port,'sitl' if options.sitl else 'dry-run')
