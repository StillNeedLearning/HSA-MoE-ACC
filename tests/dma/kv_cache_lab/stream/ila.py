"""Inspect one continuous AXI capture exported as CSV. No hardware connection."""
from common import *
from bus_stats import CHANNELS,FIELDS,OPTIONAL,profile,data_file
import argparse,io

BASES={'HEX':16,'BIN':2,'BINARY':2,'OCT':8,'UNSIGNED':10,'SIGNED':10,'DEC':10,'DECIMAL':10}
META={k:ch for ch,fields in CHANNELS.items() for k in fields}
for ch in CHANNELS:
    for key in OPTIONAL:
        if key.startswith(ch) and key not in META:META[key]=ch

def radix(t):
    return BASES.get(re.sub(r'^RADIX\s*[-:]?\s*','',t.strip().upper()))

def natural(s):
    # Preserve the channel prefix (arvalid and rvalid are distinct).
    return re.sub(r'\[\d+(?::\d+)?\]$','',s.strip().rsplit('/',1)[-1].lower())

def lookup(cols,aliases):
    need(len(cols)==len(set(cols)),'duplicate CSV headers')
    idx={}
    need(all(x in FIELDS+list(OPTIONAL) for x in aliases),'unknown canonical column name')
    for name in FIELDS+list(OPTIONAL):
        if name in aliases:
            hits=[i for i,c in enumerate(cols) if c==aliases[name]]
            need(len(hits)==1,'mapped probe missing: '+name)
        else:
            hits=[i for i,c in enumerate(cols) if natural(c) in (name,name+'_reg') or
                  natural(c).endswith('_'+name)]
        need(len(hits)<=1,'ambiguous '+name+' probe. Select one with --map')
        if hits:idx[name]=hits[0]
    need(len(set(idx.values()))==len(idx),'two signals bound to the same probe')
    required=[k for k in FIELDS if k not in ('outvalid','outready','cycle','token')]
    need(all(k in idx for k in required),'missing signals '+str([k for k in required if k not in idx]))
    for a,b in (('outvalid','outready'),('awid','bid'),('arid','rid')):
        need((a in idx)==(b in idx),'supply both '+a+' and '+b)
    need('outvalid' in idx or 'outdata' not in idx,'outdata needs outvalid and outready')
    return idx

def number(cell,base,key,line):
    text=cell.strip().replace('_','')
    if text.lower().startswith('0x'):base=16
    try:n=int(text,base)
    except ValueError as error:raise ValueError(f'line {line}: invalid {key} {cell!r}') from error
    need(n>=0,f'line {line}: {key} must be unsigned')
    return n

def convert(stream,aliases=None,continuous=False,default_base=None):
    reader=csv.reader(stream)
    cols=next(reader,None)
    need(cols and all(bool(c.strip()) for c in cols),'missing probe names')
    idx=lookup(cols,aliases or {})
    loc={v.strip().lower():i for i,v in enumerate(cols)}
    has_clock='cycle' in idx
    if not has_clock:
        need(continuous and 'sample in buffer' in loc,
             'need a cycle counter or --continuous with Sample in Buffer for a single every-clock capture')
        idx['cycle']=loc['sample in buffer']
    sample=loc.get('sample in window')
    first=next(reader,None)
    need(first and len(first)==len(cols),'no CSV data or inconsistent first row')
    bases=[radix(s) for s in first]
    # A valid hexadecimal bus value can itself spell "DEC". Use the
    # compulsory control columns to identify the metadata row instead.
    has_radix=any(bases[i] is not None for k,i in idx.items() if k.endswith(('valid','ready')))
    if not has_radix:
        need(default_base in (2,10,16),'CSV has no radix row. Choose --base 2, 10 or 16')
        bases=[default_base]*len(cols)
        for k in ('sample in buffer','sample in window'):
            if k in loc:bases[loc[k]]=10
    for i in list(idx.values())+([sample] if sample is not None else []):
        need(bases[i] is not None,'unknown probe radix for '+cols[i])
    rows=[]
    def handle(row,line):
        need(len(row)==len(cols),f'line {line}: wrong number of probes')
        if sample is not None:
            win=number(row[sample],bases[sample],'Sample in Window',line)
            if rows:need(win==previous[0]+1,'capture window reset or sample gap')
            previous[0]=win
        record={}
        for key in ['cycle','token']+[ch+tail for ch in CHANNELS for tail in ('valid','ready')]:
            if key in idx:
                p=idx[key];record[key]=number(row[p],bases[p],key,line)
            else:record[key]=0
        for k,ch in META.items():
            if k not in idx:continue
            p=idx[k]
            # Payload and address values are irrelevant when VALID is low.
            record[k]=number(row[p],bases[p],k,line) if record[ch+'valid'] else 0
        rows.append(record)
    previous=[None]
    if not has_radix:handle(first,2)
    for i,row in enumerate(reader,3):handle(row,i)
    need(rows,'no capture samples')
    return rows,dict(counter='probe' if has_clock else 'sample',token=int('token' in idx),
                     output=int('outvalid' in idx),read_id=int('rid' in idx),write_id=int('bid' in idx),
                     payloads=','.join(k for k in ('rdata','wdata','outdata') if k in idx) or 'none')

