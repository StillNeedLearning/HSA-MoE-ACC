"""Step8.4b only. Three refill paths, existing driver/bitstream, no hardware rebuild.
PC: --prepare / --client DIR / --collect DIR. Board sudo: --serve DIR.
"""
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
import os
import platform
from pathlib import Path
import secrets
import shutil
import socket
import statistics
import struct
import subprocess
import sys
import tarfile
import time
import zlib

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
BASE = Path('D:/workspace/moe_lab/output/zcu102-expert-stream-opt')
OLD = Path('D:/workspace/moe_lab/output/zcu102-expert-stream/20261127T054838382319Z')
OLD_EVIDENCE = OLD/'evidence-20261127T055132585237Z'
NAMES = ('boards/zcu102/expert_stream_opt.py', 'tests/test_expert_stream_opt.py', 'docs/zcu102-expert-stream-opt.md')
GROUPS = ('baseline', 'pipeline_sha', 'pipeline_crc32')
CHUNK = 65536
SIZE = 1691648
PORT = 18585


def stamp(): return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
def need(ok, msg):
    if not ok: raise RuntimeError(msg)
def save(p, obj): Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def clock_info(name):
    c=time.get_clock_info(name)
    return {'implementation':c.implementation,'resolution_seconds':c.resolution,'monotonic':c.monotonic,'adjustable':c.adjustable}
def pc_now():return time.perf_counter_ns()
def helper(name, path):
    s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
def command(args, cwd=None):
    p=subprocess.run(list(map(str,args)),cwd=cwd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=600)
    need(p.returncode==0,f'{args[0]} exit {p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}')
    return p.stdout+p.stderr
def E_local(): return helper('expert_base', ROOT/'boards/zcu102/expert_stream.py')
def publish(valid, callback):
    need(valid, 'Integrity failure: COMMIT prohibited')
    return callback()
def stats(values):
    a=sorted(values);need(bool(a),'No samples')
    return {'n':len(a),'mean':statistics.mean(a),'p50':statistics.median(a),'p95':a[math.ceil(.95*len(a))-1],'min':a[0],'max':a[-1]}


def receive_payload(sock, case, group, writer, recv, clock=time.monotonic_ns):
    """Calls are sequential; kernel TCP reception can overlap hash/write work.
    recv_wait is call residence time, NEVER used as a wire-throughput denominator.
    A bad pipelined payload may occupy the private slot, but never becomes valid.
    """
    need(group in GROUPS,'Unknown group')
    h=hashlib.sha256() if group!='pipeline_crc32' else None
    crc=0;at=0;trace=[];origin=clock();sums={'recv_wait_ms':0.,'checksum_ms':0.,'ddr_write_ms':0.}
    body=None;last_received=origin
    while at<SIZE:
        n=SIZE if group=='baseline' else min(CHUNK,SIZE-at)
        a=clock();block=recv(sock,n);b=clock();need(len(block)==n,'Truncated payload')
        if h is not None:h.update(block)
        else:crc=zlib.crc32(block,crc)
        c=clock();written=False
        if group!='baseline':writer(block,at);written=True
        d=clock();last_received=b
        trace.append({'offset':at,'bytes':n,'recv_start_ns':a-origin,'recv_end_ns':b-origin,
                      'checksum_end_ns':c-origin,'write_end_ns':d-origin,'wrote':written})
        sums['recv_wait_ms']+=(b-a)/1e6;sums['checksum_ms']+=(c-b)/1e6
        if written:sums['ddr_write_ms']+=(d-c)/1e6
        if group=='baseline':body=block
        at+=n
    a=clock();valid=h.hexdigest()==case['sha256'] if h is not None else (crc&0xffffffff)==case['crc32'];b=clock()
    sums['checksum_ms']+=(b-a)/1e6
    if group=='baseline' and valid:
        a=clock();writer(body,0);b=clock();sums['ddr_write_ms']+=(b-a)/1e6
        trace.append({'offset':0,'bytes':SIZE,'write_start_ns':a-origin,'write_end_ns':b-origin,'wrote':True})
    end=clock();sums.update(payload_envelope_ms=(end-origin)/1e6,
        body_receive_span_ms=(last_received-origin)/1e6,
        application_gap_ms=(end-origin)/1e6-sum(sums.values()))
    return {'valid':bool(valid),'timing':sums,'trace':trace,'last_receive_ns':last_received,
            'bytes_staged':SIZE if valid or group!='baseline' else 0}


