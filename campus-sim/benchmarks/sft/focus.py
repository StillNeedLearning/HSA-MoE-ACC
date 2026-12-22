"""R2 controlled training pool. Labels come from explicitly authored scenarios."""
from pathlib import Path
import json, hashlib, unicodedata
from collections import Counter
from samples import BENCH, record, snapshot, Candidate, encode, decode, authorize, tb
from score import read

def add(d, kind, a, b):
    pid = d['tag'] + f"{len(d['rows'])//2+1:02}"
    for text,spec,*opts in [a,b]:
        record(d, kind, text, spec, pair=pid, **(opts[0] if opts else {}))
        key = d['tag'] + f"{len(d['rows']):03}"
        d['rows'][-1]['id'] = d['packets'][-1]['id'] = key
        assert d['rows'][-1]['expect']
    assert d['rows'][-1]['expect'] != d['rows'][-2]['expect']

def focus():
    d=dict(prefix="S",tag="P",rows=[],packets=[])
    for start,link,yes,no,first,last in [
      ("小车巡检通信塔","结束后","回基地","不回基地","RIX","RNH"),
      ("无人机先检查医疗站","完成后","飞去码头","不去码头","DIM","DNY"),
      ("请小车到B区","到达后","去做C区巡检","别去做C区巡检","RNB","RIC"),
      ("请无人机前往A区","接下来","巡检通信塔","不用巡检通信塔","DNA","DIX"),
      ("给无人机安排充电","充完电","直接去C区","不用去C区","DC","DNC"),
      ("地面车去充电","补好电后","到B区就位","别再去B区","RC","RNB"),
      ("让无人机到医疗站","之后","去充电","先不充电","DNM","DC"),
      ("小车开往码头","接着","补电","不要补电","RNY","RC"),
      ("空中那台先巡查B区","查完","再去补电","不必补电","DIB","DC"),
      ("小车给自己充电","然后","检查A区","不检查A区","RC","RIA"),
      ("无人机先充电","随后","巡查码头","不要巡查码头","DC","DIY"),
      ("地面车检查C区","完成后","开往通信塔","不去通信塔","RIC","RNX")]:
        prefix = start+"，"+link
        a=(prefix+yes+"。",first+" "+last)
        b=(prefix+no+"。",first)
        add(d,"finish",*( (a,b) if len(d['rows'])%4 else (b,a) ))
    for left,right,a,b in [
      ("让小车巡查码头，另派无人机飞去A区。","让无人机巡查码头，另派小车开去A区。","RIY DNA","DIY RNA"),
      ("无人机充电，小车去检查医疗站。","小车充电，无人机去检查医疗站。","DC RIM","RC DIM"),
      ("C区由小车去检查，B区交给无人机巡检。","C区由无人机去检查，B区交给小车巡检。","RIC DIB","DIC RIB"),
      ("小车只去通信塔待命，另一台充电。","无人机只去通信塔待命，另一台充电。","RNX DC","DNX RC")]:
        add(d,"binding",(left,a),(right,b))
    for left,right,a,b in [
      ("请给小车画出前往B区的线路，不出车。","请让小车实际开往B区，不用画线路。","RVB","RNB"),
      ("无人机到C区只看航线，不要起飞。","无人机实际飞去C区，不是看航线。","DVC","DNC"),
      ("码头今天请无人机巡检。","码头今天只让无人机飞过去待命。","DIY","DNY"),
      ("小车去医疗站检查现场。","小车去医疗站原地等候。","RIM","RNM")]:
        add(d,"skill",(left,a),(right,b))
    for text,op in [("派电量充足的那一台到码头，一台就够。","NY"),("现在谁能直接走就让谁检查医疗站。","IM"),
                    ("只派一个电量更高的去C区巡检。","IC"),("电量占比高的负责到A区。","NA")]:
        u,v=((69,8),(7,76)) if op in ("NY","IM") else ((91,54),(58,87))
        add(d,"allocation",(text,"D"+op,dict(battery=u)),(text,"R"+op,dict(battery=v)))
    for text,op,item,sites,dest in [
      ("根据实际位置让小车取备件箱，装好就停。","RP","BOX1","BX",""),
      ("叫无人机去库存点把检测包装上，暂时别送。","DP","KIT05","AM",""),
      ("用车把设备箱送去码头，取货看库存。","RT","BOX10","XB","Y"),
      ("医疗物资按当前货位提取，派车送到通信塔。","RT","MED8","CM","X")]:
        add(d,"stock_source",*((text,op+item+":"+s+dest,dict(moved={item:s})) for s in sites))
    assert len(d['rows'])==56
    return d

def training():
    prev=read(Path()/'diverse.reference.jsonl')
    msgs=read(Path()/'diverse.input.jsonl')
    new=focus()
    slots=[i for i in range(100,200,2) if all(r["expect"] for r in prev[i:i+2])]
    assert len(slots)==28
    for j,i in enumerate(slots):
        prev[i:i+2]=new["rows"][2*j:2*j+2]
        msgs[i:i+2]=new["packets"][2*j:2*j+2]
    assert len(prev)==200 and sum(not r["expect"] for r in prev)==44
    return prev,msgs

def norm(x):
    return ''.join(c.lower() for c in unicodedata.normalize('NFKC',x) if c.isalnum())

def verify(rows,msgs,train):
    assert len({r['id'] for r in rows})==len(rows)
    assert len({json.dumps(m['messages'],sort_keys=True) for m in msgs})==len(rows)
    schema=json.loads((Path()/'tools.json').read_text(encoding='utf8'))
    for r,m in zip(rows,msgs,strict=True):
        v=snapshot(r)
        c=Candidate(v,'B-neutral')
        assert r['id']==m['id'] and m['messages']==c.messages(r['text']) and c.schemas==schema
        assert r['snapshot']==json.loads(json.dumps(dict(state=v.states,stock=v.cargo)))
        assert set(m)==({'id','messages','answer'} if train else {'id','messages'})
        if train: assert m["answer"]==encode(c,r["expect"])
        for p in [r['expect'],*r['alternatives']]:
            dec=decode(c,encode(c,p))
            assert dec==tb.plan(p)
            if p:authorize(dec,v)

def write(path,rows):
    blob=''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n' for r in rows).encode()
    file=Path(path)
    if file.exists():assert file.read_bytes()==blob, path
    else:
        with file.open('xb') as f:f.write(blob)
    print(path,len(rows),hashlib.sha256(blob).hexdigest())

def audit_split(rows):
    old=read(Path()/'diverse.reference.jsonl')
    assert sum(x==y for x,y in zip(old,rows,strict=True))==144
    excluded=read(Path()/'dev.reference.jsonl')+read(Path()/'hold.reference.jsonl')
    # Exclusion check only. No test task or label participates in training.
    benchmark=json.loads((BENCH/'testbench/cases.json').read_text(encoding='utf8'))
    assert not ({norm(r['text']) for r in rows} & {norm(r['text']) for r in excluded})
    overlap={norm(r['text']) for r in rows} & {norm(r["text"]) for r in benchmark}
    assert not overlap,overlap

if __name__=="__main__":
    rows,msgs=training()
    verify(rows,msgs,True)
    audit_split(rows)
    write('focus.reference.jsonl',rows)
    write('focus.input.jsonl',msgs)
    print(Counter(r['family'] for r in rows))
