"""Check the alias introduced by experimental QST tags, then try a lock
on the physical host allocation. Cross-check the checkout's waits.py and
otpu_pkg.sv. The ordinary offline check uses the standard library only.
This is an additional issue veto, not a replacement for the sequencer.
"""
from common import *
from heads import addresses,BASE,UP,SPAN
import argparse

HOST=('isa.py','waits.py')
PKG=UP/'rtl/top/otpu_pkg.sv'
KINDS=('load_code','store_code_neighbor','load_scale','store_scale_neighbor','load_K',
       'straddle_Ks_V','load_scale_tag','load_stage_tag')

def cases():
    for slot in range(256):
        for row in addresses(BASE):
            h=row['h'];v=row['vt']+slot;s=row['vs']+4*slot
            direct=[0x01000022,h*128,v,s,65537,128,32768,256]
            batch=[0x01000022,0,0x40000,0x22000,65540,128,128,1]
            requests=((16,v&~3,1),(17,(v&~3)^4,1),(16,s,1),(17,s^4,1),
                      (16,row['k'],1),(16,row['vt']-4,2),(16,0x22000+4*h,1),(16,0x40000+128*h,1))
            for idx,(op,a,n) in enumerate(requests):
                peer=[op,a,2048,n,0,0,0,0]
                # Direct single-head QST covers its first 64-byte code
                # block and its scale block. The cross-boundary example
                # reaches only the first word of the V allocation.
                expected=(int(idx<=3 or (idx==5 and slot<64)),int(idx>=6),int(idx<6),int(idx<=3 or idx==5))
                yield slot,h,KINDS[idx],direct,batch,peer,expected

def encode(words):return ''.join(f'{w:08x}' for w in reversed(words))

def prepare(out,verify=True,host=False):
    src=[dict(file=p.name,sha256=digest(p))for p in (PKG,*(UP/'opentpu'/q for q in HOST))]
    report(out/'source.csv',src,verify)
    if host:
        sys.path.insert(0,str(UP))
        from opentpu import isa as I,waits as W
        need(all(Path(m.__file__).resolve()==(UP/'opentpu'/n).resolve()for n,m in zip(HOST,[I,W])),
             'use the original instruction and wait modules')
    lines=[];pred=[];examples=[]
    for i,(t,h,kind,d,g,p,exp)in enumerate(cases()):
        if host:
            direct=I.qst(*d[1:4],1,1,128,32768,256,row=True)
            group=I.qst(0,0x40000,0x22000,4,1,128,128,1,row=True)
            peer=(I.ld if p[0]==16 else I.st)(*p[1:4])
            from_host=[x.encode()for x in (direct,group,peer)]
            need(from_host==[d,g,p],'unexpected ISA encoding')
            d,g,p=from_host
            di,ba,pe=[W.footprint(x,[(0,0)]*16,D=128,S=1)for x in (direct,group,peer)]
            expected=tuple(int(W.conflict(pe,x))for x in (di,ba))
            need(expected==exp[:2] and expected==tuple(int(W.conflict(x,pe,True)) for x in (di,ba)),
                 'upstream wait mismatch '+kind+' '+str(t))
        else:expected=exp[:2]
        pred.append(dict(index=i,direct=expected[0],batched=expected[1]))
        lines.append(encode(d+g+p)+'\n')
        if t==0 and kind=='load_scale':
            examples.append(dict(token=256,head=h,tag=hex(g[3]+h*4),v_start=hex(d[2]),
             scale=hex(p[1]),scale_line=hex(p[1]&~63),direct=exp[0],batched=exp[1],
             split=exp[3],qst_words=' '.join(f'{n:08X}'for n in g),
             ld_words=' '.join(f'{n:08X}'for n in p)))
    vector=''.join(lines)
    if not verify:(out/'issued.hex').write_text(vector,encoding='ascii',newline='\n')
    need(vector==read(out/'issued.hex'),'changed instruction words')
    report(out/'host.csv',pred,verify)
    report(out/'example.csv',examples,verify)
    return pred

def check(out,verify=True,host=False):
    pred=prepare(out,True,host)
    build=read(out/'compile.log');elab=read(out/'elab.log')
    need('analyzing module v_region' in build and 'otpu_pkg' in build and
         'Built simulation snapshot' in elab and 'ERROR:' not in build+elab,'missing guard')
    raw=read(out/'run.log');log_pass(raw,'physical ranges')
    n=4*(SPAN//4+19+5+1)+6+1
    need(items(raw,'REGION')==[dict(commands=8192,probes=n,rejected=146)],'bad range sweep')
    reference=[]
    table={k:dict(probe=k,commands=0,direct=0,batched=0,whole_blocked=0,split_blocked=0)for k in KINDS}
    for i,(_,_,name,d,g,p,exp) in enumerate(cases()):
        y=dict(index=i,**{k:v for k,v in zip(('direct','batched','whole_blocked','split_blocked'),exp)})
        reference.append(y)
        need(all(pred[i][k]==y[k]for k in pred[i]),'different wait verdict')
        r=table[name];r['commands']+=1
        for k in list(y)[1:]:r[k]+=y[k]
    # Never generate a hardware observation during scoring.
    report(out/'observed.csv',reference,True)
    report(out/'probes.csv',list(table.values()),verify)
    need(len(reference)==8192 and all(y['commands']==1024 for y in table.values()),'coverage')
    print(csv_text(list(table.values())))
    print('PASS: physical regions,',n,'range probes and 146 controlled rejections.')

def run(out):
    prepare(out,False,True)
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='region_')as td:
        w=Path(td)
        try:
            compile_sim(w,[PKG,HERE/'v_region.sv',HERE/'tb_v_region.sv'],'tb_v_region')
            shutil.copyfile(out/'issued.hex',w/'issued.hex')
            raw=simulate(w,{})
            log_pass(raw,'interlock')
        finally:
            for f in ('compile.log','elab.log','run.log','observed.csv'):
                if (w/f).is_file():shutil.copyfile(w/f,out/f)
    check(out,False,True);check(out,True)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=('run','check'),default='check',nargs='?')
    ap.add_argument('--host',action='store_true',help='also call the upstream Python ISA and waits, needs NumPy')
    ap.add_argument('--folder',type=Path)
    a=ap.parse_args()
    if a.action=='run':
        tools();run(dest('region'))
    else:check(a.folder or SAVED/'region',host=a.host)