def prepare():
    os.chdir(ROOT);E=E_local();sys.path.insert(0,str(ROOT/'third_party/opentpu'))
    from opentpu import target, isa as I
    from opentpu.isasim import Machine
    import numpy as np
    A=helper('adapter',ROOT/'rtl/vivado2018_adapter.py');before=A.manifest()
    out=BASE/stamp();out.mkdir(parents=True);payload=out/'payload';payload.mkdir();(out/'data').mkdir()
    print('OUTPUT '+str(out),flush=True)
    log=command([sys.executable,'-B','-m','unittest','discover','-s','tests','-p','test_expert_stream_opt.py'])
    (out/'unit-tests.log').write_text(log,encoding='utf-8')
    original=json.loads((OLD/'payload/manifest.json').read_text());sealed=json.loads((OLD/'sealed.json').read_text())
    old=json.loads(next((OLD_EVIDENCE/'raw').glob('run-*/report.json')).read_text())
    need(old['passed'] and original['slot_bytes']==SIZE,'Accepted baseline missing')
    cfg=target.config('configs/zcu102-qwen3-d128.toml');need(target.arch_hash(cfg)==3374276054,'Architecture drift')
    m={'session':secrets.randbelow(0x7ffffffe)+1,'pool_sha256':original['pool_sha256'],'groups':{},
       'PC_clock':clock_info('perf_counter'),
       'bit_sha256':E.BIT_SHA,'module_sha256':sealed['module_sha256'],'module_srcversion':sealed['module_srcversion'],
       'module_path':'/home/ubuntu/opentpu-expert/20261127T054838382319Z/linux_transport.ko',
       'expected_boot_id':old['reservation']['boot_id'],'condition_template':old['condition'],
       'source_sha256':{n:sha(ROOT/n) for n in NAMES},'upstream_sha256':before,'old_report_sha256':sha(next((OLD_EVIDENCE/'raw').glob('run-*/report.json')))}
    for n in NAMES+('boards/zcu102/expert_stream.py','boards/zcu102/linux_transport.c'):
        dest=out/'sources'/n;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/n,dest)
    for c in original['cases']:
        body=(OLD/'data'/c['data']).read_bytes();need(hashlib.sha256(body).hexdigest()==c['golden_sha256']==c['sha256'],'Old slot drift')
        (out/'data'/c['data']).write_bytes(body)
    isa_rows=[]
    for gi,group in enumerate(GROUPS):
        cases=[]
        for source in original['cases']:
            c=copy.deepcopy(source);c['generation']+=1000*gi;c['interval']=source['interval'] if group=='baseline' else 1000
            c['program']=f'{group}-{c["request"]}.bin';body=(out/'data'/c['data']).read_bytes();c['crc32']=zlib.crc32(body)&0xffffffff
            p=E.programs(cfg,c);image=np.zeros(E.PROG+4096,np.uint8)
            image[E.SOURCE:E.SOURCE+64]=np.frombuffer(struct.pack('<10I',*E.words(m,c))+bytes(24),np.uint8)
            image[E.SLOT:E.SLOT+SIZE]=0x55;image[E.OUT-64:E.OUT+SIZE+64]=0xa5
            machine=Machine(cfg,[p],[image]);calls=[]
            def host(mc):
                sl=mc.slices[0];need(sl.dram[E.MB:E.MB+40].tobytes()==struct.pack('<10I',*E.words(m,c)),'ISA request mismatch')
                sl.dram[E.SLOT:E.SLOT+SIZE]=np.frombuffer(body,np.uint8)
                sl.dram[c['flag']:c['flag']+4]=np.frombuffer(struct.pack('<I',c['generation']),np.uint8);calls.append(1)
            machine.host=host;machine.run(max_steps=1000)
            need(machine.slices[0].dram[E.OUT:E.OUT+SIZE].tobytes()==body and len(calls)==1,'ISA golden mismatch')
            c['icount']=machine.slices[0].icount;(payload/c['program']).write_bytes(I.assemble(p).astype('<u4').tobytes())
            cases.append(c);isa_rows.append({'group':group,'request':c['request'],'passed':True});del machine,image
        m['groups'][group]=cases
    for source,name in [(Path(__file__),'expert_stream_opt.py'),(ROOT/'boards/zcu102/expert_stream.py','expert_stream.py'),
                        (ROOT/'boards/zcu102/linux_selftest.py','linux_selftest.py'),(ROOT/'tools/observability_report.py','observability_report.py')]:shutil.copyfile(source,payload/name)
    m['files']={p.name:sha(p) for p in payload.iterdir() if p.is_file()};save(payload/'manifest.json',m)
    save(out/'isa-report.json',{'passed':True,'evidence':'isa','cases':isa_rows,'bytes_compared':len(isa_rows)*SIZE,'upstream_unchanged':before==A.manifest()})
    with tarfile.open(out/'payload.tar','w') as t:
        for p in payload.iterdir():t.add(p,arcname=p.name)
    remote='/home/ubuntu/opentpu-expert-opt/'+out.name
    E.ssh('mkdir -p '+remote);E.scp(out/'payload.tar',E.SSH+':'+remote+'/payload.tar')
    log=E.ssh('cd '+remote+' && tar xf payload.tar && python3 expert_stream_opt.py --check .')
    (out/'remote-check.log').write_text(log,encoding='utf-8')
    save(out/'staging.json',{'passed':True,'remote':remote,'manifest_sha256':sha(payload/'manifest.json'),'PL_started':False,'unit_tests_exit_code':0,
                           'root_command':'sudo python3 expert_stream_opt.py --serve .','no_driver_or_bit_reload':True})
    print(json.dumps({'passed':True,'staging':str(out),'remote':remote}),flush=True);return 0


