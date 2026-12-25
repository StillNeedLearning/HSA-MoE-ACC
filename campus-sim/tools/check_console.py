"""IF-07 integration checks against a running local console. No cloud requests."""
import argparse
import time
import httpx


def check(port,sitl,*,final_text='小车去医疗站，同时让无人机去通信塔。'):
    url=f'http://127.0.0.1:{port}'
    with httpx.Client(base_url=url,headers={'Origin':url},trust_env=False,timeout=8) as client:
        mode='sitl' if sitl else 'dry-run'

        def snapshot():
            s=client.get('/api/state',params={'mode':mode}).raise_for_status().json()
            assert s['mode']==mode and 'key' not in s
            return s

        def send(text):
            r=client.post('/api/jobs',json=dict(text=text,engine='mock',mode=mode))
            return r.raise_for_status().json()['id']

        def wait(uid, stage=None):
            deadline=time.monotonic()+130
            while time.monotonic()<deadline:
                s=snapshot()
                j=s['job']
                assert j['id']==uid
                if stage and j['stage']==stage:
                    return j
                if not s['busy']:
                    assert not stage,(stage,j['stage'],j['error'])
                    print(mode,j['text'],j['stage'],j.get('error') or '',flush=True)
                    return j
                time.sleep(.07 if not sitl else .4)
            raise TimeoutError('Console task did not finish')

        initial=snapshot()
        assert not initial['busy'] and all(d['online'] for d in initial['devices'].values())
        assert len(client.get('/api/map').json()['sites'])==8
        assert client.post('/api/jobs',json={},headers={'origin':'https://example.invalid'}).status_code==403
        assert client.get('/api/state',headers={'host':'example.invalid'}).status_code==403
        assert client.post('/api/jobs',json={'text':'x','engine':'mock','mode':'serial'}).status_code==400
        if not sitl:
            for text in ['小车飞到通信塔','无人机去火星基地']:
                j=wait(send(text))
                assert j['stage']=='rejected' and not j['tasks']
            j=wait(send('小车去医疗站，同时让无人机去医疗站'))
            assert j['stage']=='complete' and j['result']['planned_gap_m']==0, j['error']
            j=wait(send('只预览小车去码头的路线'))
            assert j['stage']=='preview' and j['plans'] and not j['tasks']
            def until(predicate):
                deadline = time.monotonic()+45
                while time.monotonic()<deadline:
                    state = snapshot()
                    jobs = {item['id']:item for item in state['history']}
                    if predicate(state,jobs):
                        return state,jobs
                    time.sleep(.05)
                raise AssertionError([(j['text'],j['stage'],j['error']) for j in jobs.values()])

            first=send('小车去码头')
            wait(first,'running')
            second=send('小车巡检医疗站')
            air=send('无人机去通信塔')
            s,_=until(lambda s,j:j[second]['stage']=='queued' and j[air]['stage']=='running')
            assert len(s['activeJobs'])==3
            assert {d for j in s['activeJobs'] for d in j['tasks']}=={'rover-01','drone-01'}
            _,jobs=until(lambda s,j:not s['busy'])
            assert all(jobs[k]['stage']=='complete' for k in (first,second,air))
            assert jobs[air]['started']<jobs[first]['ended']<=jobs[second]['started']
            print('PASS concurrent devices and same-device FIFO')

            first=send('小车去码头')
            wait(first,'running')
            queued=send('小车去通信塔')
            until(lambda s,j:j[queued]['stage']=='queued')
            client.post('/api/cancel',json={'id':queued}).raise_for_status()
            _,jobs=until(lambda s,j:j[queued]['stage']=='stopped')
            assert jobs[first]['stage']=='running' and not jobs[queued]['tasks']
            air=send('无人机去通信塔')
            queued=send('小车去医疗站')
            until(lambda s,j:j[air]['stage']=='running' and j[queued]['stage']=='queued')
            client.post('/api/stop',json={'id':first}).raise_for_status()
            _,jobs=until(lambda s,j:not s['busy'])
            assert all(jobs[k]['stage']=='stopped' for k in (first,air,queued))
            assert not jobs[queued]['tasks']
            print('PASS queued cancellation and fleet stop')
            for action in ('stop','cancel'):
                uid=send('小车去码头')
                wait(uid,'running')
                assert client.post('/api/jobs',json=dict(text='小车去医疗站',mode='sitl',engine='mock')).status_code==400
                assert client.post('/api/stop',json={'id':'stale'}).status_code==400
                client.post('/api/'+action,json=dict(id=uid)).raise_for_status()
                j=wait(uid)
                print('stop confirmation',j['states'].get('rover-01',{}).get('phase'),flush=True)
                assert j['stage']=='stopped' and j['states']['rover-01']['stopped']
        uid=send(final_text)
        wait(uid,'running')
        # No UI polling beyond the device heartbeat window.
        time.sleep(1.4)
        j=wait(uid)
        assert j['stage']=='complete' and j['tool']=='parallel', j.get('error')
        for dev in ('rover-01','drone-01'):
            assert j['states'][dev]['done'] and len(j['tracks'][dev])>=3 and j['plans'][dev]
        if sitl:
            assert j['result']['moving_overlap_s']>0
        print('PASS', j['result'])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port',type=int,default=8782)
    p.add_argument('--sitl',action='store_true')
    args=p.parse_args()
    check(args.port,args.sitl)
