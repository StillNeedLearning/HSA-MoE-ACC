"""Human-readable semantic fixtures. Only the explicit annotations produce labels.
Independent of TB-240 and prior answer files. D=drone, R=rover, N=move,
I=inspect, V=preview, C=charge, P=pickup, U=unload, T=transport."""
from pathlib import Path
import json,sys,hashlib
from collections import Counter
BENCH = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BENCH / 'testbench/compact'))
from candidates import Candidate
import protocol as tb
from harness_v2.native import PLACES
from harness_v2.carrier import END,CLOSE,UNKNOWN
from harness_v2.validation import authorize

D={'D':'drone-01','R':'rover-01'}
S=dict(zip("ABCXMYHP",["ZONE_A","ZONE_B","ZONE_C","TOWER","MEDBAY","DOCK","BASE","CHARGER"]))
F=dict(zip("NIVCPUT","navigate inspect plan_route recharge pickup unload deliver".split()))
def calls(spec):
    out=[]
    for step in spec.split():
        a,b,v=step[0],step[1],step[2:]
        args={}
        if b in 'NIV':
            args['sites']=[S[q] for q in v]
        elif b in 'PUT':
            item,xy=v.split(':')
            args['cargo_id']=item
            if b in 'PT':args['source']=S[xy[0]]
            if b in 'UT':args['destination']=S[xy[-1]]
        else:assert b=='C' and not v
        out.append([D[a],F[b],args])
    return out

def snapshot(row):
    v=tb.scene(row)
    for i in v.cargo:
        if i['id'] in row.get('moved',{}):
            assert i['carrier'] is None
            i['site']=row['moved'][i['id']]
    return v

def encode(codec,steps):
    if not steps:return UNKNOWN
    parts=[]
    for uid,name,args in steps:
        vals={'agent_id':next(k for k,v in codec.devices.items() if v==uid)}
        for k,v in args.items():
            vals[k]=(json.dumps([PLACES[q] for q in v],ensure_ascii=False) if k=='sites'
                     else PLACES[v] if k in ('source','destination') else v)
        fields=codec.schemas[name]['properties']
        assert set(vals)==set(fields)
        parts.append('<tool_call>\n<function='+name+'>\n'+''.join(
            '<parameter='+k+'>\n'+vals[k]+END for k in fields)+CLOSE)
    return '\n\n'.join(parts)

def decode(codec,text):
    return codec.decode(dict(finish_reason='stop',message=dict(content=text)))
