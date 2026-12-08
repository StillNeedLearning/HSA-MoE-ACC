"""Step8.3c-1 only: stage, install early-boot reservation, then Linux microtests.

PC: --stage. Board root: --install-reservation PAYLOAD or --run PAYLOAD.
Never prompts for passwords, reads SSH key files, invokes sudo, or reboots a board.
"""
import argparse
import array
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import zlib

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BIT_SHA = '99d974297a306b5f3b242d299e82c57ca75c2b8e183662df95044fd7502adebc'
OLD = Path('D:/workspace/moe_lab/output/zcu102-isa-selftest/20261126T153338270005Z')
BUILD = Path('D:/workspace/moe_lab/output/zcu102-d128-system/20261126T132712047334Z')
BASE = Path('D:/workspace/moe_lab/output/zcu102-linux-selftest')
BOOT_ORIGINAL = BASE/'20261126T160951502318Z/boot-original.scr.uimg'
BOOT_ORIGINAL_SHA = '47c23bd70ca49746211ccce54f612ecb0c6ce762d4ec6f37411a17e6076c10d2'
SSH = 'ubuntu@192.168.2.99'
DT = Path('/sys/firmware/devicetree/base')
RESERVED = '/reserved-memory/opentpu@20000000'
NODE = '/opentpu-linux'
COUNTERS = ('UPTIME','RUNNING','MXU_BUSY','MXU_MAC','VPU_BUSY','QNT_BUSY','DMA_BUSY',
            'TMEM_DENY','DRAM_RD','DRAM_WR','DRAM_WAIT','INSTR','MXU_STARVE')


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''): h.update(block)
    return h.hexdigest()