def analyze(stream,aliases=None,continuous=False,default_base=None):
    rows,flags=convert(stream,aliases,continuous,default_base)
    channels,timing,total=profile(rows)
    if not flags['output']:channels=[x for x in channels if x['channel']!='out']
    if not flags['token']:total['token_spans']='na'
    return rows,flags,channels,timing,total

def mapping(path):
    if path is None:return {}
    with path.open(encoding='utf-8-sig',newline='') as f:
        rows=csv.DictReader(f)
        need(rows.fieldnames==['signal','probe'],'mapping CSV header must be signal,probe')
        pairs=list(rows)
    m={x['signal']:x['probe'] for x in pairs}
    need(len(m)==len(pairs) and all(m.values()),'duplicate or empty mapping')
    return m

def example(rows,omit=(),optional=()):
    # An illustrative CSV with a radix row and hierarchical signal names,
    # generated from actual XSim samples, never labeled as a board capture.
    f=io.StringIO(newline='')
    w=csv.writer(f,lineterminator='\n')
    keys=[x for x in FIELDS+list(optional) if x not in omit]
    names=['sim/probe_'+k+('[31:0]' if k.endswith('addr') else '') for k in keys]
    w.writerow(['Sample in Buffer','Sample in Window','TRIGGER']+names)
    w.writerow(['Radix - UNSIGNED','UNSIGNED','HEX']+
               ['UNSIGNED' if k in ('cycle','token') else 'HEX' for k in keys])
    for i,row in enumerate(rows):
        w.writerow([i,i,int(i==0)]+[str(row[k]) if k in ('cycle','token') else
             ('X' if k in META and not row[META[k]+'valid'] else format(row[k],'X')) for k in keys])
    return f.getvalue()

