"""Locate the first split accumulation in the saved XSim VCD (times in ns)."""
import csv
import struct
from pathlib import Path

def events(path):
    names={}
    now=0
    state={}
    with path.open() as f:
        for line in f:
            t=line.strip()
            if t.startswith('$var '):
                fields=t.split()
                names[fields[3]]=fields[4]
            elif t.startswith('#'):
                yield now,state.copy()
                now=int(t[1:])//1000
            elif t and names and t[0] in 'bx01z':
                if t[0]=='b': value,name=t[1:].split()
                else: value,name=t[0],t[1:]
                state[names[name]]=None if 'x' in value or 'z' in value else int(value,2)
    yield now,state.copy()



def decode(x):
    return struct.unpack('>f',x.to_bytes(4,'big'))[0]

def verify_trace(folder):
    with (folder/'cycles.csv').open(encoding='ascii') as stream:
        totals={int(r['variant']):int(r['total']) for r in csv.DictReader(stream)}
    markers={}
    before={}
    starts={}
    ends={}
    windows={}
    def add(key,now,value):
        if key not in markers: markers[key]=(now,value)
    for now,s in events(folder/'kv_demo.vcd'):
        v=s.get('variant')
        if s.get('write_on') and not before.get('write_on'):
            starts[v]=now
        if s.get('verify_on') and not before.get('verify_on'):
            ends[v]=now
            windows[v]=(starts[v],ends[v])
        if v==2:
            if s.get('read_on') and s.get('seg')==0:
                if s.get('rg')==128: add('received',now,s.get('rg'))
                if s.get('wen')==1 and s.get('result_addr')==0: add('partial',now,decode(s['result_word']))
            if s.get('read_on') and s.get('seg')==1:
                if s.get('accumulate')==1: add('accumulate',now,1)
                if s.get('ren')==1: add('read',now,1)
                if 'read' in markers and now>=markers['read'][0]+10: add('old',now,decode(s['old_word']))
                if s.get('wen')==1 and s.get('result_addr')==0: add('merged',now,decode(s['result_word']))
            if s.get('verify_on') and s.get('audit_addr')==0 and now>=ends[v]+5:
                add('verified',now,decode(s['checked_word']))
        before=s
    if len(windows)!=6 or any((end-start)!=totals[k]*10 for k,(start,end) in windows.items()):
        raise ValueError('VCD duration and log do not match')
    if [markers[k][1] for k in ('partial','old','merged','verified')]!=[476,476,328,328]:
        raise ValueError('The first ACC word in VCD does not agree with the example')
    return windows,markers

if __name__=='__main__':
    import sys
    folder=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parent/'results/demo'
    windows,markers=verify_trace(folder)
    print('Interval in ns by variant:',windows)
    for key,(ns,value) in markers.items():
        print(f'{ns/1000:9.3f} us    {key:14} {value}')
