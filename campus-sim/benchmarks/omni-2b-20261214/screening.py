"""Lab-only alternatives to native.Catalog. No dispatcher, no parsing of the user text."""
from copy import deepcopy
import json

from jsonschema import Draft202012Validator

from device_io import no_duplicates
from harness_v2.native import Catalog, DESCRIPTIONS, PLACES
from layout import SITES
from operations import fits_payload
from parallel import require

WAIT = '原地待命'
REFUSE = 'UNKNOWN'


def variant(name):
    if name == 'native':
        return Catalog
    options=frozenset(name.split('+'))
    if options-{'merge','joined','slot','literal','copy','roster','eligible','compact',
                'outcome','pair','handoff','full','simple','manifest','depart','names','agentexit',
                'atlas','dictionary','routes','free','field','plain','brief','prefer','labels',
                'pool','ready','queue','order','travel','visit','trip','preview','purpose',
                'late','item','unlisted','capability','action','power','dock','ledger','status','tier',
                'shipment','transfer','load','ids','coverage','fast'}:
        raise KeyError(name)
    assert len(options & {'merge','joined','outcome','pair','handoff','full','shipment','transfer','load'})<=1
    assert len(options & {'slot','literal','copy'})<=1
    assert len(options & {'travel','visit','trip','preview','purpose'})<=1

    class Bound(Experiment):
        flags=options

    return Bound


def disclose(view,devices):
    groups = {}
    for label,uid in devices.items():
        groups.setdefault(view.available(uid),[]).append(label)
    headings={'空闲':'可直接出发','低电量':'低电量，仅能直返基地、充电或预览',
              '排队':'需排队','不可用':'不可用'}
    return '；'.join(headings[k]+'：'+'、'.join(groups[k]) for k in headings if groups.get(k))


