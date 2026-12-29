"""Standalone ordered 4-KiB page/read-boundary and base-address tests."""
from common import *
import argparse

def check(d,verify=True):
    raw=read(d/'run.log')
    log_pass(raw,'ordered page adapter')
    need(items(raw,'MAPPING')==[dict(base=b,reads=512,writes=8448,split=32 if b%256 else 0)
                  for b in (0,128,0x23450080,0xfffbe000)] and
         items(raw,'INVALID')==[dict(low_bits=127,overflow=1,last_word=1)],'host bounds')
    tests=items(raw,'SWEEP')
    need([x['mode']for x in tests]==[0,1,2,3,4,0] and tests[0]==tests[-1],'reset recovery')
    for x in tests:
        need(x['rows']==128 and x['words']==2048 and x['ar']==162 and 1<=x['peak']<=8,
             'incomplete ordered burst test')
    need(max(x['peak'] for x in tests)==8 and all(sum(x[k]for x in tests)>0
        for k in ('addr_hold','data_hold','full','simultaneous')),'missing stalls or simultaneous events')
    labels=('unaligned','overflow','orphan','early_first','missing_first','error_first',
            'early_second','missing_second','error_second','early_row','missing_row','error_row',
            'held_tail','held_next')
    bad=items(raw,'REJECT')
    need(bad==[dict(id=i+1,sticky=1)for i in range(len(labels))],'partial error coverage')
    report(d/'coverage.csv',tests,verify)
    report(d/'faults.csv',[dict(name=k,**x)for k,x in zip(labels,bad)],verify)
    print('PASS: ordered bursts, stalled channels, reset, four bases, 128 bad bases, 14 fault scenarios')

def run(d):
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='page_unit_') as td:
        w=Path(td)
        try:
            compile_sim(w,[HERE/'read_pages.sv',HERE/'tb_read_pages.sv'],'tb_read_pages')
            simulate(w,{})
        finally:
            for name in ('compile.log','elab.log','run.log'):
                if (w/name).is_file():shutil.copyfile(w/name,d/name)
    check(d,False);check(d)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run'),nargs='?',default='check')
    a=p.parse_args()
    if a.action=='run':
        tools()
        run(dest('page_unit'))
    else:check(SAVED/'page_unit')