def check(folder):
    m=json.loads((folder/'manifest.json').read_text())
    for n,h in m['files'].items():need(Path(n).name==n and sha(folder/n)==h,'Asset drift: '+n)
    return m
def net_identity(E,m,c,group,attempt):
    return dict(E.identity(m,c),group=group,attempt=attempt,crc32=c['crc32'])
def doc_report(m, group, records, hardware, reserved):
    c=copy.deepcopy(m['condition_template']);c['implementation_id']='if04-refill-opt-'+group
    c['environment']=hardware['environment']
    c['transport'].update(profile=group,checksum='crc32' if group=='pipeline_crc32' else 'sha256',
        chunk_bytes=SIZE if group=='baseline' else CHUNK,poll_intervals_cycles=[64,1000] if group=='baseline' else [1000],
        PC_source='preloaded same locked slot bytes',PS_pipeline='single application worker; kernel receives concurrently')
    samples=[]
    for row in records:
        run=dict(row['pl_run'],run_id=group+'-'+str(row['request']),phase='prefill',phase_semantics='synthetic slot transfer; no LLM inference')
        samples.append({'request_id':str(row['request']),'session_id':str(m['session']),'status':'ok','warmup':row['warmup'],'output_tokens':0,
            'timing':{'ttft_ms':None,'prefill_host_ms':None,'decode_step_ms':None,'inter_token_ms':None},'pl_runs':[run],
            'experts':{'lookups':1,'hits':0,'misses':1,'refill_bytes':SIZE,'wait_ms':row['refill_ms']},
            'transfers':[{'path':'pc_ps','direction':'write','bytes':SIZE,'elapsed_ms':row['network_service_ms']},
                         {'path':'ps_pl','direction':'write','bytes':SIZE,'elapsed_ms':row['ddr_write_ms']+row['commit_ms']}]})
    return {'schema_version':'observability-v1','evidence':'board','passed':True,'condition':c,'samples':samples,'records':records,
        'hardware':hardware,'reservation':reserved,'provenance':{'source_sha256':m['source_sha256'],'bitstream_sha256':m['bit_sha256'],
        'module_sha256':m['module_sha256'],'pool_sha256':m['pool_sha256'],'no_driver_or_bit_reload':True,
        'PC_clock':m['PC_clock'],
        'timing_semantics':'PS monotonic clock for all additive PS stages; PC local durations are nested diagnostic windows, not additive or clock-synchronized',
        'schema_compatibility':'Inherited synthetic token placeholders; output_tokens=0, not LLM prefill or generation'}}


