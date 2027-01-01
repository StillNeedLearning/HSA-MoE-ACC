"""Reconcile full-weight E4-A with frozen serial and E4-B traces."""
from dataclasses import asdict
from pathlib import Path
import hashlib, json, sys, time
from .lfm3_target import LFM3ISATarget
from .rows import RowsKernel
from .state_commit import publish_prefix
from .session import SerialSpecSession
from .workload import TimedDraft
from .audit import audit

KEYS = ('position','input_token','decision','logits_sha256','state_sha256')


def check(a,b,keys,where):
    for k in keys:
        if a[k] != b[k]:
            raise AssertionError((where,k,a[k],b[k]))


def serial(t,c,eos):
    t.reset()
    p=c['prompt_ids']
    seed=t.prefill(p)
    draft=TimedDraft()
    session=SerialSpecSession(t,draft,p,seed,eos)
    out=[seed]
    start=time.perf_counter()
    while len(out)<c['max_new'] and not session.stopped:
        tr=session.advance(c['max_new']-len(out),1)
        out.extend(tr.emitted_ids)
    elapsed=time.perf_counter()-start
    rounds=json.loads(json.dumps([asdict(r) for r in session.traces]))
    if out!=c['generated_ids'] or len(rounds)!=len(c['rounds']):
        raise AssertionError('generation or round count')
    for r,b in zip(rounds,c['rounds']):
        check(r,b,[k for k in r if k!='target_ids'],r['round_id'])
        if r['target_ids']!=b['target_ids'][:len(r['target_ids'])]:
            raise AssertionError('decision mismatch')
    records=t.records[len(p):]
    if len(records)!=len(c['reference_steps']):
        raise AssertionError('record length')
    for a,b in zip(records,c['reference_steps']):
        check(a,b,KEYS,b['position'])
    return dict(name=c['name'],domain=c['domain'],steps=records,rounds=rounds,
                serial_spec_wall_s=elapsed,draft_ns=draft.elapsed_ns,passed=True)


def boundaries(t,seed,save):
    t.reset()
    k=RowsKernel(t,2)
    for pos in range(127):
        if pos in (0,6,7,13,14,124):
            initial=t.checkpoint()
            x=seed
            ref=[]
            for _ in range(3):
                x=t.feed(x,t.position)
                ref.append(t.records[-1])
            for match in (False,True):
                t.restore(initial)
                inputs=[seed,(ref[0]['decision']+int(not match))%t.a.vocab]
                res=k.execute(inputs,pos)
                n=1+int(match)
                publish_prefix(t,res,inputs,n)
                t.feed(ref[n-1]['decision'],t.position)
                for j in range(n+1):
                    check(t.records[pos+j],ref[j],KEYS,(pos,match,j))
                save(dict(position=pos,accepted=match,continued=True,passed=True,
                          state=t.state_digest(),metrics=k.compile_metrics[(pos,2)]))
            t.restore(initial)
        seed=t.feed(seed,pos)
    before=t.state_digest()
    try:
        k.prepare([seed],127)
    except ValueError as e:
        if 'position budget' not in str(e) or t.state_digest()!=before:
            raise
        save(dict(position=127,output_only=True,extra_input_rejected=True,passed=True))
    else:
        raise AssertionError('accepted out-of-budget input')


def main():
    path,out=map(Path,sys.argv[1:])
    r=json.loads(path.read_text(encoding='utf8'))
    audit(r)
    data=json.loads(Path(__file__).with_name('acceptance_v1.json').read_text(encoding='utf-8-sig'))
    if hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()!=r['dataset_sha256'] or [x['name'] for x in data]!=[x['name'] for x in r['cases']]:
        raise ValueError('Dataset mismatch')
    model=Path(r['model_directory'])
    eos=json.loads((model/'generation_config.json').read_text())['eos_token_id']
    if isinstance(eos,int):
        eos=[eos]
    t=LFM3ISATarget.from_checkpoint(model,packed_cache=Path(r['packed_cache']),progress=print)
    if t.B.sha(model/'model.safetensors')!=r['weight_sha256']:
        raise ValueError('weight mismatch')
    def save(name,row):
        tmp=out/(name+'.tmp')
        tmp.write_text(json.dumps(row,indent=2),encoding='utf8')
        tmp.replace(out/(name+'.json'))
    errors=[]
    for c in r['cases']:
        print('E4-A',c['name'],flush=True)
        try:
            save(c['name'],serial(t,c,eos))
        except Exception as e:
            errors.append([c['name'],repr(e)])
            save('errors',errors)
    print('Controlled boundaries',flush=True)
    boundaries(t,r['cases'][0]['prompt_ids'][0],lambda x:save('pos_%s_%s'%(x['position'],x.get('accepted','guard')),x))
    if errors:
        raise RuntimeError(errors)


if __name__=='__main__':
    main()
