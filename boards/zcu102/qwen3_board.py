"""Qwen3 INT8/FP4 board baselines: PC ISA reference and root Linux inference.
No passwords, key-file reads, reboot, upstream edits, or MoE/Step8.4 actions.
"""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import gc
import importlib.util
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tarfile
import time

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
CONFIG = 'configs/zcu102-qwen3-int8-board.json'
BIT_SHA = '99d974297a306b5f3b242d299e82c57ca75c2b8e183662df95044fd7502adebc'


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(4<<20),b''):h.update(b)
    return h.hexdigest()


def save(path,obj):
    Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def need(ok,message):
    if not ok:raise RuntimeError(message)


def stamp():return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')


def module(name,path):
    s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m


def command(args,cwd=None,timeout=600):
    start=time.monotonic()
    p=subprocess.run(list(map(str,args)),cwd=cwd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
    need(p.returncode==0,f'Command failed {p.returncode}: {args[0]}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}')
    return p.stdout,time.monotonic()-start


def reference(out):
    """Original compiler and persistent original ISA simulator; no custom numerics."""
    os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',
        OTPU_IMG_CACHE='0',OTPU_IMAGE_CACHE='0',OTPU_PROG_CACHE='0',OMP_NUM_THREADS='2',OPENBLAS_NUM_THREADS='2',MKL_NUM_THREADS='2')
    sys.path.insert(0,str(ROOT/'third_party/opentpu'))
    import numpy as np
    from transformers import AutoTokenizer
    from safetensors import safe_open
    from opentpu import target,isa
    from opentpu.isasim import Machine
    from opentpu.llm import qwen3 as q
    os.chdir(ROOT)
    cfgdata=json.loads((out/'config.json').read_text());model=Path(cfgdata['asset_directory'])
    lock=json.loads((ROOT/cfgdata['asset_lock']).read_text(encoding='utf-8'))
    need(lock['revision']==cfgdata['revision'] and lock['model_id']==cfgdata['model_id'],'Model identity mismatch')
    for entry in lock['files']:need(sha(model/entry['path'])==entry['sha256'],'Locked model file changed: '+entry['path'])
    old=json.loads((Path(cfgdata['image_directory'])/'offline.json').read_text())
    cfg=target.config(cfgdata['target']);need(asdict(cfg)==old['config'],'Image/production architecture mismatch')
    spec=q.Spec.from_hf(model);spec.check(cfg)
    fmt=cfgdata['quantization'];need(fmt in ('int8','fp4') and cfgdata['head_format']=='int8','Unsupported formats')
    layout=spec.image(cfg,cap=cfgdata['context_capacity'],rows=cfgdata['image_rows'],wformat=fmt,head_format='int8')
    if fmt=='int8':
        imagefile=Path(cfgdata['image_directory'])/'qwen3-0.6b-int8.bin'
        need(sha(imagefile)==old['image_sha256'],'Packed image changed')
        need(layout.nbytes==old['image_bytes']==imagefile.stat().st_size,'Image layout mismatch')
    else:
        need(cfg.PAIR,'FP4 target must retain PAIR')
        assets=out.parent/'model-assets';assets.mkdir(exist_ok=False)
        imagefile=assets/'qwen3-0.6b-fp4-int8-head.bin'
        print('Packing FP4 body + INT8 head from locked original weights',flush=True)
        weights=q.load_weights(model);weights.CACHE=0
        images=layout.build(weights);images[0].tofile(imagefile)
        del images,weights;gc.collect()
        need(imagefile.stat().st_size==layout.nbytes,'FP4 image layout mismatch')
        old={**old,'image_sha256':sha(imagefile),'image_bytes':layout.nbytes}
    tokenizer=AutoTokenizer.from_pretrained(model,local_files_only=True)
    need(tokenizer.encode(cfgdata['prompt'],add_special_tokens=False)==cfgdata['prompt_token_ids'],'Prompt tokenization changed')
    # Open only the requested embedding rows, never materialize the full checkpoint.
    names=[x['path'] for x in lock['files'] if x['path'].endswith('.safetensors')]
    need(len(names)==1,'Expected locked single-file 0.6B checkpoint')
    packed=np.memmap(imagefile,mode='r',dtype=np.uint8)
    machine=Machine(cfg,[[]],[packed]);program_at=(layout.nbytes+4095)//4096*4096
    need(program_at+cfg.IMEM_WORDS*4+(1<<20)<cfg.DRAM_BYTES,'No program/safety space')
    cases=[];history=list(cfgdata['prompt_token_ids']);generated=[]
    with safe_open(model/names[0],framework='pt',device='cpu') as tensors:
        embedding=tensors.get_slice('model.embed_tokens.weight')
        pos=0
        while pos<len(history):
            start=time.monotonic();token=history[pos]
            x=q.F.ftz(embedding[token:token+1].float().numpy().reshape(-1).astype(np.float32))
            cos,sin=q.rope_tables(spec,pos)
            inputs=[]
            for key,data in [('x',x),('cos',cos),('sin',sin)]:
                v=np.ascontiguousarray(data,dtype=np.float32).view(np.uint8).reshape(-1)
                name=f'position-{pos}-{key}.bin';v.tofile(out/name)
                address=layout.io[key];machine.slices[0].dram[address:address+len(v)]=v
                inputs.append({'file':name,'address':address,'bytes':len(v)})
            programs=layout.compile_step(pos)
            words=isa.assemble(programs[0]);need(words.size<=cfg.IMEM_WORDS,'Program exceeds IMEM')
            pname=f'position-{pos}-program.bin';words.astype('<u4').tofile(out/pname)
            machine.load(programs).run(max_steps=1000000)
            raw=machine.slices[0].dram[layout.io['logits']:layout.io['logits']+4*layout.v_loc].copy()
            logits=raw.view(np.float32);need(np.isfinite(logits).all(),'Nonfinite ISA logits')
            gname=f'position-{pos}-golden.bin';raw.tofile(out/gname)
            top=int(np.argmax(logits));phase='prefill' if pos<len(cfgdata['prompt_token_ids']) else 'decode'
            case={'position':pos,'phase':phase,'input_token_id':token,'inputs':inputs,'program':pname,
                'instructions':len(programs[0]),'dynamic_instructions':machine.slices[0].icount,
                'instruction_mix':dict(Counter(isa.OPNAMES[i.op] for i in programs[0])),
                'golden':gname,'logits_address':layout.io['logits'],'logits_bytes':len(raw),'argmax':top,
                'is_sampling_position':pos>=len(cfgdata['prompt_token_ids'])-1,
                'isa_host_seconds':time.monotonic()-start}
            cases.append(case);save(out/'reference-progress.json',{'cases':cases,'generated_ids':generated})
            print(f'ISA position {pos}: {phase}, token={token}, argmax={top}, seconds={case["isa_host_seconds"]:.2f}',flush=True)
            if case['is_sampling_position']:
                generated.append(top)
                if top in spec.eos or len(generated)>=cfgdata['max_new_tokens']:break
                history.append(top)
            pos+=1
    result={'passed':True,'evidence':'isa','config':asdict(cfg),'arch_hash':target.arch_hash(cfg),
        'model_id':lock['model_id'],'revision':lock['revision'],'assets':lock['files'],
        'asset_lock_sha256':sha(ROOT/cfgdata['asset_lock']),'image_sha256':old['image_sha256'],
        'image_bytes':old['image_bytes'],'image_path':str(imagefile),'program_at':program_at,
        'cases':cases,'generated_ids':generated,'generated_text':tokenizer.decode(generated),
        'eos_ids':list(spec.eos),'processed_history':history[:len(cases)],'sampling':'greedy',
        'weights_sha256':next(x['sha256'] for x in lock['files'] if x['path'].endswith('.safetensors'))}
    save(out/'reference.json',result)