def serve(folder):
    import numpy as np
    need(os.geteuid()==0,'Use board sudo');need(not list(folder.glob('run-*')),'Fresh staged directory required')
    m=check(folder);E=helper('expert_base',folder/'expert_stream.py');L=helper('linux',folder/'linux_selftest.py')
    reserved=L.reservation();out=folder/('run-'+stamp());out.mkdir();report={'passed':False,'groups':{},'negative_checks':[]};t=None
    try:
        need(reserved['boot_id']==m['expected_boot_id'],'Boot changed since accepted baseline')
        need(Path('/sys/class/fpga_manager/fpga0/state').read_text().strip()=='operating','FPGA not operating')
        need(Path('/sys/module/linux_transport/srcversion').read_text().strip()==m['module_srcversion'] and sha(m['module_path'])==m['module_sha256'],'Loaded driver identity drift')
        t=L.Transport();st=t.reg(12);need(not st&0x316 and (not st&128 or st&1),'Prior run active/erroring')
        hw={'id':t.reg(0),'build_id':t.reg(72),'cfg_hash':t.reg(156),'caps':t.reg(64),'clock_hz':t.meta(1),'streaming':t.meta(9),
            'hp_widths':[t.meta(k) for k in (2,3,5,6)],'module_srcversion':m['module_srcversion'],
            'PS_clock':clock_info('monotonic'),
            'environment':{'kernel':platform.release(),'python':platform.python_version(),'numpy':np.__version__,'Linux_boot_id':reserved['boot_id']}}
        need(hw['id']==0x4f545055 and hw['build_id']==0xb183d201 and hw['cfg_hash']==3374276054 and hw['caps']==0xe7060a73 and
             hw['clock_hz']==99990000 and hw['streaming']==1 and hw['hp_widths']==[0]*4,'Hardware mismatch')
        report.update(hardware=hw,reservation=reserved)
        E.stop(t)
        with socket.socket() as server:
            server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);server.bind((E.BOARD,PORT));server.listen(1);server.settimeout(900)
            save(folder/'ready.json',{'ready':True,'run':out.name,'port':PORT});print('READY '+str(out),flush=True)
            conn,peer=server.accept();need(peer[0]==E.PC,'Unexpected peer')
            with conn:
                conn.settimeout(10);conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                for group in GROUPS:
                    dest=out/group;dest.mkdir();rows=[]
                    for idx,c in enumerate(m['groups'][group]):
                        for attempt in range(2):
                            before,_=E.begin(t,folder,m,c,reserved['boot_id'],True)
                            deadline=time.monotonic()+3
                            while E.read(t,40,E.MB)!=struct.pack('<10I',*E.words(m,c)):
                                need(time.monotonic()<deadline,'Mailbox timeout');time.sleep(.0001)
                            need(not t.reg(12)&1 and E.read(t,4,c['flag'])==bytes(4),'WAITW not blocked')
                            request_at=time.monotonic_ns();identity=net_identity(E,m,c,group,attempt)
                            a=time.monotonic_ns();E.frame(conn,dict(identity,type='REQUEST'));b=time.monotonic_ns()
                            h=E.header(conn);d=time.monotonic_ns();need(h.get('type')=='SLOT' and E.matches(h,identity),'Bad payload header')
                            packet=receive_payload(conn,c,group,lambda data,offset:E.write(t,data,E.SLOT+offset),E.recv_exact)
                            trailer_start=time.monotonic_ns();trailer=E.header(conn);trailer_end=time.monotonic_ns()
                            need(trailer.get('type')=='SENT' and E.matches(trailer,identity),'Bad sender timing trailer')
                            if not packet['valid']:
                                flag=E.read(t,4,c['flag']);ack=E.read(t,4,E.MB+64)
                                need(flag==ack==bytes(4) and not t.reg(12)&1,'Bad payload released WAITW')
                                E.stop(t);need(E.read(t,SIZE,E.OUT)==b'\xa5'*SIZE,'Bad payload was consumed');E.guards(t)
                                rejection={'group':group,'request':c['request'],'attempt':attempt,'bytes_staged':packet['bytes_staged'],
                                           'flag_zero':True,'ack_zero':True,'output_poison_unchanged':True,'commit_called':False,'passed':True}
                                report['negative_checks'].append(rejection);save(out/'partial.json',report)
                                E.frame(conn,dict(identity,type='REJECTED',not_published=True));continue
                            commit_start=time.monotonic_ns();publish(packet['valid'],lambda:E.ioctl(t,E.COMMIT,m,c));committed=time.monotonic_ns()
                            deadline=time.monotonic()+5
                            while E.read(t,4,E.MB+64)!=struct.pack('<I',c['generation']):
                                need(time.monotonic()<deadline,'Wake timeout');time.sleep(.0001)
                            acked=time.monotonic_ns();run=E.complete(t,before,reserved['boot_id'])
                            output=E.read(t,SIZE,E.OUT);verify_start=time.monotonic_ns()
                            need(hashlib.sha256(output).hexdigest()==c['golden_sha256'] and run['icount']==c['icount'],'PL/ISA mismatch');E.guards(t)
                            (dest/f'output-{idx}.bin').write_bytes(output)
                            row={'group':group,'request':c['request'],'warmup':c['warmup'],'interval':c['interval'],'flag':c['flag'],
                                'refill_ms':(committed-request_at)/1e6,'request_send_ms':(b-a)/1e6,'header_wait_ms':(d-b)/1e6,
                                'network_service_ms':(packet['last_receive_ns']-a)/1e6,'trailer_ms':(trailer_end-trailer_start)/1e6,
                                'commit_ms':(committed-commit_start)/1e6,'wake_ack_upper_ms':(acked-commit_start)/1e6,
                                'pc_response_ms':trailer['pc_response_ms'],'pc_sendall_ms':trailer['pc_sendall_ms'],
                                'postrun_verification_ms':(time.monotonic_ns()-verify_start)/1e6,'bitwise_equal':True,'output_sha256':hashlib.sha256(output).hexdigest(),
                                'pl_run':run,**packet['timing']}
                            additive=sum(row[k] for k in ('request_send_ms','header_wait_ms','recv_wait_ms','checksum_ms','ddr_write_ms','trailer_ms','commit_ms'))
                            row['control_python_residual_ms']=row['refill_ms']-additive
                            need(row['control_python_residual_ms']>=-0.001,'Timing stages overlap unexpectedly')
                            save(dest/f'chunk-trace-{idx}.json',{'group':group,'request':c['request'],'trace':packet['trace'],'origin':'PS payload receive start','nanoseconds':True})
                            rows.append(row);E.stop(t)
                            E.frame(conn,dict(identity,type='RESULT',passed=True,output_sha256=c['golden_sha256'],refill_ms=row['refill_ms']))
                            next_frame=E.header(conn);need(next_frame.get('type')=='NEXT' and E.matches(next_frame,identity),'NEXT mismatch')
                            break
                        else:raise RuntimeError('Payload failed twice')
                        report['groups'][group]={'records':rows};save(out/'partial.json',report)
                    result=doc_report(m,group,rows,hw,reserved);save(dest/'report.json',result)
                    command([sys.executable,folder/'observability_report.py',dest/'report.json','--output',dest/'validation'])
                E.stop(t);need(t.meta(7)&0xffff0303==0x4d320003,'Final bridge not drained')
                E.frame(conn,{'type':'FINISHED','passed':True})
        report['passed']=True
    except Exception as exc:
        report['error']=f'{type(exc).__name__}: {exc}';print('FAILED:',report['error'],flush=True)
    finally:
        if t is not None:t.close()
        report['boot_id_after']=Path('/proc/sys/kernel/random/boot_id').read_text().strip();save(out/'report.json',report)
    print(json.dumps({'passed':report['passed'],'report':str(out/'report.json')}),flush=True);return 0 if report['passed'] else 1


