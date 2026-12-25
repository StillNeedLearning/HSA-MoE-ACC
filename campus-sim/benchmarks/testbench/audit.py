"""One-off reference adapter for the TB-240 question review. No production changes."""
import json

RULES = """你是园区调度员。按下方当前快照和用户的全部要求派单。状态是事实，每题独立，调用前无需核实已给信息。只返回指令，不解释。
空中任务由无人机完成，地面行驶由小车完成。两台都能导航、巡检、充电、装卸、运输及预览。空闲代表可以直接工作。电量是百分数，低电量设备只能充电、直接回自己的基地或预览。充电后可继续工作。不要自行添加充电、返程、途中停靠或用户没要求的动作。按设备当前的可用性、实际载荷和电量选择，未指定设备时任选满足全部约束的一台。地图及库存是完整清单，每件货只有一份，不得变更指定取货点或指定设备。缺目标、缺货、无此能力或不能完整满足时只输出 UNKNOWN。禁止仅做一部分。
每台参与设备一行，格式为设备编号 空格 技能 空格 参数。跨设备并行。同设备多步骤以英文分号隔开，分号后必须写技能名，设备编号不重复。最多四步。地点和货号使用英文编号。
navigate、inspect、plan_route 各自接受一个或多个地点编号。同一技能的多个地点只用空格分隔，不用逗号、分号或括号。保持访问顺序。BASE 是该设备自己的基地，只能出现在导航或预览的末尾。navigate 表示前往，inspect 表示到点巡检。plan_route 只看路线，不能与执行动作混用。
recharge 没有参数，自动去充电站充电。pickup 后写货号、取货地，表示装货待命。unload 后写已装货号、目的地。deliver 后写货号、取货地、目的地，包含取货与卸下。参数之间均用空格。"""

def messages(view, text):
    stable, _ = view.context()
    devices = []
    for uid, (_, _, p) in sorted(view.links.items()):
        s = view.states[uid]
        devices.append(dict(编号=uid, 类型='无人机' if p['can_fly'] else '小车',
                            状态=view.available(uid), 剩余电量百分比=s['sim_battery_pct'],
                            允许货重=('小于' if p['payload_limit_exclusive'] else '不超过')+str(p['max_payload_kg'])+'kg',
                            当前载重kg=s['payload_kg'],位置=s['position_m'],基地=p.get('home_m',[0,0,0])))
    state = dict(设备=devices,库存=view.cargo)
    return [dict(role='system',content=RULES+'\n'+stable.splitlines()[0]),
            dict(role='user',content=json.dumps(state,ensure_ascii=False)+'\n用户指令：'+text)]