def record(out,group,text,spec,*,battery=(84,73),moved=None,hold=None,pair='',why='',variants=()):
    row=dict(id=out['prefix']+f"{len(out['rows'])+1:03}",family=group,pair=pair,
             text=text,battery=list(battery),expect=calls(spec),alternatives=[calls(x) for x in variants])
    if hold:row['onboard']=[hold[0],D[hold[1]]]
    if moved:row['moved']={k:S[v] for k,v in moved.items()}
    if not spec:assert why
    row['reason']=why
    view=snapshot(row)
    c=Candidate(view,'B-neutral')
    row['snapshot']={'state':view.states,'stock':view.cargo}
    row['forbid']=['any_dispatch'] if not spec else ['extra_actions','unrequested_reassignment','motion_on_preview']
    row['capabilities']=hashlib.sha256(json.dumps(c.schemas,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    for alt in [row['expect'],*row['alternatives']]:
        raw=encode(c,alt)
        dec=decode(c,raw)
        assert dec==tb.plan(alt),(text,dec,alt)
        if alt:authorize(dec,view)
    out['rows'].append(row)
    out['packets'].append(dict(id=row['id'],messages=c.messages(text)))
    if out['prefix']=='S':
        out['packets'][-1]['answer']=encode(c,row['expect'])

def block(out,family,entries):
    for row in entries.strip().splitlines():
        spec,text,*why=row.split('|')
        record(out,family,text,spec,why=why[0] if why else '')
def paired(out,family,text,a,b,**opts):
    k=out['prefix']+str(len(out['rows'])+1)
    for spec,settings in [a,b]:
        record(out,family,text,spec,pair=k,**opts,**settings)
def ev():
    out=dict(prefix='E',rows=[],packets=[])
    block(out,'paraphrase',"""
RNY|码头等车，叫那辆四轮的过去一趟。
DNM|空中的那位下一站定在医疗站。
RIX|塔那边安排一次例检，用地面那台，通信塔就这一处。
DIB|空中平台替我把B区查一遍。
RVM|小车到医疗站的走法发我过目就好，车留在这儿。
DVY|无人机飞往码头的航线先给我瞧瞧，别起飞。
RC|轮式平台这会儿就干一件事，补足电。
DC|给空中的那台安排一次补能。
RNCA|给车定的行程是C区在前，A区收尾。
DIXB|飞行器要做两处例行检查，顺序为通信塔、B区。
RIB|B区今天的巡查归地面车负责。
DNH|空中那台收队，回自己的出发基地。
""")
    block(out,'binding',"""
RIM DNX|医疗站由小车检查，塔那边无人机只要飞到通信塔即可。
DIA RC|无人机查A区的这段时间，地面车去补电。
RNX DC|一边让小车开到通信塔，一边让无人机充电去。
DIC RIY|C区和码头各派一台巡检，按顺序是无人机和小车。
RNY DNB|给无人机和小车分个目的地，前者B区，后者码头。
RVA DVX|两份路线图，小车到A区、无人机到通信塔，都只预览。
RPBOX1:A DIM|备件箱交给小车去装上等着，无人机负责检查医疗站。
DTKIT05:YC RNM|检测包请无人机送往C区，另外小车开去医疗站。
RIB DNA|只给小车派B区巡查，另一台去A区就行。
DC RIC|车负责巡一下C区，补电的是无人机。
RTBOX10:CB DIY|把十公斤设备箱交给小车运往B区，叫无人机去查码头。
DNY RNC|小车与无人机分别出发，地面目的地为C区，空中目的地为码头。
""")
    block(out,'sequence',"""
DC DIM|无人机这趟满电再开始，先充电，接下来查医疗站。
RIM RC|小车的安排是医疗站巡检完毕才去补能。
DNX DIC|无人机第一站只到通信塔，接下来巡查C区。
RIB RNH|小车查过B区以后就回自己的基地。
DC DNY|给无人机排个先后，充电排前面，到码头排后面。
RNC RIA|小车路过C区，到A区再进行巡查。
DIYM DC|无人机先后巡查码头和医疗站，最后去充电。
RC RIM RNH|小车先补电再查医疗站，做完了归队回基地。
""")
    block(out,'reject',"""
|让小车停靠园区北侧的快递柜。|未登记地点
|无人机得把那个备件箱运到医疗站，我只要空运。|严格小于一公斤
|小车装上货号为PINE6的物品就等通知。|货号不存在
|那边走一趟吧，派无人机。|没有目的地
|让小车先抵达A区，再转去水处理厂。|部分地点未知
|无人机巡查C区，小车顺便查一下会议中心。|第二项未知
|我只想看小车去灯塔的路线。|未登记地点
|请小车开到医疗站把门禁刷开。|无操作技能
""")
    for text,yes,order in [
      ('无人机能出勤就替我看看码头，任务是巡检，不能就算了。','DIY','D'),
      ('给小车下一张去A区的行车单，这会儿不能走就取消。','RNA','R'),
      ('巡查医疗站必须用无人机，今天不允许改派也不先充电。','DIM','D'),
      ('我现在指定小车开往通信塔，不额外安排充电。','RNX','R')]:
        paired(out,'availability',text,(yes,dict(battery=(66,71))),('',dict(battery=(9,71) if order=='D' else (66,9),why='指定设备低电')))
    for text,t in [
      ('谁现在能出发谁接了这趟去C区的差事，只派一台。','NC'),
      ('安排一台电量够的设备执行A区巡检，别分给需要补电的。','IA'),
      ('发往医疗站的任务只要移动，可直接出发的那台去。','NM'),
      ('码头例检先交给剩余电量更高的那台。','IY')]:
        paired(out,'selection',text,('D'+t,dict(battery=(78,8) if t!='IY' else (85,61))),('R'+t,dict(battery=(9,70) if t!='IY' else (55,92))))
    paired(out,'stock','小车从A区提走医疗物资装好等我。',('RPMED8:A',dict(moved={'MED8':'A'})),('',dict(moved={'MED8':'X'},why='指定取货地无货')))
    paired(out,'stock','请把医疗物资用小车送至码头，提货点以库存为准。',('RTMED8:BY',dict(moved={'MED8':'B'})),('RTMED8:XY',dict(moved={'MED8':'X'})))
    paired(out,'stock','把无人机已携带的检测包在A区卸下。',('DUKIT05:A',dict(hold=('KIT05','D'))),('',dict(why='机上无货')))
    paired(out,'stock','小车去领检测包，先别送，在哪儿就去哪儿取。',('RPKIT05:C',dict(moved={'KIT05':'C'})),('RPKIT05:M',dict(moved={'KIT05':'M'})))
    return out

def save(out,stem):
    rows=out['rows']
    assert len({json.dumps([x['text'],x['snapshot']],sort_keys=True) for x in rows})==len(rows)
    for key,tag in [('rows','reference'),('packets','input')]:
        data=''.join(json.dumps(q,ensure_ascii=False,separators=(',',':'))+'\n' for q in out[key])
        (Path(f'{stem}.{tag}.jsonl')).write_bytes(data.encode('utf-8'))
        print(stem,tag,len(rows),hashlib.sha256(data.encode()).hexdigest())
    print(Counter(r['family'] for r in rows),'unknown',sum(not r['expect'] for r in rows))
if __name__=='__main__':
    data=ev()
    save(data,'dev')
    schema=Candidate(snapshot(data['rows'][0]),'B-neutral').schemas
    (Path('tools.json')).write_text(json.dumps(schema,ensure_ascii=False),encoding='utf8')
