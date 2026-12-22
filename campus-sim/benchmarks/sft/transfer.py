"""Matched transfer checks. Same physical scenario and expected internal plan,
two vocabularies. Only the static catalog labels and explicit references change."""
from samples import *
import re
from score import grade,summary,read
alias={'A区':'松园','B区':'柳园','C区':'梅园','通信塔':'南岗','码头':'北场','医疗站':'服务楼',
       'KIT05':'VX27','BOX1':'CZ4','BOX10':'LK90','MED8':'QM2'}

def tr(s,table):
    return re.sub('|'.join(re.escape(k) for k in sorted(table,key=len,reverse=True)),lambda m:table[m[0]],s)

def apply(obj,table):
    if isinstance(obj,str):return tr(obj,table)
    if isinstance(obj,list):return [apply(v,table) for v in obj]
    if isinstance(obj,dict):return {k:apply(v,table) for k,v in obj.items()}
    return obj

def hold():
    d=dict(prefix='H',rows=[],packets=[])
    block(d,'one',"""
DNB|无人机的目的地改成B区，过去即可。
RNA|请接收小车的调度单，终点写A区。
DIY|无人机负责本次检查，地点选码头。
RIC|把C区的检查排到小车名下。
DVB|只看无人机到B区的推荐路线，不得离地。
RVY|小车暂留原位，给我一份前往码头的规划。
DNBY|给无人机设两个航点，依次为B区和码头。
RIAM|安排小车依次检查A区、医疗站。
""")
    block(d,'complex',"""
DNY RIX|码头那头停一架无人机，通信塔这头需要小车巡查。
RIM DIB|小车、无人机各巡查一处，按此顺序分配医疗站和B区。
RNX DIM|无人机去医疗站做检查，车子只管到通信塔就行。
RNC DC|小车的目的地为C区，无人机则只需充电。
RIX RC|小车今日清单第一项为巡查通信塔，第二项为充电。
DC RNH|让无人机补能，小车返回基地。
DIB DNH|无人机先查B区，收尾时回基地。
RC RNC|让小车补好电再去C区，严格按先后顺序。
""")
    block(d,'invalid',"""
|派小车去B区装载BOX10，装完候命。|取货地点不存在该货
|先由无人机去码头，再去大剧院。|第二处未登记
|让无人机将MED8从码头转交到A区。|货物超载
|请给小车安排去C区卸下KIT05的工作。|没有在车上
""")
    for text,spec,moved in [
        ('让小车把MED8送去B区，取货请以最新记录为准。','RTMED8:MB',{'MED8':'M'}),
        ('请无人机领走KIT05，拿到就原地等。','DPKIT05:B',{'KIT05':'B'}),
        ('BOX1要用小车运到码头。','RTBOX1:CY',{'BOX1':'C'}),
        ('交给小车，把BOX10装好待命。','RPBOX10:X',{'BOX10':'X'})]:
        record(d,'freight',text,spec,moved=moved)
    return d

def export():
    d=hold()
    assert len(d['rows'])==24
    train=read('train.reference.jsonl')
    dev=read('dev.reference.jsonl')
    assert not set(r['text'] for r in d['rows']) & set(r['text'] for r in train+dev)
    save(d,'hold')
    flipped=apply(d['packets'],alias)
    rev={v:k for k,v in alias.items()}
    assert apply(flipped,rev)==d['packets']
    assert all(a!=b for a,b in zip(d['packets'],flipped))
    packets=''.join(json.dumps(q,ensure_ascii=False,separators=(',',':'))+'\n' for q in flipped)
    Path('rename.input.jsonl').write_bytes(packets.encode('utf8'))
    schema=json.loads(Path('tools.json').read_text(encoding='utf8'))
    assert apply(apply(schema,alias),rev)==schema
    Path('rename.tools.json').write_text(json.dumps(apply(schema,alias),ensure_ascii=False),encoding='utf8')
    for row in d['rows']:
        c=Candidate(snapshot(row),'B-neutral')
        ref=encode(c,row['expect'])
        assert tr(tr(ref,alias),rev)==ref
    print('rename sha',hashlib.sha256(packets.encode()).hexdigest())

def convert(tag):
    src=Path('rename.input.jsonl')
    outputs=read(tag+'.jsonl')
    refs=read('hold.reference.jsonl')
    assert len(refs)==len(outputs)==24
    rev={v:k for k,v in alias.items()}
    scores=[]
    for r,o in zip(refs,outputs):
        assert o['source']==hashlib.sha256(src.read_bytes()).hexdigest() and o['id']==r['id']
        raw=tr(o['raw'],rev)
        assert tr(raw,alias)==o['raw'] # a legacy name may never slip through
        scores.append(grade(r,{**o,'raw':raw}))
    print(tag,summary(scores))
    Path(tag+'.summary.json').write_text(json.dumps(summary(scores),indent=2)+'\n')
    Path(tag+'.scores.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in scores))
if __name__=='__main__':
    if len(sys.argv)==1:export()
    else:
        for tag in sys.argv[1:]:convert(tag)
