"""Offline one-shot comparison. Use the production decoder and MCP registry unchanged."""
from copy import deepcopy
import json

from harness_v2.native import Catalog, PLACES, SYSTEM
from layout import SITES
from operations import fits_payload

DECLINE = '无法完整满足、地点未知或要求不清只调用UNKNOWN。'


class Candidate(Catalog):
    @staticmethod
    def _context(view, names):
        places = {PLACES[code]: xy for code, xy in SITES.items() if code != 'BASE'}
        header = [SYSTEM.replace(DECLINE, ''),
                  '地标和坐标(东,北)：' + json.dumps(places, ensure_ascii=False, separators=(',', ':'))]
        inventory = []
        for item in view.cargo:
            owner = item['carrier']
            place = PLACES[item['site']] if item['site'] else names.get(owner, owner)
            inventory.append(f"{item['id']}={item['label']}{item['kg']}kg@{place}")
        state = [' '.join(inventory)]
        ready, low = [], []
        for uid, label in names.items():
            profile, device = view.links[uid][2], view.states[uid]
            mode = '飞行' if profile['can_fly'] else ('地面行驶' if profile.get('roads_only') else profile['kind'])
            limit = ('<' if profile['payload_limit_exclusive'] else '≤') + str(profile['max_payload_kg']) + 'kg'
            tag = uid + '=' + label if label != uid else label
            header.append(f"{tag} {mode} 载重{limit} 基地={profile.get('home_m', [0, 0])[:2]}")
            pos = device.get('position_m')
            location = str([round(x, 1) for x in pos]) if pos else '未知'
            status = view.available(uid)
            if status == '空闲':
                ready.append(label)
            if status == '低电量':
                low.append(label)
            allowed = [i['id'] for i in view.cargo if i['site'] and not i['carrier']
                       and not device['payload_kg'] and fits_payload(profile, i['kg'])]
            cargo = f"已载{device['payload_kg']}kg 可装=" + (','.join(allowed) or '无')
            state.append(f"{label} {status} 电量{round(device['sim_battery_pct'])}% 位置{location} {cargo}")
        state.append('可出发设备：' + ('、'.join(ready) or '无'))
        if low:
            state.append('低电量设备：' + '、'.join(low) + '，仅可直接回基地、充电或预览。')
        state.append(DECLINE)
        return '\n'.join(header), '\n'.join(state)

    def packet(self, text):
        # Let the model name an unregistered location. The source schemas are still
        # used by Catalog.decode and reject it without substituting any other place.
        packet = deepcopy(super().packet(text))
        for tool in packet['tools']:
            fields = tool['function']['parameters']['properties']
            if 'sites' in fields:
                fields['sites']['items'] = {'type': 'string'}
        return packet
