"""Trusted local IF-MCP roster. Device capabilities come from MCP, never from the browser."""
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache
import json
import os
from pathlib import Path

from jsonschema import Draft202012Validator

from device_id import DEVICE_ID, DRONE
import mcp_contract as air
import rover_contract as road
from parallel import require
from rover_drive import parking

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / 'devices.json'
MODES = ('dry-run','sitl')
KINDS = {air.PROFILE['kind']:air, road.PROFILE['kind']:road}
ID = {'type':'string','pattern':f'^{DEVICE_ID}$'}
ENTRY = air.obj({
    'id':ID,
    'server':{'type':'string','pattern':'^[a-z][a-z0-9-]{0,30}-mcp$'},
    'modes':{'type':'array','minItems':1,'uniqueItems':True,'items':{'enum':list(MODES)}},
    'home_xy':{'type':'array','minItems':2,'maxItems':2,'items':{'type':'number'}}
},['id','server','modes'])
CONFIG = air.obj({'version':{'const':1},'devices':{'type':'array','maxItems':16,'items':ENTRY}},
                 ['version','devices'])
CONFIG_CHECK = Draft202012Validator(CONFIG)


@dataclass(frozen=True)
class Device:
    id: str
    server: str
    modes: tuple
    home_xy: tuple | None = None

    def parameters(self, mode):
        from mcp import StdioServerParameters
        require(mode in self.modes, '设备未启用此后端')
        program = ROOT / self.server
        require(program.is_file() and program.resolve().parent == ROOT, '设备启动器不存在或不在项目根目录')
        args = ['--backend',mode,'--agent-id',self.id]
        if self.home_xy:
            args += ['--home-xy',*map(str,self.home_xy)]
        return StdioServerParameters(command=str(program),args=args,
                                     env={'HSA_SCENARIO':os.getenv('HSA_SCENARIO','campus')})


def unique(pairs):
    data = dict(pairs)
    require(len(data)==len(pairs),'JSON 字段重复')
    return data


def load(path=DEFAULT,*,validate_launchers=True):
    data = json.loads(path.read_text(),object_pairs_hook=unique)
    require(CONFIG_CHECK.is_valid(data),'设备清单格式不正确')
    devices = {}
    homes = set()
    for item in data['devices']:
        uid = item['id']
        require(uid not in devices,'设备编号重复')
        home = tuple(item['home_xy']) if 'home_xy' in item else None
        device = Device(uid,item['server'],tuple(item['modes']),home)
        require('\n' not in uid + device.server,'设备编号或启动器不合法')
        if device.server == 'rover-mcp':
            for mode in device.modes:
                xy = parking(mode,uid,home)
                require((mode,xy) not in homes,'车位重复')
                homes.add((mode,xy))
        if device.server == 'drone-mcp':
            require(uid == DRONE and home is None,'当前只有一台 X500')
        if validate_launchers:
            for mode in device.modes:
                device.parameters(mode)
        devices[uid] = device
    return devices


def profile_schema(spec):
    fields = {k:{'const':v} for k,v in spec.PROFILE.items()}
    fields.update(agent_id=ID,backend={'enum':list(MODES)},
                  state_uri={'type':'string','pattern':f'^agent://{DEVICE_ID}/state$'})
    if 'home_m' in fields:
        fields['home_m']={'type':'array','minItems':3,'maxItems':3,'items':{'type':'number'}}
    return air.obj(fields,fields.keys())


def export():
    # The wire schema can be reused for every instance. Cross-field equality is checked on discovery.
    def generic(schema):
        return dict(schema,properties=dict(schema['properties'],agent_id=ID))
    return dict(CONFIG, **{'$schema':'https://json-schema.org/draft/2020-12/schema',
        '$defs':{kind:{'$defs':{
            'profile':profile_schema(spec),'state':generic(spec.STATE),'ack':generic(spec.ACK),
            'route':generic(spec.ROUTE),**{name:params for name,(_,params) in spec.TOOLS.items()}
        }} for kind,spec in KINDS.items()}})


def discover(device,mode,listed,resources):
    tools = {t.name:t for t in listed}
    require(len(tools)==len(listed) and 'task_status' in tools,'缺少状态工具或工具名重复')
    profile = (tools['task_status'].meta or {}).get('hsa/device')
    require(isinstance(profile,dict) and profile.get('kind') in KINDS,'设备类型不受支持')
    spec = KINDS[profile['kind']]
    uri = f'agent://{device.id}/state'
    require(Draft202012Validator(profile_schema(spec)).is_valid(profile)
            and profile['agent_id']==device.id and profile['backend']==mode
            and profile['state_uri']==uri,'设备身份、能力或后端校验失败')
    if spec is road:
        home = device.home_xy or road.HOME
        require(profile.get('home_m')==[*home,0],'设备车位与清单不一致')
    else:
        require(device.home_xy is None,'该设备不支持自定义车位')
    require(any(str(r.uri)==uri and r.mimeType=='application/json' for r in resources),'未发现状态资源')
    require(spec.TOOLS.keys() <= tools.keys(),'缺少必要设备工具')
    for name,(_,params) in spec.TOOLS.items():
        t = tools[name]
        require((t.meta or {}).get('hsa/device')==profile and t.inputSchema==params and
                t.outputSchema==air.bind_schema(spec.output_schema(name),device.id),'设备工具契约不匹配')
    # Never promote extra tools or untrusted server prose into the model's action space.
    return {name:tools[name] for name in spec.TOOLS},profile


@asynccontextmanager
async def connect_device(device,mode):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    async with stdio_client(device.parameters(mode)) as (reader,writer):
        async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=10)) as session:
            await session.initialize()
            tools,profile = discover(device,mode,(await session.list_tools()).tools,
                                     (await session.list_resources()).resources)
            yield session, tools, profile


@asynccontextmanager
async def fleet(mode,path=DEFAULT):
    async with AsyncExitStack() as stack:
        links = {}
        for uid,device in load(path).items():
            if mode in device.modes:
                links[uid] = await stack.enter_async_context(connect_device(device,mode))
        require(links,'此后端没有注册设备')
        yield links


@lru_cache(maxsize=64)
def state_check(kind,uid):
    return Draft202012Validator(air.bind_schema(KINDS[kind].STATE,uid))


async def state_of(session,profile):
    response = await session.read_resource(profile['state_uri'])
    require(len(response.contents)==1 and str(response.contents[0].uri)==profile['state_uri'],'状态来源不匹配')
    data = json.loads(response.contents[0].text,object_pairs_hook=unique)
    json.dumps(data,allow_nan=False)
    require(state_check(profile['kind'],profile['agent_id']).is_valid(data)
            and data['backend']==profile['backend'],'状态校验失败')
    return data


if __name__=='__main__':
    print(json.dumps(export(),indent=2))
