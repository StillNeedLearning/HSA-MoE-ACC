"""Two actual QST updates and one byte-forwarding exercise in Vivado."""
from common import *
from qst import QUANT,parse_qst
from session import Case,sources
from wavecheck import events
import argparse,subprocess,vectors,hashlib
import bus_stats
DEMO=Case('watch',v=6,n=2)
SIGNALS=dict(clk=1,t=32,slot=32,q_active=1,q_done=1,q_private_idle=1,q_fill=1,filled=1,
             dirty=1,dirty_mask=16,wr_idle=1,read_on=1,ddr0=8,ddr1=8,merge_hit=1,merged0=8,merged1=8,
             deliver_hit=1,to_mxu0=8,to_mxu1=8,flush=1,draining=1,wcmask=16,pending_w=32,write_acks=32,verify_on=1)

def config():
    s=['<?xml version="1.0" encoding="UTF-8"?>','<wave_config>','<wave_state/>',
       '<db_ref_list><db_ref path="stream.wdb" id="1"><top_modules>',
       '<top_module name="tb_stream"/><top_module name="otpu_pkg"/><top_module name="otpu_fp"/>',
       '</top_modules></db_ref></db_ref_list>','<zoom_setting/>','<column_width_setting/>',
       f'<WVObjectSize size="{len(SIGNALS)}"/>']
    for name,width in SIGNALS.items():
        kind='array' if width>1 else 'logic'
        label=name+(f'[{width-1}:0]' if width>1 else '')
        s.append(f'<wvobject fp_name="/tb_stream/{name}" type="{kind}">')
        for k in ('ElementShortName','ObjectShortName'):
            s.append(f'<obj_property name="{k}">{label}</obj_property>')
        if width>1 and name not in ('dirty_mask','wcmask'): s.append('<obj_property name="Radix">UNSIGNEDDECRADIX</obj_property>')
        s.append('</wvobject>')
    return '\n'.join(s+['</wave_config>',''])

def markers(path):
    old={}
    result=[]
    qdone=0
    for ns,s in events(path):
        if s.get('q_done') and not old.get('q_done'): qdone+=1
        for pin,tag in (('merge_hit','merge'),('deliver_hit','fifo'),('draining','start_flush'),('wr_idle','end_flush')):
            if not s.get(pin) or old.get(pin) or s.get('t') not in (256,257): continue
            if tag=='end_flush' and not old.get('draining'): continue
            result.append(dict(ns=ns,t=s['t'],event=tag,mask=s['dirty_mask'],idle=s['wr_idle'],
                         ddr0=s['ddr0'],ddr1=s['ddr1'],merged0=s['merged0'],merged1=s['merged1'],
                         mxu0=s['to_mxu0'] if tag=='fifo' else '',mxu1=s['to_mxu1'] if tag=='fifo' else '',
                         ack=s['write_acks']))
        old=s
    need(qdone==8,'missing QST completion')
    need([r['event'] for r in result]==['merge','fifo','merge','fifo','start_flush','end_flush'],'wrong markers')
    for i,r in enumerate(result):
        need(r['t']==(256 if i<2 else 257) and r['idle']==int(i==5),'premature idle')
        if i<5:
            need((r['ddr0'],r['ddr1'])==(8,69) and r['mask']==(1 if i<2 else 3),'DDR or mask changed early')
            expect=(74,69) if i<2 else (74,7)
            need((r['merged0'],r['merged1'])==expect,'bad merged bytes')
            if r['event']=='fifo':need((r['mxu0'],r['mxu1'])==expect,'bad delivery')
        else: need((r['ddr0'],r['ddr1'],r['mask'],r['ack'])==(74,7,0,512),'incomplete writeback')
    return result

def check(out,verify=True):
    rows=parse_qst(out,DEMO)
    need([x['total'] for x in rows]==[10876,11812],'demo time changed')
    need(read(out/'combine.wcfg')==config(),'stale config')
    need('COMBINER_WAVE_OK' in read(out/'reopen.log'),'wave database not re-opened')
    values=markers(out/'combine.vcd')
    bus_stats.check(out,verify)
    report(out/'markers.csv',values,verify)
    print(csv_text(values))

def identity():
    files=sources()+[HERE/n for n in ('wave.py','observe.svh','qfront.svh','capture.tcl','reopen.tcl','qst.hex','acts.hex','vectors.py')]+[QUANT,LAB/'data/incoming.hex']
    return hashlib.sha256(''.join(digest(p) for p in files).encode()).hexdigest()

def build(cache):
    w=Path(tempfile.mkdtemp(prefix='wcwave_',dir=cache))
    print('Wave cache:',w,flush=True)
    prefix=w/'source'
    prefix.mkdir()
    top=prefix/'tb_stream.sv'
    code=read(HERE/'tb_stream.sv')
    need(code.count('endmodule')==1,'check observer insertion')
    code=chr(96)+'define WITH_QST\n'+code.replace('endmodule',read(HERE/'observe.svh')+'\nendmodule')
    top.write_text(code,encoding='ascii')
    for f in (HERE/'qfront.svh',HERE/'capture.tcl',HERE/'reopen.tcl',LAB/'data/incoming.hex',HERE/'qst.hex'):
        shutil.copyfile(f,w/f.name)
    compile_sim(w,sources()[:-1]+[QUANT,top],'tb_stream',debug=True)
    vectors.make(w,256,2,4,False)
    (w/'combine.wcfg').write_text(config(),encoding='ascii')
    log=simulate(w,dict(**DEMO.options,probe=0),batch='capture.tcl')
    log_pass(log,'QST wave')
    shutil.copyfile(w/'run.log',w/(DEMO.key+'.log'))
    need((w/'stream.wdb').is_file(),'WDB missing')
    os.environ['KV_BATCH_CHECK']='1'
    try:
        invoke(w,'vivado','-mode batch -notrace -source reopen.tcl -log reopen.log',w/'view.txt',600)
    finally:
        os.environ.pop('KV_BATCH_CHECK',None)
    check(w,False)
    (w/'id.txt').write_text(identity(),encoding='ascii')
    (cache/'last_wcwave.txt').write_text(w.name,encoding='ascii')
    return w

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run','open'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'wave')
    a=p.parse_args()
    if a.action=='check':
        check(a.folder)
        return
    tools()
    cache=get_cache()
    w=None
    link=cache/'last_wcwave.txt'
    if a.action=='open' and link.exists() and re.fullmatch(r'wcwave_[A-Za-z0-9_-]+',read(link)):
        candidate=cache/read(link)
        if all((candidate/f).is_file() for f in ('id.txt','stream.wdb','combine.wcfg','reopen.tcl')) and read(candidate/'id.txt')==identity() and read(candidate/'reopen.tcl')==read(HERE/'reopen.tcl'):
            w=candidate
    if w is None: w=build(cache)
    if a.action=='open':
        (w/'gui.cmd').write_text('@"%KV_BIN%\\vivado.bat" -mode gui -source reopen.tcl\n',encoding='ascii')
        return subprocess.call([os.environ['COMSPEC'],'/d','/c','gui.cmd'],cwd=w)
    out=dest('wave')
    for f in ('compile.log','elab.log','combine.wcfg','combine.vcd','watch_v6.log','reopen.log','markers.csv','axi.csv','bus.csv','latency.csv','channels.csv'):
        shutil.copyfile(w/f,out/f)
    check(out)
if __name__=='__main__': sys.exit(main())