def verify(directory,compare=True):
    src=SAVED/'wave/axi.csv'
    base=list(data_file(src))
    expected=profile(base)
    text=example(base)
    p=directory/'simulated_probes.csv'
    if not compare:p.write_text(text,encoding='ascii',newline='\n')
    need(read(p)==text,'changed example CSV')
    rows,flags,ch,timing,total=analyze(io.StringIO(text))
    need((ch,timing,total)==expected and flags['counter']=='probe' and flags['output'] and
         not flags['read_id'] and not flags['write_id'],'radix import mismatch')
    mini=example(base,('cycle','token','outready','outvalid'))
    _,meta,cs,ts,ss=analyze(io.StringIO(mini),continuous=True)
    need(meta['counter']=='sample' and cs==ch[:-1] and ts==timing and ss==dict(total,token_spans='na'),
         'AXI-only coverage')
    # Verify the same profile when import needs explicit disambiguation.
    changed=text.replace('sim/probe_awaddr[31:0]','odd_label',1)
    _,_,ca,ta,sa=analyze(io.StringIO(changed),dict(awaddr='odd_label'))
    need((ca,ta,sa)==expected,'manual probe map')
    # Single-beat write and read with independent IDs. Unaccepted valid
    # transfers must retain their payload until the following clock.
    def beat(i,**kw):
        return dict(dict.fromkeys(FIELDS+list(OPTIONAL),0),cycle=i,**kw)
    aw=dict(awvalid=1,awready=1,awaddr=0x1000,awid=12,awsize=4,awburst=1)
    ar=dict(arvalid=1,arready=1,araddr=0x2000,arid=7,arsize=4,arburst=1)
    w=dict(wvalid=1,wstrb=0xdec,wlast=1,wdata=(1<<127)+6)
    r=dict(rvalid=1,rid=7,rlast=1,rdata=42)
    tiny=[beat(0,**aw,**ar,**w),beat(1,**w,wready=1,**r),
          beat(2,**r,rready=1,bvalid=1,bready=1,bid=12),beat(3)]
    wide=example(tiny,optional=OPTIONAL)
    _,info,chs,lts,tots=analyze(io.StringIO(wide))
    need((chs,lts,tots)==profile(tiny) and info['read_id'] and info['write_id'] and
         info['payloads']=='rdata,wdata,outdata','optional ID, width and data columns')
    thin='\n'.join(wide.splitlines()[:1]+wide.splitlines()[2:])
    # This small sample uses identical digits for decimal and hex counters.
    need(analyze(io.StringIO(thin),default_base=16)[1:]==(info,chs,lts,tots),'explicit radix')
    controls=[]
    def must_fail(name,action,part):
        try:action()
        except (RuntimeError,ValueError) as error:
            need(part in str(error),'different rejection '+name+' '+str(error))
            controls.append(dict(case=name,detected=1))
        else:raise RuntimeError('missed invalid trace: '+name)
    must_fail('missing_cycle',lambda:analyze(io.StringIO(mini)),'need a cycle counter')
    must_fail('unknown_address',lambda:analyze(io.StringIO(changed)),'missing signals')
    must_fail('ambiguous_port',lambda:analyze(io.StringIO(text.replace('TRIGGER','extra/second_awaddr',1))),'ambiguous')
    must_fail('window_gap',lambda:analyze(io.StringIO(text.replace('\n2,2,','\n2,0,',1))),'window reset')
    must_fail('missing_radix',lambda:analyze(io.StringIO('\n'.join([text.splitlines()[0]]+text.splitlines()[2:4]))),'no radix')
    short=text.splitlines()[:12]
    v=short[2].split(',');v[3+FIELDS.index('awvalid')]='X'
    short[2]=','.join(v)
    must_fail('unknown_control',lambda:analyze(io.StringIO('\n'.join(short))),'invalid awvalid')
    def edited(i,**values):
        bad=tiny.copy()
        bad[i]=dict(bad[i],**values)
        return analyze(io.StringIO(example(bad,optional=OPTIONAL)))
    must_fail('read_id',lambda:edited(1,rid=5),'mismatched IDs')
    must_fail('write_id',lambda:edited(2,bid=14),'mismatched IDs')
    must_fail('dropped_column',lambda:analyze(io.StringIO(wide.replace('sim/probe_rid','unused',1))),
              'supply both arid and rid')
    must_fail('non_increment',lambda:edited(0,arburst=0),'16-byte INCR')
    must_fail('short_write',lambda:edited(0,awsize=3),'16-byte INCR')
    must_fail('large_payload',lambda:edited(0,wdata=1<<128),'128-bit data')
    must_fail('payload_changed_in_capture',lambda:edited(1,wdata=2),'changed stalled control')
    for channel in ('w','r','out'):
        k=next(i for i,x in enumerate(base) if x[channel+'valid'] and not x[channel+'ready'])
        bad=base.copy()
        bad[k]=dict(base[k],**{channel+'data':8})
        bad[k+1]=dict(base[k+1],**{channel+'data':9})
        must_fail('changed_'+channel,lambda:profile(bad),'changed stalled control')
    for key,values in (('channels',ch),('latency',timing),('totals',[total]),('rejects',controls)):
        report(directory/(key+'.csv'),values,compare)
    print('PASS: simulated hierarchy and radix formats, no-output profile, mapping and',len(controls),'refusals.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture',type=Path,nargs='?')
    parser.add_argument('--map',type=Path,help='two-column CSV: signal,probe')
    parser.add_argument('--continuous',action='store_true',help='one sample EVERY clock, single continuous window')
    parser.add_argument('--base',type=int,choices=(2,10,16),help='for files lacking a radix row')
    parser.add_argument('--check',action='store_true',help='validate the built-in XSim example')
    a=parser.parse_args()
    if a.check:verify(SAVED/'probes')
    else:
        f=a.capture or SAVED/'probes/simulated_probes.csv'
        with f.open(encoding='utf-8-sig',newline='') as stream:
            _,flags,channels,timing,total=analyze(stream,mapping(a.map),a.continuous,a.base)
        if not a.capture:print('XSim example only. No board measurement.')
        print(csv_text([flags]),csv_text([total]),csv_text(channels),csv_text(timing),sep='\n')