def save(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def stamp():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')


def need(ok, message):
    if not ok: raise RuntimeError(message)


def call(args, cwd=None):
    p = subprocess.run([str(x) for x in args], cwd=cwd, capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=600)
    need(p.returncode == 0, f'Command failed ({p.returncode}): {args[0]}\n{p.stdout[-3000:]}\n{p.stderr[-3000:]}')
    return p.stdout


def verify(folder):
    m = json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    for name, digest in m['files'].items():
        need(Path(name).name == name, 'Invalid manifest filename')
        need(sha(folder/name) == digest, 'Asset/source changed: '+name)
    need(m['files']['zcu102_d128.bit'] == BIT_SHA, 'Wrong accepted bitstream')
    return m


def stage():
    """Copy only non-secret fixed assets, using the preconfigured OpenSSH client."""
    sys.path.insert(0, str(HERE)); import board_bringup as B
    root = HERE.parents[1]
    before = B.manifest()
    out = BASE/stamp(); out.mkdir(parents=True, exist_ok=False)
    need(root not in out.resolve().parents and str(out).isascii(), 'External ASCII output required')
    payload = out/'payload'; payload.mkdir()
    old = json.loads((OLD/'prepared.json').read_text(encoding='utf-8'))
    for c in old['cases']:
        for kind in ('input','golden'):
            file = OLD/(c['name']+'-'+kind+'.bin')
            need(sha(file) == c[kind+'_sha256'], 'Golden asset changed')
            shutil.copyfile(file, payload/file.name)
    shutil.copyfile(OLD/'cases.json', payload/'cases.json')
    need(sha(BUILD/'zcu102_d128.bit') == BIT_SHA, 'Bitstream changed')
    for name in ('linux_transport.c','linux_selftest.py','linux-bringup.md'):
        shutil.copyfile(HERE/name, payload/name)
    shutil.copyfile(BUILD/'zcu102_d128.bit', payload/'zcu102_d128.bit')
    shutil.copyfile(root/'tools/observability_report.py', payload/'observability_report.py')
    (payload/'Makefile').write_text('obj-m += linux_transport.o\nall:\n\t$(MAKE) -C /lib/modules/$(shell uname -r)/build M=$(CURDIR) modules\n', encoding='ascii')
    (payload/'bitstream.bif').write_text('all: { zcu102_d128.bit }\n', encoding='ascii')
    need(sha(BOOT_ORIGINAL)==BOOT_ORIGINAL_SHA, 'Original SD script backup changed')
    shutil.copyfile(BOOT_ORIGINAL,payload/'boot-original.scr.uimg')
    try:
        git = subprocess.check_output(['git','rev-parse','HEAD'], cwd=root, stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError): git = None
    manifest = {'kind': 'zcu102-linux-c1-assets-v1', 'git_head': git,
        'upstream_sha256': before, 'cases': old['cases'],
        'files': {p.name: sha(p) for p in sorted(payload.iterdir()) if p.is_file()},
        'note': 'No SSH keys, passwords, model weights, or user configuration copied.'}
    save(payload/'manifest.json', manifest)
    archive = out/'payload.tar'
    with tarfile.open(archive,'w') as t:
        for p in sorted(payload.iterdir()): t.add(p, arcname=p.name)
    remote = '/home/ubuntu/opentpu-linux/'+out.name
    q = shlex.quote(remote)
    save(out/'report.json',{'passed':False,'evidence':'preparation-not-board','status':'transferring-and-compiling','remote_payload':remote})
    try:
        call(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10',SSH,'mkdir -p '+q])
        call(['scp','-o','BatchMode=yes','-o','ConnectTimeout=10',str(archive),SSH+':'+remote+'/payload.tar'])
        output = call(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10',SSH,
            'cd '+q+' && tar xf payload.tar && python3 linux_selftest.py --check-assets . && make -j2 && bootgen -image bitstream.bif -arch zynqmp -process_bitstream bin -w on'])
    except Exception as exc:
        save(out/'report.json',{'passed':False,'evidence':'preparation-not-board','error':str(exc),
            'remote_payload':remote,'upstream_unchanged':B.manifest()==before,'PL_started':False})
        raise
    (out/'compile.log').write_text(output, encoding='utf-8')
    need(B.manifest() == before, 'Upstream changed')
    result = {'passed': True, 'evidence': 'preparation-not-board', 'remote_payload': remote,
              'upstream_unchanged': True, 'manifest_sha256': sha(payload/'manifest.json'),
              'next_operator_command': 'sudo python3 '+remote+'/linux_selftest.py --install-reservation '+remote}
    save(out/'report.json', result)
    print(json.dumps(result, ensure_ascii=False))


def root_required():
    need(platform.system() == 'Linux' and os.geteuid() == 0, 'Run on ZCU102 with sudo in your own terminal; do not send passwords')


def prop(folder, node, name):
    return (folder/node.lstrip('/')/name).read_bytes()


def put(dtb, node, name, values=None, kind='x'):
    args = ['fdtput','-t',kind,dtb,node,name]
    call(args + ([] if values is None else list(map(str, values))))


def script_text(image):
    """Validate both legacy CRCs AND the single-component script envelope."""
    need(len(image)>=72 and struct.unpack_from('>I',image)[0]==0x27051956, 'Not a legacy script')
    header=bytearray(image[:64]);expected=struct.unpack_from('>I',header,4)[0];header[4:8]=b'\0'*4
    need(zlib.crc32(header)&0xffffffff==expected, 'Bad script header CRC')
    size=struct.unpack_from('>I',image,12)[0];payload=image[64:]
    need(len(payload)==size and zlib.crc32(payload)&0xffffffff==struct.unpack_from('>I',image,24)[0], 'Bad script data length/CRC')
    need(image[30]==6 and image[31]==0, 'Expected an uncompressed script')
    length,end=struct.unpack_from('>II',payload)
    need(end==0 and length+8==len(payload), 'Expected one script component')
    text=payload[8:]
    need(text.startswith(b'# This is a boot script') and all(c in (9,10,13) or 32<=c<127 for c in text),
         'Script has a binary/nested component header; refusing to install')
    return text.decode('ascii')


def reserved_boot_script(original):
    text=script_text(original)
    anchor='# zcu102, zcu111\n\t\t\tcma="1000M"'
    need(text.count(anchor)==1,'Unrecognized CMA default branch')
    body=text.replace(anchor,anchor.replace('1000M','256M')).encode('ascii')
    payload=struct.pack('>II',len(body),0)+body
    header=bytearray(original[:64])  # Preserve OS/ARM64/type/compression/load/entry exactly.
    struct.pack_into('>I',header,12,len(payload))
    struct.pack_into('>I',header,24,zlib.crc32(payload)&0xffffffff)
    header[4:8]=b'\0'*4
    struct.pack_into('>I',header,4,zlib.crc32(header)&0xffffffff)
    result=bytes(header)+payload
    need(script_text(result).encode('ascii')==body and result[28:32]==original[28:32], 'Rebuilt script validation failed')
    return result


def repair_boot(folder):
    root_required();verify(folder)
    original=(folder/'boot-original.scr.uimg').read_bytes()
    need(hashlib.sha256(original).hexdigest()==BOOT_ORIGINAL_SHA,'Wrong original script backup')
    out=folder/('repair-'+stamp());out.mkdir()
    target=Path('/boot/firmware/boot.scr.uimg')
    shutil.copyfile(target,out/'boot-before-repair.scr.uimg')
    fixed=reserved_boot_script(original)
    (out/'boot-fixed.scr.uimg').write_bytes(fixed)
    target.write_bytes(fixed);os.sync()
    need(target.read_bytes()==fixed,'Repaired SD script readback mismatch')
    script_text(target.read_bytes())
    save(out/'report.json',{'passed':True,'scope':'repair legacy script envelope only; no PL access',
        'original_sha256':BOOT_ORIGINAL_SHA,'fixed_sha256':sha(target),'architecture_byte':fixed[29],
        'script_length':len(script_text(fixed)),'previous_sha256':sha(out/'boot-before-repair.scr.uimg')})
    print(json.dumps({'passed':True,'report':str(out/'report.json')}))


def install(folder):
    root_required(); verify(folder)
    output = folder/('install-'+stamp()); output.mkdir()
    target = Path('/boot/firmware/user-override.dtb')
    need(not target.exists(), 'Existing user-override.dtb: refusing to overwrite; review first')
    # Official SD script explicitly chooses this override at 0x70000000, above our reservation.
    script = Path('/boot/firmware/boot.scr.uimg').read_bytes()
    need(b'user-override.dtb' in script and b'dtb_addr=0x70000000' in script, 'Unrecognized SD boot script')
    original = output/'boot-original.dtb'
    original.write_bytes(Path('/sys/firmware/fdt').read_bytes())
    original.chmod(0o600)
    dtb = output/'user-override.dtb'; shutil.copyfile(original,dtb)
    # Strip boot-generated seeds/addresses, do not persist a random seed in a public artifact.
    for key in ('rng-seed','kaslr-seed','linux,initrd-start','linux,initrd-end'):
        subprocess.run(['fdtput','-d',str(dtb),'/chosen',key], capture_output=True)
    need(call(['fdtget','-t','x',dtb,'/','#address-cells']).strip() == '2' and
         call(['fdtget','-t','x',dtb,'/','#size-cells']).strip() == '2', 'Expected 64-bit DT cells')
    listed = call(['fdtget','-l',dtb,'/']).splitlines()
    need('reserved-memory' not in listed and 'opentpu-linux' not in listed, 'Existing reservation/node: review instead of replacing')
    call(['fdtput','-c',dtb,'/reserved-memory'])
    put(dtb,'/reserved-memory','#address-cells',[2]); put(dtb,'/reserved-memory','#size-cells',[2])
    put(dtb,'/reserved-memory','ranges')
    call(['fdtput','-c',dtb,RESERVED])
    put(dtb,RESERVED,'reg',['0','20000000','0','40000000']); put(dtb,RESERVED,'no-map')
    # Select a fresh handle after inspecting the DT, rather than assuming a fixed free value.
    dts = call(['dtc','-I','dtb','-O','dts',dtb])
    handles = [int(x,16) for x in re.findall(r'phandle = <0x([0-9a-fA-F]+)>',dts)]
    handle = max(handles+[0])+1
    put(dtb,RESERVED,'phandle',[f'{handle:x}'])
    call(['fdtput','-c',dtb,NODE])
    put(dtb,NODE,'compatible',['hsa,opentpu-linux-v1'],'s')
    put(dtb,NODE,'memory-region',[f'{handle:x}'])
    clock = call(['fdtget','-t','x',dtb,'/fclk0','clocks']).split()
    need(len(clock)==2 and int(clock[1],16)==71, 'Unexpected PL0 clock binding')
    put(dtb,NODE,'clocks',clock); put(dtb,NODE,'clock-names',['core'],'s')
    gpio_node = call(['fdtget',dtb,'/__symbols__','gpio']).strip()
    gpio_handle = call(['fdtget','-t','x',dtb,gpio_node,'phandle']).strip()
    put(dtb,NODE,'reset-gpios',[gpio_handle,'ad','1'])  # 173=EMIO95, active-low
    call(['dtc','-I','dtb','-O','dtb','-o',output/'checked.dtb',dtb])
    need(call(['fdtget','-t','x',dtb,RESERVED,'reg']).strip() == '0 20000000 0 40000000', 'Reservation encoding mismatch')
    # The old cma=1000M cannot fit in either remaining low-DDR segment after reservation.
    # Change only the ZCU102/111 default branch to 256M, preserving all other boot logic.
    boot_target = Path('/boot/firmware/boot.scr.uimg')
    boot_backup = output/'boot-original.scr.uimg'
    shutil.copyfile(boot_target,boot_backup)
    boot_new = output/'boot-reserved.scr.uimg'
    boot_new.write_bytes(reserved_boot_script(boot_backup.read_bytes()))
    # Last mutations: install the verified override and the backed-up boot-script variant.
    # Kernel, FIT and FSBL are untouched; no PL execution until the following reboot audit.
    shutil.copyfile(dtb,target)
    shutil.copyfile(boot_new,boot_target)
    os.sync()
    need(sha(target)==sha(dtb) and sha(boot_target)==sha(boot_new), 'SD readback hash mismatch')
    report = {'passed': True, 'evidence': 'installed-not-effective-until-reboot',
        'override_sha256': sha(target), 'original_dtb_sha256': sha(original),
        'original_boot_script_sha256': sha(boot_backup), 'boot_script_sha256': sha(boot_target),
        'boot_script_backup': str(boot_backup), 'cma_boot_default': '256M',
        'reserved_base': '0x20000000', 'reserved_size': 1073741824, 'no_map': True,
        'linux_boot_id_before': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
        'rollback': 'Restore boot-original.scr.uimg to /boot/firmware/boot.scr.uimg and remove user-override.dtb, then reboot; FIT/FSBL/kernel untouched',
        'next': 'Reboot only when the operator is ready; no PL LOAD/RUN executed'}
    save(output/'report.json',report)
    print(json.dumps({'passed':True,'report':str(output/'report.json'),'reboot_required':True}))


def reservation():
    root_required()
    need(prop(DT, RESERVED, 'reg') == struct.pack('>4I',0,0x20000000,0,0x40000000), 'Early boot reservation missing/wrong')
    need((DT/RESERVED.lstrip('/')/'no-map').is_file(), 'no-map missing')
    need(not (DT/RESERVED.lstrip('/')/'reusable').exists(), 'Reusable RAM is unsafe')
    iomem = Path('/proc/iomem').read_text()
    ram = []
    for line in iomem.splitlines():
        m=re.match(r'\s*([0-9a-f]+)-([0-9a-f]+) : System RAM$',line)
        if m:
            lo,hi=[int(x,16) for x in m.groups()]; ram.append((lo,hi))
            need(hi < 0x20000000 or lo >= 0x60000000, 'Target still overlaps Linux System RAM')
    need(ram and any(hi>0 for lo,hi in ram), 'Masked/unavailable iomem: cannot validate')
    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    return {'base':536870912,'bytes':1073741824,'no_map':True,'linux_system_ram_excludes_target':True,
            'system_ram_ranges':ram,'boot_id':boot_id,'meminfo':Path('/proc/meminfo').read_text().splitlines()[:3]}


class Transport:
    def __init__(self):
        import fcntl
        self.fcntl=fcntl; self.fd=os.open('/dev/otpu_linux',os.O_RDWR|os.O_SYNC)
    def reg(self,off,value=0,command=0xc0084f01):
        b=array.array('I',[off,value]); self.fcntl.ioctl(self.fd,command,b,True);return int(b[1])
    def write(self,off,value):self.reg(off,value,0x40084f02)
    def meta(self,key):return self.reg(key,command=0xc0084f03)
    def wait(self,mask,wanted):
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            status=self.reg(12)
            need(not status&0x312,'PL status error: '+hex(status))
            if status&mask==wanted:return status
            time.sleep(.0001)
        raise TimeoutError('PL completion timeout')
    def snap(self,boot_id):
        for _ in range(3):
            self.write(80,1);seq=self.reg(80)
            values={name:self.reg(0x100+i*8)|(self.reg(0x104+i*8)<<32) for i,name in enumerate(COUNTERS)}
            if self.reg(80)==seq:return {'reset_id':boot_id,'sequence':seq,'consistent':True,'values':values}
        raise RuntimeError('Inconsistent SNAP')
    def close(self):os.close(self.fd)


def run_board(folder):
    root_required();m=verify(folder)
    out=folder/('run-'+stamp());out.mkdir()
    report={'passed':False,'kind':'linux-c1-incomplete','scope':'No Qwen inference'}
    t=None
    try:
        reserved=reservation();save(out/'reservation.json',reserved)
        need(not Path('/sys/module/linux_transport').exists(),'Existing driver: stop/review ownership before reprogramming')
        need(sha(folder/'zcu102_d128.bit')==BIT_SHA,'Wrong bit')
        binary=folder/'zcu102_d128.bit.bin'
        need(binary.is_file() and binary.stat().st_size>26000000,'Missing bootgen-converted bitstream')
        fw_name='opentpu-c1-'+sha(binary)[:16]+'.bin'
        fw=Path('/lib/firmware')/fw_name
        if fw.exists():need(sha(fw)==sha(binary),'Firmware filename collision')
        else:shutil.copyfile(binary,fw)
        manager=Path('/sys/class/fpga_manager/fpga0')
        (manager/'flags').write_text('0')
        (manager/'firmware').write_text(fw_name)
        need((manager/'state').read_text().strip()=='operating','FPGA Manager did not report operating')
        module=folder/'linux_transport.ko'
        module_hash=sha(module)
        call(['insmod',module])
        need(Path('/dev/otpu_linux').exists(),'Driver probe failed; inspect filtered kernel log')
        t=Transport()
        metadata={'reservation_checked_by_driver':t.meta(0),'nominal_clock_hz':t.meta(1),
            'hp0_read_width_encoding':t.meta(2),'hp0_write_width_encoding':t.meta(3),
            'hpm0_width_encoding':t.meta(4),
            'id':t.reg(0),'regmap':t.reg(60),'core_khz_metadata':t.reg(68),'build_id':t.reg(72),'cfg_hash':t.reg(156)}
        need(metadata['reservation_checked_by_driver']==1 and metadata['hp0_read_width_encoding']==0 and
             metadata['hp0_write_width_encoding']==0 and metadata['hpm0_width_encoding']==0,'Driver safety metadata mismatch')
        need(metadata['id']==0x4f545055 and metadata['regmap']==5 and metadata['cfg_hash']==3374276054 and
             metadata['build_id']==0xb183b001 and metadata['core_khz_metadata']==49995,'Register identity mismatch')
        save(out/'hardware-metadata.json',metadata)
        original=t.reg(56)
        try:
            for pattern in (0xa55a5aa5,0x5aa5a55a,0,0xffffffff):
                t.write(56,pattern);need(t.reg(56)==pattern,'Scratch mismatch')
        finally:t.write(56,original)
        need(t.reg(56)==original,'Scratch restore failed')
        runs=[];comparisons=[]
        for c in m['cases']:
            name=c['name'];image=(folder/(name+'-input.bin')).read_bytes();golden=(folder/(name+'-golden.bin')).read_bytes()
            for repetition in range(2):
                key=f'{name}.{repetition}'
                t.write(8,0);t.wait(8,8)
                need(os.pwrite(t.fd,image,0)==len(image),'Short input write')
                staged=os.pread(t.fd,len(image),0)
                (out/(key+'-staged.bin')).write_bytes(staged)
                need(staged==image,'Input physical readback mismatch')
                t.write(16,12288);t.write(20,c['instructions']);t.write(8,2);t.wait(4,0)
                t.write(8,4)
                before=t.snap(reserved['boot_id'])
                t.write(8,1);t.wait(1,1);status=t.wait(8,8)
                cycles=t.reg(24)|(t.reg(28)<<32);icount=t.reg(32)
                after=t.snap(reserved['boot_id'])
                actual=os.pread(t.fd,len(image),0)
                (out/(key+'-actual.bin')).write_bytes(actual)
                same=actual==golden
                row={'run_id':key,'bitwise_equal_entire_image_and_guards':same,'bytes_compared':len(actual),
                     'actual_sha256':hashlib.sha256(actual).hexdigest(),'icount':icount}
                comparisons.append(row)
                run={'run_id':key,'phase':'prefill','phase_semantics':'Linux ISA microtest, not LLM prefill',
                    'cycles':cycles,'counters':{'regmap':5,'scope':'run_only','dram_beat_bytes':64,'before':before,'after':after},
                    'completion':{'halted':bool(status&1),'wr_idle':bool(status&8),'output_visible':len(actual)==len(image)}}
                runs.append(run);save(out/'partial-runs.json',{'runs':runs,'comparisons':comparisons})
                need(same,'Bitwise mismatch: '+key)
                need(cycles>0 and icount==c['dynamic_instructions'],'Invalid cycles/instruction count')
                need(after['values']['RUNNING']-before['values']['RUNNING']==cycles,'Cycle/SNAP mismatch')
                t.write(8,0);t.wait(8,8)
        nominal=metadata['nominal_clock_hz']
        report={'schema_version':'observability-v1','evidence':'board','passed':True,
            'meaning':'Linux safely reserved no-map DDR; six tiny ISA runs, no Qwen inference',
            'comparisons':comparisons,'reservation':reserved,'hardware_metadata':metadata,
            'condition':{'target':'ZCU102-xczu9eg-ffvb1156-2-e','implementation_id':'d128-linux-uncached-v1',
                'quantization':'int8-mx-and-fp32-vpu','cache_state':'cold','clock_khz':nominal/1000,
                'model':{'id':'no-model-fixed-ISA-microtests','revision':'v1','weights_sha256':hashlib.sha256(json.dumps(m['cases'],sort_keys=True).encode()).hexdigest()},
                'workload':{'prompt':'copy/vadd/int8_mm, two repetitions; no language tokens','prompt_token_ids':[0],
                    'max_new_tokens':1,'batch_size':1,'context_capacity':2,'prefill_chunk':1,'sampling':'greedy'},
                'architecture':{'S':1,'D':128,'MCOLS':2,'ACT_ROWS':2,'physical_ddr':'0x20000000..0x5fffffff','interleave_bytes':64,'CHASH':False},
                'environment':{'kernel':platform.release(),'python':platform.python_version(),'linux_alive':True},
                'transport':{'kind':'root-only-exclusive-kernel-char-device','mapping':'no-map + ioremap Device memory; aligned readl/writel; no cached aliases',
                    'ordering':'input write barrier/readback before LOAD/RUN; HALTED -> WR_IDLE -> uncached output reads'}},
            'provenance':{'source_sha256':{k:v for k,v in m['files'].items() if k.endswith(('.py','.c'))},'bitstream_sha256':BIT_SHA,
                'module_sha256':module_hash,'converted_bitstream_sha256':sha(binary),'git_head':m['git_head'],
                'clock_source':'Linux clk_get_rate nominal rate; CORE_KHZ is build metadata; neither is physical oscillator calibration',
                'counter_caveat':'SNAP window includes Linux scheduling/polling; not peak DDR throughput',
                'contract_placeholders':'model/token/phase fields are required v1 placeholders, not actual language-model data'},
            'samples':[{'request_id':'linux-isa-microtests','session_id':out.name,'status':'ok','warmup':False,'output_tokens':0,
                'timing':{'ttft_ms':None,'prefill_host_ms':None,'decode_step_ms':None,'inter_token_ms':None},
                'pl_runs':runs,'experts':None,'transfers':None}]}
        save(out/'report.json',report)
        call([sys.executable,folder/'observability_report.py',out/'report.json','--output',out/'validation'])
        report['validation_exit_code']=0
    except Exception as exc:
        report.update(passed=False,error=f'{type(exc).__name__}: {exc}')
        print('FAILED:',report['error'],flush=True)
    finally:
        if t is not None:t.close()
        # Keep only relevant kernel diagnostics; no environment, keys or credentials.
        dmesg=subprocess.run(['dmesg'],capture_output=True,text=True)
        filtered=[line for line in dmesg.stdout.splitlines() if re.search(r'otpu_linux|opentpu|reserved mem|fpga_manager|AFI',line,re.I)]
        (out/'kernel-filtered.log').write_text('\n'.join(filtered[-100:])+'\n',encoding='utf-8')
        report['linux_boot_id_after']=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        save(out/'report.json',report)
    print(json.dumps({'passed':report['passed'],'report':str(out/'report.json')}),flush=True)
    return 0 if report['passed'] else 1


def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--stage',action='store_true')
    g.add_argument('--check-assets',type=Path)
    g.add_argument('--install-reservation',type=Path)
    g.add_argument('--repair-boot',type=Path)
    g.add_argument('--run',type=Path)
    args=p.parse_args()
    if args.stage:stage()
    elif args.check_assets:verify(args.check_assets.resolve());print('Asset hashes verified; no hardware access')
    elif args.install_reservation:install(args.install_reservation.resolve())
    elif args.repair_boot:repair_boot(args.repair_boot.resolve())
    else:return run_board(args.run.resolve())
    return 0


if __name__=='__main__':
    raise SystemExit(main())
