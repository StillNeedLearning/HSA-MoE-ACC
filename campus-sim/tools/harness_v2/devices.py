"""Trusted business vocabulary. Transport-only commands never enter the prompt."""
from dataclasses import dataclass
import json
from jsonschema import Draft202012Validator
from layout import SITES, POINTS, INVENTORY
from parallel import require


@dataclass(frozen=True)
class Skill:
    fields: tuple
    description: str
    route: bool = False


MAX_STEPS = 4

SKILLS = {
    'navigate': Skill(('sites',), '前往地标', True),
    'inspect': Skill(('sites',), '巡检到点', True),
    'deliver': Skill(('cargo_id','source','destination'), '取货并送达'),
    'recharge': Skill((), '去充电站补能'),
    'pickup': Skill(('cargo_id','source'), '只取货并待命'),
    'unload': Skill(('cargo_id','destination'), '只送出已装货物'),
    'plan_route': Skill(('sites',), '仅预览路线', True),
}


def capabilities(link):
    return tuple(k for k in SKILLS if k in link[1])


def check_call(call, links):
    require(isinstance(call, dict) and set(call)=={'agent_id','tool','args'}, '任务字段错误')
    uid, tool, args = call['agent_id'], call['tool'], call['args']
    require(isinstance(uid,str) and uid in links, '设备未注册')
    require(isinstance(tool,str) and tool in capabilities(links[uid]), '设备未授权此技能')
    require(isinstance(args,dict) and set(args)==set(SKILLS[tool].fields),'参数字段错误')
    schema = links[uid][1][tool].inputSchema
    sites = args.get('sites',[])
    if 'sites' in args:
        require(isinstance(sites,list) and 1<=len(sites)<=16,'目的地数量无效')
        require(all(a!=b for a,b in zip(sites,sites[1:])), '地标连续重复')
        if 'BASE' in sites:
            require(tool in ('navigate','plan_route') and sites[-1]=='BASE'
                    and 'BASE' not in sites[:-1],'基地只能作为导航或预览终点')
            if len(sites)==1:
                return
            args={'sites':sites[:-1]}
    require(Draft202012Validator(schema).is_valid(args),'参数不符合设备契约')
    if tool=='deliver':
        require(args['source']!=args['destination'], '取送地点重复')


def transport(call,link):
    """Translate a checked business call to start_trip arguments and its return leg."""
    tool=call['tool']
    sites=call['args'].get('sites',[])
    if sites==['BASE']:
        action='plan_route' if tool=='plan_route' else ('fly' if link[2]['can_fly'] else 'drive')
        return dict(call,tool=action,args={'sites':['BASE']}),False
    if sites[-1:]==['BASE']:
        return dict(call,args={'sites':sites[:-1]}),True
    return call,False


def grammar(links):
    """GBNF for the local inference adapter. Independent semantic validation is mandatory."""
    def enum(values):
        return ' | '.join(json.dumps(v) for v in values)
    dest = [s for s in SITES if s!='BASE']
    rules = ['root ::= "UNKNOWN" | task ("\\n" task){0,'+str(len(links)-1)+'}',
             'site ::= '+enum(dest), 'point ::= '+enum(POINTS), 'cargo ::= '+enum(INVENTORY)]
    if len(links)==1:
        rules[0]='root ::= "UNKNOWN" | task'
    rules[0] += r' ("\n")?'
    choices=[]
    for i,uid in enumerate(sorted(links)):
        actions=[]
        for tool in capabilities(links[uid]):
            desc=SKILLS[tool]
            token=json.dumps(tool)
            if desc.route:
                typ='point' if tool=='inspect' else 'site'
                if typ=='site':
                    token+=' (" BASE" | " " site (" " site){0,14} (" " site | " BASE")?)'
                else:
                    token+=f' " " {typ} (" " {typ}){{0,15}}'
            else:
                token+=''.join(' " " '+('cargo' if k=='cargo_id' else 'site') for k in desc.fields)
            actions.append(token)
        rules.append(f'action{i} ::= '+ ' | '.join(actions))
        choices.append(json.dumps(uid+' ')+f' action{i} (" ; " action{i}){{0,{MAX_STEPS-1}}}')
    return '\n'.join([*rules,'task ::= '+ ' | '.join(choices)])+'\n'