def prepare(config_path=CONFIG):
    cfg=json.loads((ROOT/config_path).read_text(encoding='utf-8'))
    b=module('bringup',ROOT/'boards/zcu102/board_bringup.py');before=b.manifest()
    out=Path(cfg['output_root'])/stamp();out.mkdir(parents=True,exist_ok=False)
    need(ROOT not in out.resolve().parents and str(out).isascii(),'External ASCII output required')
    payload=out/'payload';payload.mkdir();save(payload/'config.json',cfg)
    progress={'passed':False,'stage':'reference','PC_created_utc':datetime.now(timezone.utc).isoformat()}
    save(out/'progress.json',progress)
    try:
        env=os.environ.copy();env['PYTHONDONTWRITEBYTECODE']='1'
        with (out/'reference.log').open('wb') as log:
            start=time.monotonic()
            child=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--reference',str(payload)],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
            try:code=child.wait(timeout=cfg['reference_timeout_seconds'])
            except BaseException:
                subprocess.run(['taskkill','/PID',str(child.pid),'/T','/F'],capture_output=True,timeout=30);raise
        save(out/'reference-process.json',{'exit_code':code,'host_seconds':time.monotonic()-start,'log_sha256':sha(out/'reference.log')})
        need(code==0,'ISA reference failed; see reference.log')
        ref=json.loads((payload/'reference.json').read_text());ssh=cfg['ssh_target'];remote='/home/ubuntu/opentpu-qwen3/'+out.name
        prefix=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10',ssh]
        modeldir='/home/ubuntu/opentpu-qwen3/model-assets';modelpath=modeldir+'/'+ref['image_sha256']+'.bin'
        command(prefix+['mkdir -p '+shlex.quote(remote)+' '+shlex.quote(modeldir)])
        check=subprocess.run(prefix+['test -f '+shlex.quote(modelpath)+' && sha256sum '+shlex.quote(modelpath)],capture_output=True,text=True,timeout=60)
        cached=check.returncode==0 and check.stdout.split()[0]==ref['image_sha256']
        transfer={'cache_hit':cached,'bytes':0,'PC_to_SD_seconds':0.0,'image_path':modelpath}
        if not cached:
            partial=modelpath+'.partial-'+out.name;print(f'Transferring {ref["image_bytes"]} image bytes to SD',flush=True)
            _,elapsed=command(['scp','-o','BatchMode=yes','-o','ConnectTimeout=10',ref['image_path'],ssh+':'+partial],timeout=1800)
            digest,_=command(prefix+['sha256sum '+shlex.quote(partial)])
            need(digest.split()[0]==ref['image_sha256'],'Remote image transfer hash mismatch')
            command(prefix+['mv -n '+shlex.quote(partial)+' '+shlex.quote(modelpath)])
            transfer.update(bytes=ref['image_bytes'],PC_to_SD_seconds=elapsed)
        save(out/'model-transfer.json',transfer);save(payload/'model-transfer.json',transfer)
        accepted=Path(cfg['linux_baseline']);c1accept=json.loads((accepted.parent/'acceptance.json').read_text())
        need(c1accept['passed'],'C1 not accepted')
        for src,name in [(Path(__file__),'qwen3_board.py'),(ROOT/'tools/observability_report.py','observability_report.py'),
                         (accepted/'linux_selftest.py','linux_selftest.py')]:shutil.copyfile(src,payload/name)
        if cfg.get('int8_board_report'):
            baseline=json.loads(Path(cfg['int8_board_report']).read_text())
            need(baseline['passed'] and baseline['evidence']=='board','INT8 board baseline not accepted')
            same_history=ref['processed_history']==[p['input_token_id'] for p in baseline['positions']]
            save(out/'history-check.json',{'same_processed_history':same_history,'int8':baseline['generated_token_ids'],'candidate':ref['generated_ids']})
            need(same_history,'Independent FP4 history differs: retain this reference and prepare a separate common-history profile before claiming speedup')
            shutil.copyfile(Path(cfg['int8_board_report']),payload/'int8-board-report.json')
        # These are the exact previously accepted module and converted bitstream.
        remote_c1=cfg['remote_linux_baseline']
        for name,expected in [('linux_transport.ko',c1accept['remote_artifact_sha256'][remote_c1+'/linux_transport.ko']),
                              ('zcu102_d128.bit.bin',c1accept['remote_artifact_sha256']['/lib/firmware/opentpu-c1-7480326630c98fc2.bin'])]:
            command(['scp','-o','BatchMode=yes',ssh+':'+remote_c1+'/'+name,payload/name])
            need(sha(payload/name)==expected,'Accepted hardware asset changed: '+name)
        try:head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True,stderr=subprocess.DEVNULL).strip()
        except (OSError,subprocess.CalledProcessError):head=None
        manifest={'kind':'qwen3-d128-board-assets-v1','config':cfg,'reference':ref,'remote_model_image':modelpath,
            'bitstream_sha256':BIT_SHA,'git_head':head,'upstream_sha256':before,
            'files':{p.name:sha(p) for p in sorted(payload.iterdir()) if p.is_file()}}
        save(payload/'manifest.json',manifest)
        archive=out/'payload.tar'
        with tarfile.open(archive,'w') as t:
            for p in sorted(payload.iterdir()):t.add(p,arcname=p.name)
        command(['scp','-o','BatchMode=yes',archive,ssh+':'+remote+'/payload.tar'])
        command(prefix+['cd '+shlex.quote(remote)+' && tar xf payload.tar && python3 qwen3_board.py --check .'])
        need(b.manifest()==before,'Upstream changed')
        progress.update(passed=True,stage='ready-for-root',remote_payload=remote,upstream_unchanged=True,
            root_command='sudo python3 qwen3_board.py --run .')
        save(out/'report.json',progress)
    except Exception as exc:
        progress.update(passed=False,error=f'{type(exc).__name__}: {exc}',upstream_unchanged=b.manifest()==before)
        save(out/'report.json',progress);raise
    finally:save(out/'progress.json',progress)
    print(json.dumps({'passed':True,'report':str(out/'report.json'),'remote_payload':remote}),flush=True)