def client(staging):
    E=E_local();m=json.loads((staging/'payload/manifest.json').read_text());out=staging/('client-'+stamp());out.mkdir();rows=[]
    cache={c['data']:(staging/'data'/c['data']).read_bytes() for c in m['groups']['baseline']}
    for c in m['groups']['baseline']:
        body=cache[c['data']];need(hashlib.sha256(body).hexdigest()==c['sha256'] and zlib.crc32(body)&0xffffffff==c['crc32'],'PC payload drift')
    # Start this approved client BEFORE asking the user to start the root server.
    deadline=time.monotonic()+1200;conn=None;print('PC_WAITING_FOR_SERVER',flush=True)
    while time.monotonic()<deadline:
        try:conn=socket.create_connection((E.BOARD,PORT),timeout=2);break
        except (ConnectionRefusedError,socket.timeout):time.sleep(2)
    need(conn is not None,'No server within 20 minutes')
    with conn:
        conn.settimeout(20);conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        for group in GROUPS:
            for idx,c in enumerate(m['groups'][group]):
                for attempt in range(2):
                    h=E.header(conn);seen=pc_now();expected=net_identity(E,m,c,group,attempt)
                    need(h.get('type')=='REQUEST' and E.matches(h,expected),'Request mismatch')
                    body=cache[c['data']]
                    if idx==0 and attempt==0:
                        bad=bytearray(body);bad[SIZE//2]^=1;body=bad
                    a=pc_now();E.frame(conn,dict(expected,type='SLOT'));conn.sendall(body);b=pc_now()
                    E.frame(conn,dict(expected,type='SENT',pc_response_ms=(a-seen)/1e6,pc_sendall_ms=(b-a)/1e6))
                    result=E.header(conn)
                    if idx==0 and attempt==0:
                        need(result.get('type')=='REJECTED' and result.get('not_published') is True and E.matches(result,expected),'Bad payload not rejected');continue
                    need(result.get('type')=='RESULT' and result['passed'] and result['output_sha256']==c['golden_sha256'] and E.matches(result,expected),'Result mismatch')
                    rows.append({'group':group,'request':c['request'],'warmup':c['warmup'],'pc_response_ms':(a-seen)/1e6,'pc_sendall_ms':(b-a)/1e6,'pc_request_to_result_ms':(pc_now()-seen)/1e6})
                    E.frame(conn,dict(expected,type='NEXT'));break
                else:raise RuntimeError('Valid retry failed')
        need(E.header(conn)=={'type':'FINISHED','passed':True},'Final board validation failed')
    save(out/'report.json',{'passed':True,'evidence':'PC client local-clock diagnostics','clock':clock_info('perf_counter'),'records':rows});print(json.dumps({'passed':True,'report':str(out/'report.json')}));return 0


def budget(refill_ms):
    """Explicit illustrative reservations, not a verified complete model placement."""
    mib=1<<20;ddr=1<<30;context=512;kv=10480*context;state=30*32*128*128*4;conv=30*3*8192*4
    head=248320*2048;shared=40*SIZE;workspace=64*mib
    # Shape-based dense-projection lower bound, excluding scales and alignments.
    # DeltaNet: QKV8192 + z4096 + a/b64, out4096. Attention: gated Q8192 + KV1024, out4096.
    dense_params=30*(2048*(8192+4096+64)+4096*2048)+10*(2048*(8192+1024)+4096*2048)
    dense_fp4_raw_bytes=dense_params//2
    cases=[]
    for other_mib in (128,640):
      for name,h in [('head_resident_INT8',head),('head_streamed_not_resident',0)]:
        other=other_mib*mib;fixed=kv+state+conv+shared+workspace+other+h;free=ddr-fixed
        cases.append({'name':name+f'_other{other_mib}MiB','head_raw_bytes':h,'KV_bytes':kv,'DeltaNet_state_bytes':state,'convolution_state_bytes':conv,
            'shared_expert_reservation_bytes':shared,'workspace_assumption_bytes':workspace,'other_weights_unverified_reserve_bytes':other,
            'fixed_bytes':fixed,'fixed_overflow_bytes':max(0,-free),'available_slot_bytes':max(0,free),'slots':max(0,free)//SIZE,'fits_40_layers_times_8_slots':free>=320*SIZE,
            'other_residency_note':'128MiB assumes substantial additional non-expert weight streaming; 640MiB is a sizing scenario informed by the dense FP4 raw lower bound, not a verified packing.',
            'head_streaming_note':None if h else 'Does not eliminate LM Head work; streamed head transfer/compute is excluded from this expert-only model.'})
    expert_bytes=40*8*SIZE;ddr_floor_ms=expert_bytes/1.72e9*1000
    sensitivity=[]
    for hit in (0,.5,.8,.9,.95,.99):
        misses=320*(1-hit);values={k:misses*v for k,v in refill_ms.items()}
        sensitivity.append({'hit_rate':hit,'expected_misses_per_token':misses,'expected_refill_bytes':expert_bytes*(1-hit),
            'serial_refill_ms':values,'expert_read_floor_ms':ddr_floor_ms,
            'illustrative_serial_sum_ms':{k:v+ddr_floor_ms for k,v in values.items()},
            'ideal_overlap_lower_bound_ms':{k:max(v,ddr_floor_ms) for k,v in values.items()}})
    return {'kind':'estimate-not-35B-inference','slot_bytes':SIZE,'layers':40,'top_k':8,'experts_per_layer':256,
        'context':context,'raw_slot_only_upper_bound':ddr//SIZE,'reservations':cases,'sensitivity':sensitivity,
        'dense_projection_params_shape_estimate':dense_params,'dense_projection_fp4_raw_bytes_estimate':dense_fp4_raw_bytes,
        'expert_read_bytes_per_token':expert_bytes,'DDR_assumed_effective_Bps':1.72e9,'gigabit_payload_ideal_Bps':125e6,
        'single_slot_wire_lower_bound_ms':SIZE/125e6*1000,
        'limits':['Other weights reserve is a scenario assumption, NOT an exact pack manifest; head scale/alignment bytes are not fully accounted.',
                  'Embedding lookup assumed supplied from PC; 485MiB table is not resident.',
                  'Hit rates are assumptions independent of slot count; no routing trace or cache-hit measurement.',
                  'Expert reads assumed one full slot per selected expert, excluding shared-expert and all other model traffic/compute.',
                  'Measured serialized refill includes PS DDR write; adding expert-read floor is illustrative, not an independent hardware-stage decomposition.',
                  'Ideal overlap requires future multi-slot prefetch; this single-slot test does not implement that overlap.']}


def collect(staging):
    E=E_local();s=json.loads((staging/'staging.json').read_text());m=json.loads((staging/'payload/manifest.json').read_text());remote=s['remote']
    need(remote.startswith('/home/ubuntu/opentpu-expert-opt/') and remote.rsplit('/',1)[1].isalnum(),'Bad remote path')
    name='evidence-'+stamp();E.ssh('cd '+remote+' && tar cf '+name+'.tar run-* manifest.json')
    out=staging/name;out.mkdir();E.scp(E.SSH+':'+remote+'/'+name+'.tar',out/'evidence.tar')
    with tarfile.open(out/'evidence.tar') as t:
        for x in t.getmembers():need(not Path(x.name).is_absolute() and '..' not in Path(x.name).parts and (x.isfile() or x.isdir()),'Unsafe archive')
        t.extractall(out/'raw',filter='data')
    need(sha(out/'raw/manifest.json')==s['manifest_sha256'],'Manifest drift');runs=list((out/'raw').glob('run-*/report.json'));need(len(runs)==1,'One attempt required')
    root=runs[0].parent;batch=json.loads(runs[0].read_text());need(batch['passed'] and batch['boot_id_after']==m['expected_boot_id'],'Board failed or rebooted')
    need(len(batch['negative_checks'])==len(GROUPS) and all(x['passed'] and not x['commit_called'] for x in batch['negative_checks']),'Missing negative tests')
    docs={};profiles={};tool=ROOT/'tools/observability_report.py';verified=0;comparisons=[]
    stage_keys=('refill_ms','request_send_ms','header_wait_ms','recv_wait_ms','checksum_ms','ddr_write_ms','trailer_ms','commit_ms','control_python_residual_ms','wake_ack_upper_ms','network_service_ms','pc_response_ms','pc_sendall_ms')
    for group in GROUPS:
        path=root/group/'report.json';r=json.loads(path.read_text());need(r['passed'] and len(r['records'])==22,'Incomplete group');docs[group]=r
        for idx,c in enumerate(m['groups'][group]):
            body=(root/group/f'output-{idx}.bin').read_bytes();golden=(staging/'data'/c['data']).read_bytes()
            need(body==golden and hashlib.sha256(body).hexdigest()==c['golden_sha256'],'Independent bit mismatch');verified+=len(body)
        command([sys.executable,tool,path,'--output',out/('formal-'+group)])
        measured=[x for x in r['records'] if not x['warmup']]
        profiles[group]={'n':len(measured),'timing_ms':{k:stats([x[k] for x in measured]) for k in stage_keys},
            'effective_refill_MBps':SIZE*len(measured)/sum(x['refill_ms'] for x in measured)/1000,
            'counter_totals':{k:sum(x['pl_run']['counters']['after']['values'][k]-x['pl_run']['counters']['before']['values'][k] for x in measured)
                              for k in measured[0]['pl_run']['counters']['after']['values']}}
    def compare(name,left,right):
        command([sys.executable,tool,left,right,'--vary','implementation_id','--vary','transport','--output',out/name]);comparisons.append({'name':name,'exit_code':0,'report':str(out/name/'report.json')})
    for g in GROUPS[1:]:compare('compare-overall-'+g,root/'baseline/report.json',root/g/'report.json')
    # Match the very same 10 slot IDs where baseline used 1000 cycles.
    ids={x['request'] for x in docs['baseline']['records'] if not x['warmup'] and x['interval']==1000};paired={}
    for g in GROUPS:
        d=copy.deepcopy(docs[g]);keep=[x for x in d['records'] if x['request'] in ids];d['records']=keep
        d['samples']=[x for x in d['samples'] if int(x['request_id']) in ids]
        d['provenance']['derived_selection']={'source_sha256':sha(root/g/'report.json'),'request_ids':sorted(ids),'reason':'baseline and candidates all actually use interval=1000'}
        path=out/('paired-'+g+'.json');save(path,d);paired[g]={'path':path,'mean_ms':statistics.mean(x['refill_ms'] for x in keep),'n':len(keep)}
    compare('compare-paired-sha',paired['baseline']['path'],paired['pipeline_sha']['path'])
    compare('compare-paired-crc',paired['pipeline_sha']['path'],paired['pipeline_crc32']['path'])
    poll={}
    for interval in (64,1000):
        rows=[r for r in docs['baseline']['records'] if not r['warmup'] and r['interval']==interval]
        reads=[(r['pl_run']['counters']['after']['values']['DRAM_RD']-r['pl_run']['counters']['before']['values']['DRAM_RD'])*64 for r in rows]
        poll[str(interval)]={'n':len(rows),'refill_ms':stats([r['refill_ms'] for r in rows]),'DRAM_RD_bytes':stats(reads)}
    poll['extra_bytes_mean_64_minus_1000']=poll['64']['DRAM_RD_bytes']['mean']-poll['1000']['DRAM_RD_bytes']['mean']
    estimates=budget({g:profiles[g]['timing_ms']['refill_ms']['mean'] for g in GROUPS});save(out/'moe-budget.json',estimates)
    A=helper('audit',ROOT/'rtl/vivado2018_adapter.py');need(A.manifest()==m['upstream_sha256'],'Upstream drift')
    result={'passed':True,'evidence':'board','profiles':profiles,'poll_comparison':poll,'comparisons':comparisons,
        'paired_interval_1000':{g:{'n':v['n'],'mean_ms':v['mean_ms']} for g,v in paired.items()},
        'paired_overlap_speedup':paired['baseline']['mean_ms']/paired['pipeline_sha']['mean_ms'],
        'paired_checksum_speedup':paired['pipeline_sha']['mean_ms']/paired['pipeline_crc32']['mean_ms'],
        'verified_bytes':verified,'negative_checks':batch['negative_checks'],'upstream_unchanged':True,
        'bitstream_sha256':m['bit_sha256'],'module_sha256':m['module_sha256'],'boot_id':batch['boot_id_after'],
        'source_sha256':m['source_sha256'],'budget_report':str(out/'moe-budget.json')}
    save(out/'report.json',result);print(json.dumps({'passed':True,'report':str(out/'report.json')}));return 0


def main():
    p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--prepare',action='store_true');g.add_argument('--check',type=Path);g.add_argument('--serve',type=Path);g.add_argument('--client',type=Path);g.add_argument('--collect',type=Path)
    a=p.parse_args()
    if a.prepare:return prepare()
    if a.check:check(a.check.resolve());print('Assets checked; no hardware access');return 0
    if a.serve:return serve(a.serve.resolve())
    if a.client:return client(a.client.resolve())
    return collect(a.collect.resolve())


if __name__=='__main__':raise SystemExit(main())
