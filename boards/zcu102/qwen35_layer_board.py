"""Step9.1: synthetic real-width Qwen3.6 layers; reuse loaded hardware only.
PC --prepare/--stage DIR/--collect DIR; board sudo --run DIR. Never load/unload hardware.
"""
import argparse
from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import tarfile
import time

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[2]
BASE=Path('D:/workspace/moe_lab/output/zcu102-qwen35-layer-board')
OLD=Path('D:/workspace/moe_lab/output/zcu102-moe-expert-board/20261204T062810935079Z')
SSH='ubuntu@192.168.2.99'
BIT='f44570164ff55e0d4e7748fab68cae4ddd5f68b8306211581f4b90730e897a22'
BOOT='59eee414-4ed3-419a-b6df-04ac3764aa12'
MODULE='7EA3F008810F1C9604F5D7B'
NAMES=('boards/zcu102/qwen35_layer_board.py','tests/test_qwen35_layer_board.py','docs/zcu102-qwen35-layer-board.md')


def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def stamp():return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,d):Path(p).write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def helper(n,p):
    s=importlib.util.spec_from_file_location(n,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
def command(args,cwd=None):
    r=subprocess.run(list(map(str,args)),cwd=cwd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=1800)
    need(r.returncode==0,f'exit={r.returncode}: {args[0]}\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}');return r.stdout+r.stderr
def ssh(c):return command(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10',SSH,c])
def scp(a,b):return command(['scp','-o','BatchMode=yes','-o','ConnectTimeout=10',a,b])


def valid_range(at,n,limit):
    need(type(at) is int and type(n) is int and 0<=at<=limit and n>0 and n<=limit-at and at%4==n%4==0,'Unsafe DDR range')
    return at,n


class Weights:
    """Generate only requested tensors; no torch, checkpoint, or network dependency."""
    def __contains__(self,key):return '.experts.' in key and '.gate_proj.' in key
    def __getitem__(self,key):
        import numpy as np
        h=2048;f=512
        if '.experts.' in key:
            shape=(h,f) if 'down_proj' in key else (f,h)
        elif 'shared_expert.' in key:
            shape=(h,f) if 'down_proj' in key else (f,h)
        else:
            suffix=key.split('linear_attn.')[-1].split('self_attn.')[-1]
            shapes={'in_proj_qkv.weight':(8192,h),'in_proj_z.weight':(4096,h),'out_proj.weight':(h,4096),
                'in_proj_a.weight':(32,h),'in_proj_b.weight':(32,h),'conv1d.weight':(8192,1,4),
                'A_log':(32,),'dt_bias':(32,),'norm.weight':(128,),
                'q_proj.weight':(8192,h),'k_proj.weight':(512,h),'v_proj.weight':(512,h),'o_proj.weight':(h,4096),
                'q_norm.weight':(256,),'k_norm.weight':(256,)}
            if key in ('model.embed_tokens.weight','lm_head.weight'):shape=(128,h)
            elif key=='model.norm.weight' or key.endswith(('input_layernorm.weight','post_attention_layernorm.weight')):shape=(h,)
            elif key.endswith('mlp.gate.weight'):shape=(256,h)
            elif key.endswith('mlp.shared_expert_gate.weight'):shape=(1,h)
            else:shape=shapes[suffix]
        seed=int.from_bytes(hashlib.sha256(('step9.1:'+key).encode()).digest()[:8],'little')
        rng=np.random.default_rng(seed);a=rng.integers(-128,128,shape,dtype=np.int16).astype(np.float32)
        a*=np.float32(2**-12 if len(shape)==2 else 2**-9)
        if key.endswith('linear_attn.norm.weight'):a+=np.float32(1)
        if key.endswith('A_log'):a*=0;a-=1
        return a


def compile_phase(image,li,pos,phase):
    from opentpu import language as ol
    from opentpu.compiler import RunVar
    from opentpu.llm import qwen35 as Q, moe as MO
    m=image.descriptors(0);lw=m.layer(li);s=image.spec
    @ol.jit
    def kernel():
        if phase=='mixer':
            x=ol.load(m.xbuf)
            if li==0:y=Q._deltanet_dstep(x,lw,pos,s,m.hs)
            else:y=Q._attention(x,lw,ol.load(m.cos_t[pos,:]),ol.load(m.sin_t[pos,:]),pos,s,32,gated=True)
            ol.store(m.xbuf,y)
        elif phase=='route_shared':
            x=ol.load(m.xbuf);ol.store(MO.em_x(m.moe_dev,0,1,2048),x)
            MO.moe_prologue_rows(x,lw,s.moe,m.moe_dev,s.eps,0)
        elif phase=='experts':MO.moe_expert_run(lw,s.moe,m.moe_dev,RunVar('rows',2),RunVar('entries',9),C=1,S=0,exact=False,pipe=0)
        elif phase=='combine':
            x=ol.load(MO.em_x(m.moe_dev,0,1,2048));y=MO.moe_combine_rows(x,s.moe,m.moe_dev,0);ol.store(m.xbuf,y)
        else:raise ValueError(phase)
    p=kernel.trace(image.cfg,0,{}).finish();need(len(p)<=4096,'IMEM overflow '+phase)
    return p


def watched(image):
    # Full reserved context, including all FP32 state/window values and entire KV arrays.
    regions=[('activation',image.io['xbuf'],8192),('expert_records',image.descriptors(0).moe_dev.em_base,image.descriptors(0).moe_dev.em_rec)]
    regions += [(f'delta_state_window_{i}',a,n) for i,(a,n) in enumerate(image.state_regions())]
    kv=image.descriptors(0).layer(1).kv
    from opentpu.compiler import k_scale_bytes
    for head,v in kv.heads.items():
        for key in ('k','vt','ks','vs'):
            if key in v:regions.append((f'kv_{head}_{key}',v[key],128*(256 if key in ('k','vt') else k_scale_bytes(256,128) if key=='ks' else 4)))
    static=lambda a:a.static() if hasattr(a,'static') else int(a)
    for name,a,n in regions:valid_range(static(a),n,image.nbytes)
    return [{'name':name,'address':static(a),'bytes':n} for name,a,n in regions]


def prepare():
    os.chdir(ROOT);os.environ.update(PYTHONDONTWRITEBYTECODE='1',OTPU_BUILD_JOBS='1',OTPU_IMAGE_CACHE='0')
    sys.path.insert(0,str(ROOT/'third_party/opentpu'))
    import numpy as np
    from opentpu import target, isa as I
    from opentpu.llm import qwen35 as Q
    from opentpu.isasim import Machine
    audit=helper('audit',ROOT/'rtl/vivado2018_adapter.py');before=audit.manifest()
    out=BASE/stamp();out.mkdir(parents=True);p=out/'payload';p.mkdir();print('OUTPUT '+str(out),flush=True)
    (out/'tests.log').write_text(command([sys.executable,'-B','-m','unittest','discover','-s','tests','-p','test_qwen35_layer_board.py']),encoding='utf-8')
    cfg=target.config('configs/zcu102-qwen3-d128.toml');need(target.arch_hash(cfg)==3374276054,'Target hash changed')
    spec=replace(Q.Spec.from_hf(ROOT/'third_party/opentpu/tools/pf500_models/Qwen3.6-35B-A3B'),kinds=('linear','attn'),vocab=128,tied=False,state16=False)
    image=spec.image(cfg,128,wformat='fp4',head_format='int8',lookup=True,experts=16,embed_host=True,prefill_rows=1)
    programs={(pos,li,phase):compile_phase(image,li,pos,phase) for pos in (0,1) for li in (0,1) for phase in ('mixer','route_shared','experts','combine')}
    print('Compiled '+str({str(k):len(v) for k,v in programs.items()}),flush=True)
    regions=watched(image);W=Weights();print('Building synthetic dense weights',flush=True);dram=image.build(W)[0]
    program_at=((image.nbytes+(1<<20)-1)//(1<<20))*(1<<20);valid_range(program_at,4096*32,1<<30)
    (p/'initial.bin').write_bytes(dram.tobytes());initial_sha=sha(p/'initial.bin')
    m={'kind':'synthetic-real-width-two-layer-slice','cfg':asdict(cfg),'spec':asdict(spec),'image_bytes':image.nbytes,'program_at':program_at,
        'watch_regions':regions,'x_address':image.io['xbuf'],'cases':[],'bit_sha256':BIT,'expected_boot_id':BOOT,'module_srcversion':MODULE,
        'source_sha256':{n:sha(ROOT/n) for n in NAMES},'upstream_sha256':before,'weights_sha256':initial_sha,
        'limitations':['vocab=128 allocation placeholder; no embedding lookup or LM Head is executed','one DeltaNet + one GQA, 256 experts and top8, cap128, pos0/1 only',
            'four upstream stages per layer: mixer, route+gated shared expert, eight experts, combine; all weight staging while stopped',
            'image has 16 logical expert slots per layer independent of the unchanged driver four-slot RUN-time streaming window']}
    m['compatibility']={'architecture_hash':3374276054,'required_live_CAPS':0xe7060a73,'IMEM_instructions':4096,'TMEM_words':65536,
        'DSTEP':cfg.DSTEP,'STREAM':cfg.STREAM,'state_storage':'FP32 in DDR, head-pair streaming',
        'max_instructions':max(map(len,programs.values())),'weight_downloads':False,'hardware_reload_operations':False}
    expert_cache={};L=image.offload;dev=image.descriptors(0).moe_dev
    for pos in (0,1):
        x=np.random.default_rng(9100+pos).integers(-128,128,2048,dtype=np.int16).astype('<f4')*np.float32(2**-7)
        input_name=f'input-{pos}.bin';(p/input_name).write_bytes(x.tobytes());dram[image.io['xbuf']:image.io['xbuf']+8192]=x.view(np.uint8)
        for li in (0,1):
            for phase in ('mixer','route_shared','experts','combine'):
                c={'pos':pos,'layer':li,'kind':'delta' if li==0 else 'gqa','phase':phase,'writes':[],'checks':[]}
                if li==0 and phase=='mixer':c['writes'].append({'address':image.io['xbuf'],'file':input_name})
                if phase=='experts':
                    tail=dev.em_base+4*2048*10
                    ids=np.frombuffer(dram[tail:tail+32].tobytes(),'<f4').astype(int).tolist()
                    weights=np.frombuffer(dram[tail+32:tail+64].tobytes(),'<f4').tolist()
                    need(len(set(ids))==8 and all(li*256<=g<(li+1)*256 for g in ids),'Invalid top8 IDs')
                    need(all(v>0 for v in weights) and abs(sum(weights)-1)<1e-5,'Invalid router weights')
                    c['route']={'global_ids':ids,'weights':weights,'address':tail}
                    for rank,g in enumerate(ids):
                        if g not in expert_cache:
                            body=image.expert(W,g).tobytes();name=f'expert-{g}.bin';(p/name).write_bytes(body);expert_cache[g]=name
                        addr=L.slots[li][0]+(rank+4)*L.pitch
                        body=(p/expert_cache[g]).read_bytes();dram[addr:addr+len(body)]=np.frombuffer(body,np.uint8)
                        c['writes'].append({'address':addr,'file':expert_cache[g]})
                        directory=struct.pack('<If',addr,1.0);at=L.dir+g*8;dram[at:at+8]=np.frombuffer(directory,np.uint8)
                        name=f'dir-{pos}-{li}-{rank}.bin';(p/name).write_bytes(directory);c['writes'].append({'address':at,'file':name})
                # A need line is acknowledged ONLY at this explicit halted stage boundary.
                seq=dram[L.mbox:L.mbox+4].tobytes();dram[L.served:L.served+4]=np.frombuffer(seq,np.uint8)
                name=f'served-{pos}-{li}-{phase}.bin';(p/name).write_bytes(seq);c['writes'].append({'address':L.served,'file':name})
                from opentpu.compiler import arg_words
                prog=programs[pos,li,phase];args=arg_words(prog.run_args,{'rows':1,'entries':8})
                mc=Machine(cfg,[prog],[dram]);mc.load([prog],args=args);mc.run(max_steps=1000000);dram=mc.slices[0].dram
                c.update(program=f'program-{pos}-{li}-{phase}.bin',instructions=len(prog),isa_icount=mc.slices[0].icount)
                c['args']=args
                if phase=='experts':
                    need(c['isa_icount']>200,'Expert runtime loop did not execute')
                    outputs=np.frombuffer(dram[dev.em_base+8192:dev.em_base+9*8192].tobytes(),'<f4').reshape(8,2048)
                    need(np.isfinite(outputs).all() and all(np.any(row!=0) for row in outputs),'Missing actual expert outputs')
                (p/c['program']).write_bytes(I.assemble(prog).astype('<u4').tobytes())
                for reg in regions:
                    name=f'golden-{pos}-{li}-{phase}-{reg["name"]}.bin';body=dram[reg['address']:reg['address']+reg['bytes']].tobytes()
                    (p/name).write_bytes(body);c['checks'].append(dict(reg,file=name,sha256=sha(p/name)))
                m['cases'].append(c);print('ISA '+str((pos,li,phase))+' icount='+str(c['isa_icount']),flush=True)
    for src in ('linux_selftest.py','expert_stream.py'):
        shutil.copyfile(ROOT/'boards/zcu102'/src,p/src)
    shutil.copyfile(Path(__file__),p/Path(__file__).name);shutil.copyfile(ROOT/'tools/observability_report.py',p/'observability_report.py')
    need(audit.manifest()==before,'Upstream changed');m['files']={f.name:sha(f) for f in p.iterdir() if f.is_file()};save(p/'manifest.json',m)
    save(out/'report.json',{'passed':True,'evidence':'isa','image_bytes':image.nbytes,'program_lengths':{str(k):len(v) for k,v in programs.items()},'cases':len(m['cases']),'upstream_unchanged':True})
    print(json.dumps({'passed':True,'prepared':str(out)}),flush=True);return 0


def check(p):
    m=json.loads((p/'manifest.json').read_text())
    for n,h in m['files'].items():need(Path(n).name==n and sha(p/n)==h,'Asset changed '+n)
    for c in m['cases']:
        for w in c['writes']:valid_range(w['address'],(p/w['file']).stat().st_size,m['image_bytes'])
        for w in c['checks']:valid_range(w['address'],w['bytes'],m['image_bytes'])
    return m


def stage(out):
    p=out/'payload';check(p)
    need(ssh('cat /proc/sys/kernel/random/boot_id').strip()==BOOT,'Boot changed')
    need(ssh('cat /sys/module/linux_transport/srcversion').strip()==MODULE,'Driver changed')
    remote='/home/ubuntu/opentpu-qwen35-layer/'+out.name
    with tarfile.open(out/'payload.tar','w') as t:
        for f in p.iterdir():t.add(f,arcname=f.name)
    ssh('mkdir -p '+remote);scp(out/'payload.tar',SSH+':'+remote+'/payload.tar')
    log=ssh('cd '+remote+' && tar xf payload.tar && python3 -B qwen35_layer_board.py --check .')
    (out/'staging.log').write_text(log,encoding='utf-8');save(out/'staging.json',{'passed':True,'remote':remote,'manifest_sha256':sha(p/'manifest.json'),'hardware_not_modified':True})
    print(json.dumps({'passed':True,'remote':remote}),flush=True);return 0


def run(p):
    need(os.geteuid()==0,'Use board sudo');need(not list(p.glob('run-*')),'Fresh directory required')
    m=check(p);L=helper('linux',p/'linux_selftest.py');E=helper('stream',p/'expert_stream.py');out=p/('run-'+stamp());out.mkdir()
    r={'passed':False,'evidence':'board','records':[]};t=None
    try:
        reservation=L.reservation();need(reservation['boot_id']==BOOT,'Boot changed')
        need(Path('/sys/module/linux_transport/srcversion').read_text().strip()==MODULE,'Driver changed')
        need(Path('/sys/class/fpga_manager/fpga0/state').read_text().strip()=='operating','FPGA not operating')
        t=L.Transport();hw={'build_id':t.reg(72),'cfg_hash':t.reg(156),'caps':t.reg(64),'clock_hz':t.meta(1),'stream_abi':t.meta(11),
            'slots':t.meta(10),'environment':{'kernel':platform.release(),'python':platform.python_version(),'boot_id':BOOT}}
        need(t.reg(0)==0x4f545055 and hw['build_id']==0xb183d201 and hw['cfg_hash']==3374276054 and hw['caps']==0xe7060a73 and
            hw['clock_hz']==99990000 and hw['stream_abi']==2 and hw['slots']==4 and [t.meta(k) for k in (2,3,5,6)]==[0]*4,'Hardware mismatch')
        r.update(hardware=hw,reservation=reservation);E.stop(t)
        a=time.monotonic_ns()
        with (p/'initial.bin').open('rb') as f:
            offset=0
            while True:
                body=f.read(1<<20)
                if not body:break
                E.write(t,body,offset);offset+=len(body)
        r['initial_load_ms']=(time.monotonic_ns()-a)/1e6
        h=hashlib.sha256();a=time.monotonic_ns()
        for at in range(0,m['image_bytes'],1<<20):h.update(E.read(t,min(1<<20,m['image_bytes']-at),at))
        need(h.hexdigest()==m['weights_sha256'],'Initial image DDR readback mismatch');r['initial_readback_ms']=(time.monotonic_ns()-a)/1e6
        for i,c in enumerate(m['cases']):
            E.stop(t);a=time.monotonic_ns()
            for w in c['writes']:E.write(t,(p/w['file']).read_bytes(),w['address'])
            staging_ms=(time.monotonic_ns()-a)/1e6
            code=(p/c['program']).read_bytes();E.write(t,code,m['program_at']);t.write(16,m['program_at']);t.write(20,len(code)//32);t.write(8,2);E.wait(t,4,0,drained=True)
            for k,value in enumerate(c['args']):t.write(96+k*4,value)
            t.write(8,4);before=t.snap(BOOT);t.write(8,1);pl=E.complete(t,before,BOOT)
            need(pl['icount']==c['isa_icount'],'Instruction count mismatch');verified=0
            for j,w in enumerate(c['checks']):
                actual=E.read(t,w['bytes'],w['address']);need(actual==(p/w['file']).read_bytes(),'Bitwise mismatch '+str((c['pos'],c['layer'],c['phase'],w['name'])))
                (out/f'actual-{i}-{j}.bin').write_bytes(actual);verified+=len(actual)
            row={'pos':c['pos'],'layer':c['layer'],'kind':c['kind'],'phase':c['phase'],'pl_run':pl,'device_ms':pl['cycles']/99990,
                'bitwise_equal':True,'verified_bytes':verified,'staging_ms':staging_ms,'route':c.get('route')}
            r['records'].append(row);E.stop(t)
            need(Path('/proc/sys/kernel/random/boot_id').read_text().strip()==BOOT and t.reg(72)==0xb183d201 and t.reg(156)==3374276054,'Boot/build changed')
            save(out/'partial.json',r);print('Board '+str((c['pos'],c['layer'],c['phase']))+' ms='+str(row['device_ms'])+' bitwise=True',flush=True)
        doc=observability(m,r);save(out/'observability.json',doc)
        command([sys.executable,'-B',p/'observability_report.py',out/'observability.json','--output',out/'formal'])
        need(Path('/sys/module/linux_transport/srcversion').read_text().strip()==MODULE and t.meta(1)==99990000,'Driver/clock changed');r['passed']=True;r['boot_id_after']=BOOT
    except Exception as exc:r['error']=type(exc).__name__+': '+str(exc);print('FAILED '+r['error'],flush=True)
    finally:
        if t:
            try:E.stop(t);r['drained']=True
            except Exception as exc:r['drain_error']=str(exc);r['passed']=False
            t.close()
        save(out/'report.json',r)
    print(json.dumps({'passed':r['passed'],'report':str(out/'report.json')}),flush=True);return 0 if r['passed'] else 1


def observability(m,r):
    c={'target':'ZCU102','implementation_id':'qwen35-two-layer-synthetic','quantization':'fp4 + int8 router','cache_state':'warm',
        'model':{'id':'synthetic-Qwen3.6-35B-A3B-two-layer-slice','revision':'local-config-snapshot-seed9100','weights_sha256':m['weights_sha256']},
        'workload':{'prompt':'synthetic hidden inputs at pos0,1; no LLM token generation','prompt_token_ids':[0,1],'max_new_tokens':1,'sampling':'greedy',
            'batch_size':1,'context_capacity':128,'prefill_chunk':1},'architecture':m['cfg'],'environment':r['hardware']['environment'],
        'clock_khz':99990,'transport':{'device':'/dev/otpu_linux','weight_staging':'halted only','stream_driver':'existing four-slot, unchanged'}}
    samples=[]
    for i,row in enumerate(r['records']):
        pl=dict(row['pl_run'],run_id=str(i),phase='decode',phase_semantics=row['kind']+'/'+row['phase']+' synthetic layer stage')
        samples.append({'request_id':str(i),'session_id':BOOT,'status':'ok','warmup':False,'output_tokens':0,
            'timing':{'ttft_ms':None,'prefill_host_ms':None,'decode_step_ms':None,'inter_token_ms':None},'pl_runs':[pl],'experts':None,'transfers':[]})
    return {'schema_version':'observability-v1','evidence':'board','passed':True,'condition':c,'samples':samples,
        'provenance':{'source_sha256':m['source_sha256'],'bitstream_sha256':BIT,'limits':m['limitations']}}


def collect(out):
    m=check(out/'payload');stage=json.loads((out/'staging.json').read_text());remote=stage['remote'];ev=out/('evidence-'+stamp());ev.mkdir()
    need(remote.startswith('/home/ubuntu/opentpu-qwen35-layer/') and remote.rsplit('/',1)[1].isalnum(),'Bad remote')
    ssh('cd '+remote+' && tar cf evidence.tar run-* manifest.json');scp(SSH+':'+remote+'/evidence.tar',ev/'evidence.tar')
    with tarfile.open(ev/'evidence.tar') as tar:
        for f in tar.getmembers():need(not Path(f.name).is_absolute() and '..' not in Path(f.name).parts and (f.isfile() or f.isdir()),'Unsafe archive')
        tar.extractall(ev/'raw',filter='data')
    need(sha(ev/'raw/manifest.json')==stage['manifest_sha256'],'Manifest changed');paths=list((ev/'raw').glob('run-*/report.json'));need(len(paths)==1,'Ambiguous board run')
    r=json.loads(paths[0].read_text());need(r['passed'] and r['drained'] and r['boot_id_after']==BOOT,'Board failed');need(len(r['records'])==16,'Missing stages')
    for i,c in enumerate(m['cases']):
        for j,w in enumerate(c['checks']):need((paths[0].parent/f'actual-{i}-{j}.bin').read_bytes()==(out/'payload'/w['file']).read_bytes(),'Independent raw comparison failed')
    command([sys.executable,'-B',ROOT/'tools/observability_report.py',paths[0].parent/'observability.json','--output',ev/'formal'])
    audit=helper('audit',ROOT/'rtl/vivado2018_adapter.py');need(audit.manifest()==m['upstream_sha256'],'Upstream changed')
    old=json.loads((OLD/'evidence-20261204T063059473317Z/report.json').read_text())
    need(old['passed'] and old['bitstream_sha256']==BIT and old['boot_id']==BOOT,'Expert baseline identity mismatch')
    analysis=analyze(r,old['groups'])
    save(ev/'analysis.json',analysis)
    save(ev/'report.json',dict(r,upstream_unchanged=True,formal_report=str(ev/'formal/report.json'),analysis=analysis,
        expert_baseline_sha256=sha(OLD/'evidence-20261204T063059473317Z/report.json')))
    print(json.dumps({'passed':True,'report':str(ev/'report.json')}));return 0


def analyze(report,expert_groups):
    """Postprocessing only: device means, full counters and explicit expert-only assumptions."""
    import statistics
    rows=report['records'];need(len(rows)==16,'Expected two positions, two layers, four stages')
    groups={};layers={};phase_names=('mixer','route_shared','experts','combine')
    for kind in ('delta','gqa'):
        groups[kind]={};layers[kind]=[]
        for phase in phase_names:
            part=[x for x in rows if x['kind']==kind and x['phase']==phase]
            need(len(part)==2 and {x['pos'] for x in part}=={0,1},'Incomplete group '+kind+'/'+phase)
            deltas=[{k:x['pl_run']['counters']['after']['values'][k]-x['pl_run']['counters']['before']['values'][k]
                for k in x['pl_run']['counters']['before']['values']} for x in part]
            groups[kind][phase]={'n':2,'device_ms_mean':statistics.mean(x['device_ms'] for x in part),
                'cycles_mean':statistics.mean(x['pl_run']['cycles'] for x in part),
                'counter_means':{k:statistics.mean(d[k] for d in deltas) for k in deltas[0]}}
        for pos in (0,1):
            part=[x for x in rows if x['kind']==kind and x['pos']==pos]
            layers[kind].append({'pos':pos,'device_ms':sum(x['device_ms'] for x in part),
                'non_routed_expert_ms':sum(x['device_ms'] for x in part if x['phase']!='experts'),
                'counter_totals':{k:sum(x['pl_run']['counters']['after']['values'][k]-x['pl_run']['counters']['before']['values'][k] for x in part)
                    for k in part[0]['pl_run']['counters']['before']['values']}})
    base=30*statistics.mean(x['non_routed_expert_ms'] for x in layers['delta'])+10*statistics.mean(x['non_routed_expert_ms'] for x in layers['gqa'])
    base_by_pos={str(pos):30*layers['delta'][pos]['non_routed_expert_ms']+10*layers['gqa'][pos]['non_routed_expert_ms'] for pos in (0,1)}
    hit=expert_groups['Hit']['device_ms_mean'];miss=expert_groups['Miss']['device_ms_mean']
    need(0<hit<miss,'Invalid measured expert costs')
    estimates=[{'hit_rate':h,'expected_misses':320*(1-h),'non_routed_expert_ms':base,
        'routed_experts_ms':320*(h*hit+(1-h)*miss),'combined_device_reference_ms':base+320*(h*hit+(1-h)*miss),
        'pos1_non_routed_reference_ms':base_by_pos['1']+320*(h*hit+(1-h)*miss)} for h in (0,.5,.8,.9,.95,.99,1)]
    return {'evidence':'layered-synthetic-estimate-not-real-35B-inference','groups':groups,'layers':layers,
        'non_routed_expert_40_layer_reference_ms':base,'non_routed_expert_by_position_ms':base_by_pos,
        'current_40_layer_resident_stage_sum_reference_ms':30*statistics.mean(x['device_ms'] for x in layers['delta'])+10*statistics.mean(x['device_ms'] for x in layers['gqa']),
        'expert_single_hit_ms':hit,'expert_single_miss_ms':miss,'sensitivity':estimates,
        'limits':['30 DeltaNet + 10 GQA, top8=320 calls/token are structural assumptions, not 40 measured layers.',
            'Non-routed term already includes shared expert and combine; do not add shared expert again.',
            'The current eight-expert stage is excluded before inserting Step8.4c Hit/Miss; Miss already contains refill and compute.',
            'Only pos0/1 and cap128; neither steady-state convolution nor long-context attention is measured.',
            'Excludes embedding/head/final norm, host program loading, stopped expert staging, network refill of non-expert weights and state inspection.',
            'Different synthetic weights and unweighted single-expert versus expert-major weighted execution; costs are transferable assumptions, not identical execution paths.',
            'Cache hit rates are hypothetical; no real routing/locality or realistic 40-layer residency has been validated.']}


def main():
    p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group(required=True);g.add_argument('--prepare',action='store_true')
    for n in ('check','stage','run','collect'):g.add_argument('--'+n,type=Path)
    a=p.parse_args()
    if a.prepare:return prepare()
    if a.check:check(a.check.resolve());print('Assets checked; no hardware access');return 0
    if a.stage:return stage(a.stage.resolve())
    if a.run:return run(a.run.resolve())
    return collect(a.collect.resolve())


if __name__=='__main__':raise SystemExit(main())