def verify(folder):
    m=json.loads((folder/'manifest.json').read_text())
    for name,digest in m['files'].items():
        need(Path(name).name==name and sha(folder/name)==digest,'Payload changed: '+name)
    return m


def wait(t,mask,wanted,seconds,check_errors=True):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        st=t.reg(12)
        if check_errors:need(not st&0x312,'Hardware ERROR/AXI_ERR/WAIT_TO/ECC: '+hex(st))
        if st&mask==wanted:return st
        time.sleep(.001)
    raise TimeoutError('Hardware status timeout')


def load_cold(folder,m,L):
    reserved=L.reservation()
    manager=Path('/sys/class/fpga_manager/fpga0')
    if m['config'].get('reuse_loaded_hardware',False):
        need(Path('/sys/module/linux_transport').exists() and Path('/dev/otpu_linux').exists(),'Expected loaded module/device; refusing automatic replacement')
        need((manager/'state').read_text().strip()=='operating','Expected operating FPGA')
        version,_=command(['modinfo','-F','srcversion',folder/'linux_transport.ko'])
        need(version.strip()==Path('/sys/module/linux_transport/srcversion').read_text().strip(),'Loaded module source identity mismatch')
    else:
        need(not Path('/sys/module/linux_transport').exists(),'Existing module: stop/review before reprogramming; do not reload over a live owner')
        binary=folder/'zcu102_d128.bit.bin';name='opentpu-c2-'+sha(binary)[:16]+'.bin'
        dst=Path('/lib/firmware')/name
        if dst.exists():need(sha(dst)==sha(binary),'Firmware cache changed')
        else:shutil.copyfile(binary,dst)
        (manager/'flags').write_text('0');(manager/'firmware').write_text(name)
        need((manager/'state').read_text().strip()=='operating','FPGA load did not reach operating')
        command(['insmod',folder/'linux_transport.ko'])
    need(Path('/dev/otpu_linux').exists(),'Driver probe failed; inspect kernel-filtered.log')
    t=L.Transport()
    identity={'id':t.reg(0),'regmap':t.reg(60),'build_id':t.reg(72),'cfg_hash':t.reg(156),'core_khz':t.reg(68),
        'driver_reservation_checked':t.meta(0),'clock_hz':t.meta(1),'hp_read_width':t.meta(2),'hp_write_width':t.meta(3),'hpm_width':t.meta(4)}
    need(identity['id']==0x4f545055 and identity['regmap']==5 and identity['build_id']==0xb183b001 and
         identity['cfg_hash']==m['reference']['arch_hash'] and identity['core_khz']==49995,'Wrong hardware identity')
    need(identity['driver_reservation_checked']==1 and identity['hp_read_width']==identity['hp_write_width']==identity['hpm_width']==0,'Unsafe driver mapping/interfaces')
    if m['config']['quantization']=='fp4':
        caps=t.reg(64)
        need(caps&0x30==0x30,'FP4/PAIR capabilities missing')
        identity['FP4_PAIR_caps']=caps
    return t,reserved,identity