class Experiment(Catalog):
    """Bind the public schema at observation time. Always check the original contract too."""
    def __init__(self,view):
        super().__init__(view)
        self.public = deepcopy(self.schemas)
        self.descriptions=DESCRIPTIONS.copy()
        self.alias={}
        self.route=None
        self.modes={}
        self.freight=None
        self.shipping=None
        if 'compact' in self.flags:
            self.system=self.system.replace('只执行用户明确指定的动作和地点，不添加途经点、起点、充电站或返程。','不要添加动作或地标。')
        if self.flags & {'merge','joined'}:
            self.join()
        if self.flags & {'outcome','pair','handoff','full'}:
            self.goals()
        if self.flags & {'shipment','transfer','load'}:
            self.transport_spec()
        if self.flags & {'travel','trip','visit','preview','purpose'}:
            self.movement()
        if 'simple' in self.flags:
            self.system=('你负责园区调度。严格按要求调用工具，不解释，不添加动作。'
                    '地点、能力、货物或设备不符时只调用UNKNOWN。基地指设备自己的BASE。\n'
                     + self.system.split('\n',1)[1])
        if self.flags & {'manifest','depart','names'}:
            self.fleet(view)
        if self.flags & {'ledger','status','tier'}:
            self.inventory(view)
        if self.flags & {'power','dock'}:
            self.energy_spec()
        if self.flags & {'atlas','dictionary','labels'}:
            self.map_data()
        if 'prefer' in self.flags:
            self.system+=' 不接受近似地点或货号。无法完成请直接输出UNKNOWN。'
        if 'slot' in self.flags:
            self.system+=' 缺少对应地点或货号时选UNKNOWN，禁止替换。'
        elif 'copy' in self.flags:
            self.system+=' 地名和货号照原文填写，禁止改成其他地点或货物。'
        for schema in self.public.values():
            for k,param in schema['properties'].items():
                if k=='agent_id' and 'agentexit' in self.flags:
                    param['enum'].append(REFUSE)
                if k not in ('sites','source','destination','cargo_id'):
                    continue
                node=param['items'] if k=='sites' else param
                if 'slot' in self.flags:
                    node['enum'].append(REFUSE)
                if (self.flags & {'literal','copy','free'} or k=='sites' and 'routes' in self.flags):
                    node.pop('enum')
                    node['type']='string'
                    if 'field' in self.flags:
                        node['description']='货号原文' if k=='cargo_id' else '地标名称，不含坐标'
                    if 'plain' in self.flags:
                        node['description']='请求中的货号' if k=='cargo_id' else '请求中的地点原名，若地图中不存在请拒绝'
        if self.freight and self.flags & {'literal','copy'}:
            self.public[self.freight]['properties']['destination']['description']='送达地点，只取不送填'+WAIT
        if self.flags & {'roster','eligible'}:
            self.state+='\n'+disclose(view,self.devices)
        if self.flags & {'pool','ready','queue','order'}:
            labels=list(self.devices)
            state=lambda name:view.available(self.devices[name])
            if 'order' in self.flags:
                labels.sort(key=lambda x: state(x)!='空闲')
                self.system,self.state=self._context(view,{self.devices[x]:x for x in labels})
            else:
                available=[x for x in labels if state(x)=='空闲']
                low=[x for x in labels if state(x)=='低电量']
                title='可出发' if 'ready' in self.flags else '当前可接普通任务'
                self.state+='\n'+title+'：'+('、'.join(available) or '无')
                if 'queue' in self.flags and low:
                    self.state+='；低电：'+'、'.join(low)
        if 'eligible' in self.flags:
            self.now(view)
        if 'brief' in self.flags:
            self.system=self.system.replace('只调用工具，不解释。','').replace('核对设备、地点、货物和电量。','')
        if self.flags & {'late','item','unlisted','capability','action'}:
            self.exit_spec()

    def transport_spec(self):
        # A mandatory explicit result determines the required fields, never inferred by omission.
        if 'deliver' not in self.public or 'pickup' not in self.public:return
        props=self.public['deliver']['properties']
        if props['agent_id']!=self.public['pickup']['properties']['agent_id']:return
        self.shipping='shipment' if 'shipment' in self.flags else 'transport'
        self.outcomes={'取货待命':'pickup','取货并送达':'deliver'}
        kind=dict(type='string',enum=list(self.outcomes))
        fields=dict(action=kind,**props)
        if 'transfer' in self.flags:
            fields=dict(agent_id=props['agent_id'],action=kind,**{k:v for k,v in props.items() if k!='agent_id'})
        elif 'load' in self.flags:
            fields=dict(agent_id=props['agent_id'],cargo_id=props['cargo_id'],source=props['source'],
                        action=kind,destination=props['destination'])
        spec=dict(type='object',properties=fields,required=[k for k in fields if k!='destination'],
                  additionalProperties=False)
        self.descriptions[self.shipping]='装货。取货并送达必须填destination，取货待命不填destination。'
        self.system=self.system.replace('运送用deliver，单独装卸用pickup或unload。',
                '取货和配送用'+self.shipping+'，单独卸货用unload。')
        self.public={self.shipping if k=='deliver' else k:spec if k=='deliver' else s
                     for k,s in self.public.items() if k!='pickup'}

    def exit_spec(self):
        if 'late' in self.flags:
            line='无法完整满足、地点未知或要求不清只调用UNKNOWN。'
            self.system=self.system.replace(line,'')
            self.state+='\n'+line
        if 'capability' in self.flags:
            self.state+='\n未列出的地点、物资和能力均不存在。无法满足时只调用UNKNOWN，不要擅自替换。'
        if 'action' in self.flags:
            self.state+='\n先确保任务可行。无法完成时直接输出UNKNOWN，否则调用相应工具。'
        if self.flags & {'item','unlisted'}:
            key='UNKNOWN' if 'item' in self.flags else 'unsupported'
            prop=dict(type='string',minLength=1,maxLength=64,description='无法支持的地点、物品或动作原名')
            self.public.pop('UNKNOWN')
            self.public[key]=dict(type='object',properties={'target':prop},required=['target'],additionalProperties=False)
            self.descriptions[key]='拒绝无法完成的指令'
            self.system=self.system.replace('只调用UNKNOWN','只调用'+key)

    def energy_spec(self):
        if 'recharge' not in self.public:return
        new='dock_and_charge' if 'dock' in self.flags else 'replenish'
        self.public={new if k=='recharge' else k:s for k,s in self.public.items()}
        self.system=self.system.replace('充电用recharge','执行补能用'+new)
        self.descriptions[new]='移动至充电桩并接电补能'
        self.alias[new]='recharge'

    def inventory(self,view):
        # Separate observations that often change from slower inventory changes.
        header=self.system.splitlines()[:2]
        stock=self.state.splitlines()[:1]
        loads=[]
        status=[]
        able=[]
        for label,uid in self.devices.items():
            p,d=view.links[uid][2],view.states[uid]
            mode='飞行' if p['can_fly'] else ('地面行驶' if p.get('roads_only') else p['kind'])
            limit=('<' if p['payload_limit_exclusive'] else '≤')+str(p['max_payload_kg'])+'kg'
            header.append(f"{label} {mode} 载重{limit} 基地={p.get('home_m',[0,0])[:2]}")
            loadable=[c['id'] for c in view.cargo if c['site'] and not c['carrier']
                      and not d['payload_kg'] and fits_payload(p,c['kg'])]
            loads.append(label+'可装'+(','.join(loadable) or '无'))
            pos=d.get('position_m')
            place=str([round(x,1) for x in pos]) if pos else '未知'
            state=view.available(uid)
            if state=='空闲':
                able.append(label)
                if 'tier' in self.flags:state='电量充足'
                if 'status' in self.flags:state='可出发'
            held=f"已载{d['payload_kg']}kg" if d['payload_kg'] else ''
            status.append(f"{label}{state}{round(d['sim_battery_pct'])}%@{place}{held}")
        self.system='\n'.join(header)
        self.state='\n'.join([*stock,'；'.join(loads),'；'.join(status)])
        if 'ledger' in self.flags:
            self.state+='\n可出发设备：'+('、'.join(able) or '无')

    def map_data(self):
        lines=self.system.splitlines()
        sites={PLACES[k]:xy for k,xy in SITES.items() if k!='BASE'}
        if 'dictionary' in self.flags:
            data=json.dumps(sites,ensure_ascii=False,separators=(',',':'))
        elif 'labels' in self.flags:
            data='；'.join(str(xy)+' '+name for name,xy in sites.items())
        else:
            data='；'.join(name+' = '+str(xy) for name,xy in sites.items())
        lines[1]='地标和坐标(东,北)：'+data
        self.system='\n'.join(lines)

    def fleet(self,view):
        # Use the same names in the telemetry and the schema. Keep all physical observations.
        header=self.system.splitlines()[:2]
        current=self.state.splitlines()[:1]
        ready,low=[],[]
        tail=[]
        for label,uid in self.devices.items():
            p,d=view.links[uid][2],view.states[uid]
            mode='飞行' if p['can_fly'] else ('地面行驶' if p.get('roads_only') else p['kind'])
            limit=('<' if p['payload_limit_exclusive'] else '≤')+str(p['max_payload_kg'])+'kg'
            tag=uid+'='+label if 'ids' in self.flags and label!=uid else label
            header.append(f"{tag} {mode} 载重{limit} 基地={p.get('home_m',[0,0])[:2]}")
            pos=d.get('position_m')
            place=str([round(x,1) for x in pos]) if pos else '未知'
            available=view.available(uid)
            loadable=[c['id'] for c in view.cargo if c['site'] and not c['carrier']
                      and not d['payload_kg'] and fits_payload(p,c['kg'])]
            if available=='空闲':ready.append(label)
            if available=='低电量':low.append(label)
            state='可以出发' if available=='空闲' and 'depart' in self.flags else available
            if 'fast' in self.flags:
                current.append(f"{label} 已载{d['payload_kg']}kg 可装="+(','.join(loadable) or '无')+' 位置'+place)
                tail.append(f"{label}{state}{round(d['sim_battery_pct'])}%")
            else:
                current.append(f"{label} {state} 电量{round(d['sim_battery_pct'])}% 位置{place} "
                        f"已载{d['payload_kg']}kg 可装="+(','.join(loadable) or '无'))
        if 'manifest' in self.flags:
            current.append('可出发设备：'+('、'.join(ready) or '无'))
            if low:current.append('低电量设备：'+'、'.join(low)+'，仅可直接回基地、充电或预览。')
        if tail:
            current.append('；'.join(tail))
        self.system='\n'.join(header)
        self.state='\n'.join(current)

    def goals(self):
        if 'outcome' in self.flags:
            mapping={'pickup':'load_and_wait','deliver':'pick_up_and_deliver'}
        elif 'pair' in self.flags:
            mapping={'pickup':'pickup_only','deliver':'pickup_and_deliver'}
        elif 'handoff' in self.flags:
            mapping={'pickup':'load_only'}
        else:
            mapping={'deliver':'pickup_and_deliver'}
        self.descriptions['pickup']='只取货，装载后留在原地待命'
        self.descriptions['deliver']='取货并运送到另一个地点'
        self.alias={new:old for old,new in mapping.items()}
        self.public={mapping.get(k,k):s for k,s in self.public.items()}
        for old,new in mapping.items():
            self.descriptions[new]=self.descriptions[old]
        self.system=self.system.replace('运送用deliver，单独装卸用pickup或unload。',
            '取货后送达用'+mapping.get('deliver','deliver')+'，只装货用'+mapping.get('pickup','pickup')+'，卸货用unload。')

    def movement(self):
        if not all(k in self.public for k in ['navigate','inspect','plan_route']):
            return
        assert 'eligible' not in self.flags
        if self.flags & {'preview','purpose'}:
            self.public={'preview_route' if k=='plan_route' else k:s for k,s in self.public.items()}
            self.alias['preview_route']='plan_route'
            self.descriptions['preview_route']='查看路线，不实际移动'
            self.system=self.system.replace('plan_route','preview_route')
            if 'purpose' in self.flags:
                self.descriptions['navigate']='只到达指定地标，不巡检、不充电'
                self.descriptions['recharge']='前往充电站并充电'
                self.descriptions['inspect']='到达指定地点并巡检'
            return
        if any(self.public[k]['properties']['agent_id']!=self.public['navigate']['properties']['agent_id']
               for k in ('inspect','plan_route')):
            return
        self.modes={'前往':'navigate','巡检':'inspect','预览路线':'plan_route'}
        if 'visit' in self.flags:
            self.modes.pop('预览路线')
        self.route='route' if 'trip' in self.flags else 'visit'
        intro='到达或巡检' if len(self.modes)==2 else '到达、巡检或仅预览路线'
        self.descriptions[self.route]=intro
        if 'coverage' in self.flags:
            points=self.public['inspect']['properties']['sites']['items']['enum']
            self.descriptions[self.route]+='。可巡检地点：'+'、'.join(points)
        orig=self.public['navigate']['properties']
        prop=dict(agent_id=orig['agent_id'],action=dict(type='string',enum=list(self.modes)),sites=orig['sites'])
        if 'trip' in self.flags:
            prop=dict(action=prop['action'],agent_id=prop['agent_id'],sites=prop['sites'])
        spec=dict(type='object',properties=prop,required=list(prop),additionalProperties=False)
        self.public={self.route:spec,**{k:s for k,s in self.public.items() if k not in self.modes.values()}}
        phrase=intro+'用'+self.route+'，充电用recharge，'
        if len(self.modes)==2:
            phrase+='路线预览用plan_route，'
        self.system=self.system.replace('移动用navigate，巡检用inspect，充电用recharge，路线预览用plan_route，',phrase)

    def join(self):
        """Model chooses both source and delivery outcome. Dropping a field is never pickup."""
        if ('pickup' not in self.public or 'deliver' not in self.public or
            self.public['pickup']['properties']['agent_id']!=self.public['deliver']['properties']['agent_id']):
            return
        self.freight='collect' if 'merge' in self.flags else 'deliver'
        self.public={self.freight if k=='deliver' else k:s for k,s in self.public.items() if k!='pickup'}
        self.public[self.freight]['properties']['destination']['enum'].append(WAIT)
        self.descriptions[self.freight]='取货并送达指定地点，只取不送则选原地待命'
        self.system=self.system.replace('运送用deliver，单独装卸用pickup或unload。',
               '取货和配送用'+self.freight+'，只取不送选原地待命，卸货用unload。')

    def now(self,view):
        """Diagnostic of currently executable choices. Does not claim to cover queued steps."""
        for name,schema in list(self.public.items()):
            if name=='UNKNOWN':
                continue
            ids=schema['properties']['agent_id']['enum']
            def allows(label):
                uid=self.devices[label]
                status=view.available(uid)
                if status=='不可用':return False
                if status=='低电量' and name not in ('navigate','plan_route','recharge'):
                    return False
                if name=='unload':
                    return any(i['carrier']==uid for i in view.cargo)
                if name in ('pickup','deliver','collect'):
                    return not view.states[uid]['payload_kg'] and any(
                        i['site'] and not i['carrier'] and fits_payload(view.links[uid][2],i['kg'])
                        for i in view.cargo)
                return True
            ids[:]=[x for x in ids if allows(x)]
            if not ids:
                del self.public[name]

    def packet(self,text):
        p=super().packet(text)
        p['tools']=[dict(type='function',function=dict(name=name,description=self.descriptions[name],parameters=schema))
                    for name,schema in self.public.items()]
        return p

    def decode(self,choice):
        # Work on a copy; the original reply is retained for diagnostics.
        item=deepcopy(choice)
        msg=item['message']
        calls=msg.get('tool_calls')
        if not calls:
            return super().decode(item)
        require(isinstance(calls,list) and item['finish_reason']=='tool_calls' and
                not (msg.get('content') or '').strip(),'需要完整的原生工具调用')
        for call in calls:
            fn=call['function']
            name=fn['name']
            require(call['type']=='function' and name in self.public and isinstance(fn['arguments'],str),
                    '未提供的工具或参数格式错误')
            args=json.loads(fn['arguments'],object_pairs_hook=no_duplicates)
            require(Draft202012Validator(self.public[name]).is_valid(args),'未满足本次公开契约')
            if name in ('UNKNOWN','unsupported') and self.flags & {'item','unlisted'}:
                require(len(calls)==1 and args['target'].strip(),'拒答不可混合派单')
                return {'refusal':REFUSE}
            if (('slot' in self.flags and (REFUSE in args.values() or REFUSE in args.get('sites',[]))) or
                ('agentexit' in self.flags and args.get('agent_id')==REFUSE)):
                require(len(calls)==1,'拒答不可混合派单')
                return {'refusal':REFUSE}
            fn['name']=self.alias.get(name,name)
            if self.route and name==self.route:
                fn['name']=self.modes[args.pop('action')]
                fn['arguments']=json.dumps(args,ensure_ascii=False)
            if self.freight and name==self.freight:
                if args['destination']==WAIT:
                    del args['destination']
                    fn['name']='pickup'
                else:
                    fn['name']='deliver'
                fn['arguments']=json.dumps(args,ensure_ascii=False)
            if self.shipping and name==self.shipping:
                fn['name']=self.outcomes[args.pop('action')]
                fn['arguments']=json.dumps(args,ensure_ascii=False)
        return super().decode(item)