def write_exact(t,data,address):
    need(os.pwrite(t.fd,data,address)==len(data),'Short device write')


def run_board(folder):
    import numpy as np
    L=module('linux_c1',folder/'linux_selftest.py');L.root_required();m=verify(folder);cfg=m['config'];ref=m['reference']
    out=folder/('run-'+stamp());out.mkdir();report={'passed':False,'kind':'qwen3-board-incomplete','evidence':'board'}
    t=None;runs=[];records=[];generated=[];timing={};device_started=False
    try:
        start=time.monotonic();image=Path(m['remote_model_image'])
        need(image.is_file() and image.stat().st_size==ref['image_bytes'] and sha(image)==ref['image_sha256'],'Remote locked model image mismatch')
        timing['SD_image_sha_verification_seconds']=time.monotonic()-start
        t,reserved,identity=load_cold(folder,m,L)
        save(out/'hardware.json',{'reservation':reserved,'identity':identity})
        t.write(8,0);wait(t,8,8,5)
        chunk=cfg['transfer_chunk_bytes']
        with image.open('rb') as f:
            probe=f.read(chunk)
        begin=time.monotonic();write_exact(t,probe,0);w=time.monotonic()-begin
        begin=time.monotonic();need(os.pread(t.fd,len(probe),0)==probe,'16MiB preflight readback failed');r=time.monotonic()-begin
        timing['DDR_preflight']={'bytes':len(probe),'write_seconds':w,'read_seconds':r}
        print(f'DDR 16MiB preflight: write={w:.3f}s read={r:.3f}s',flush=True)
        start=time.monotonic();address=0
        with image.open('rb') as f:
            for data in iter(lambda:f.read(chunk),b''):
                write_exact(t,data,address);address+=len(data)
                if address%(64<<20)==0:print(f'Model DDR write {address}/{ref["image_bytes"]}',flush=True)
        timing['SD_to_DDR_write_seconds']=time.monotonic()-start
        start=time.monotonic();h=hashlib.sha256();address=0
        while address<ref['image_bytes']:
            n=min(chunk,ref['image_bytes']-address);data=os.pread(t.fd,n,address);need(len(data)==n,'Short DDR readback')
            h.update(data);address+=n
        need(h.hexdigest()==ref['image_sha256'],'Full model DDR readback SHA mismatch')
        timing['DDR_full_readback_sha_seconds']=time.monotonic()-start;timing['model_bytes']=ref['image_bytes']
        save(out/'load-timing.json',timing)
        print('Full model image in DDR verified, beginning token runs',flush=True)
        request_start=time.monotonic();first_token_at=None;decode_ms=[];sample_times=[]
        for case in ref['cases']:
            position=case['position'];phase=case['phase'];begin=time.monotonic()
            if phase=='decode':need(generated[-1]==case['input_token_id'],'Closed-loop input token mismatch')
            start=time.monotonic()
            for part in case['inputs']:write_exact(t,(folder/part['file']).read_bytes(),part['address'])
            host_input_ms=(time.monotonic()-start)*1000
            start=time.monotonic();program=(folder/case['program']).read_bytes();write_exact(t,program,ref['program_at'])
            program_write_ms=(time.monotonic()-start)*1000
            start=time.monotonic();t.write(16,ref['program_at']);t.write(20,case['instructions']);t.write(8,2);wait(t,4,0,5)
            program_load_ms=(time.monotonic()-start)*1000
            t.write(8,4);before=t.snap(reserved['boot_id']);start=time.monotonic();t.write(8,1);device_started=True
            wait(t,1,1,cfg['run_timeout_seconds']);status=wait(t,8,8,5)
            run_host_ms=(time.monotonic()-start)*1000
            cycles=t.reg(24)|(t.reg(28)<<32);icount=t.reg(32);after=t.snap(reserved['boot_id'])
            start=time.monotonic();actual=os.pread(t.fd,case['logits_bytes'],case['logits_address']);read_ms=(time.monotonic()-start)*1000
            (out/f'position-{position}-actual.bin').write_bytes(actual)
            expected=(folder/case['golden']).read_bytes();same=actual==expected
            values=np.frombuffer(actual,dtype='<f4');need(len(actual)==case['logits_bytes'] and np.isfinite(values).all(),'Invalid real logits')
            top=int(np.argmax(values));now=time.monotonic()
            if case['is_sampling_position']:
                generated.append(top);sample_times.append(now)
                if first_token_at is None:first_token_at=now
            if phase=='decode':decode_ms.append((now-begin)*1000)
            row={'position':position,'phase':phase,'input_token_id':case['input_token_id'],'argmax':top,
                'logits_bitwise_equal':same,'logits_bytes':len(actual),'actual_sha256':hashlib.sha256(actual).hexdigest(),
                'icount':icount,'host_input_ms':host_input_ms,'program_write_ms':program_write_ms,'program_load_ms':program_load_ms,
                'run_host_wait_ms':run_host_ms,'logits_read_ms':read_ms,'step_host_ms':(now-begin)*1000,
                'static_instruction_mix':case['instruction_mix']}
            records.append(row)
            runs.append({'run_id':f'{phase}-{position}','phase':phase,'cycles':cycles,
                'counters':{'regmap':5,'scope':'run_only','dram_beat_bytes':64,'before':before,'after':after},
                'completion':{'halted':bool(status&1),'wr_idle':bool(status&8),'output_visible':len(actual)==case['logits_bytes']}})
            save(out/'partial.json',{'records':records,'pl_runs':runs,'generated_ids':generated,'load_timing':timing})
            print(f'Board position {position}: cycles={cycles}, bitwise={same}, argmax={top}',flush=True)
            need(same,f'Raw logits bit mismatch at position {position}')
            need(top==case['argmax'] and icount==case['dynamic_instructions'],'Token/instruction count mismatch')
            need(after['values']['RUNNING']-before['values']['RUNNING']==cycles>0,'CYCLES/SNAP mismatch')
            t.write(8,0);wait(t,8,8,5)
        need(generated==ref['generated_ids'] and first_token_at is not None,'Generated sequence mismatch')
        report={'schema_version':'observability-v1','evidence':'board','passed':True,
            'condition':{'target':'ZCU102-xczu9eg-ffvb1156-2-e','implementation_id':'qwen3-d128-linux-int8-v1',
                'quantization':cfg['quantization'],'cache_state':'cold','clock_khz':identity['clock_hz']/1000,
                'model':{'id':cfg['model_id'],'revision':cfg['revision'],'weights_sha256':ref['weights_sha256']},
                'workload':{'prompt':cfg['prompt'],'prompt_token_ids':cfg['prompt_token_ids'],'max_new_tokens':cfg['max_new_tokens'],
                    'batch_size':1,'context_capacity':cfg['context_capacity'],'prefill_chunk':1,'sampling':'greedy'},
                'architecture':{'S':1,'D':128,'MCOLS':2,'ACT_ROWS':2,'CFG_HASH':ref['arch_hash'],'head_format':'int8'},
                'environment':{'kernel':platform.release(),'python':platform.python_version(),'numpy':np.__version__,
                    'SD_page_cache':'warmed by SHA verification','device_weights':'freshly loaded','Linux_boot_id':reserved['boot_id']},
                'transport':{'kind':'root-exclusive-/dev/otpu_linux','memory':'1GiB boot no-map; Device mappings; aligned IO and barriers',
                    'generation':'host supplies embedding/RoPE; board argmax must match before next prepared input'}},
            'provenance':{'source_sha256':{n:v for n,v in m['files'].items() if n.endswith('.py')},'bitstream_sha256':BIT_SHA,
                'module_sha256':sha(folder/'linux_transport.ko'),'image_sha256':ref['image_sha256'],'asset_lock_sha256':ref['asset_lock_sha256'],
                'model_assets':ref['assets'],'target_config':ref['config'],'git_head':m['git_head'],
                'clock_source':'Linux clk_get_rate, not oscillator calibration','counter_scope':'LOAD excluded; snapshot window includes host polling',
                'timing_limits':'No real PC streaming request: TTFT and PC inter-token metrics intentionally null'},
            'samples':[{'request_id':'france-greedy-1','session_id':out.name,'status':'ok','warmup':False,'output_tokens':len(generated),
                'timing':{'ttft_ms':None,'prefill_host_ms':(first_token_at-request_start)*1000,'decode_step_ms':decode_ms,'inter_token_ms':None},
                'pl_runs':runs,'experts':None,'transfers':None}],
            'model_load':timing,'PC_to_SD':json.loads((folder/'model-transfer.json').read_text()),'positions':records,
            'generated_token_ids':generated,'generated_text':ref['generated_text'],
            'PS_sampling_intervals_ms':[(b-a)*1000 for a,b in zip(sample_times,sample_times[1:])],
            'hardware':{'reservation':reserved,'identity':identity}}
        report['provenance']['hardware_reused_without_reprogramming']=cfg.get('reuse_loaded_hardware',False)
        report['provenance']['implementation_id_note']='Legacy identifier names the shared D128 board execution path; actual quantization is condition.quantization'
        save(out/'report.json',report)
        command([sys.executable,folder/'observability_report.py',out/'report.json','--output',out/'validation'])
        report['validation_exit_code']=0
    except Exception as exc:
        report.update(passed=False,error=f'{type(exc).__name__}: {exc}',positions=records,pl_runs_partial=runs,model_load=timing,PL_RUN_started=device_started)
        print('FAILED:',report['error'],flush=True)
    finally:
        if t is not None:t.close()
        d=subprocess.run(['dmesg'],capture_output=True,text=True)
        (out/'kernel-filtered.log').write_text('\n'.join(x for x in d.stdout.splitlines() if 'otpu_linux' in x or 'opentpu' in x or 'fpga_manager' in x)+'\n')
        report['Linux_boot_id_after']=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        save(out/'report.json',report)
    print(json.dumps({'passed':report['passed'],'report':str(out/'report.json')}),flush=True)
    return 0 if report['passed'] else 1


def main():
    p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--prepare',action='store_true');g.add_argument('--reference',type=Path)
    g.add_argument('--check',type=Path);g.add_argument('--run',type=Path)
    p.add_argument('--config',default=CONFIG,help='PC preparation configuration, relative to repository root')
    a=p.parse_args()
    if a.prepare:prepare(a.config)
    elif a.reference:reference(a.reference.resolve())
    elif a.check:verify(a.check.resolve());print('Payload hashes verified; no hardware access')
    else:return run_board(a.run.resolve())
    return 0


if __name__=='__main__':raise SystemExit(main())
