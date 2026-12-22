"""One self-contained prompt per decision. Never inspect the instruction to select options."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import json

from harness_v2.devices import capabilities, MAX_STEPS, SKILLS
from harness_v2.native import PLACES, role
from harness_v2.validation import project
from layout import SITES
from parallel import require


VERBS = {"navigate": "前往", "inspect": "巡检", "plan_route": "预览路线",
         "deliver": "配送", "pickup": "取货待命", "unload": "卸货", "recharge": "充电"}
FIELDS = {"sites": "目的地", "source": "取货地", "destination": "送达地", "cargo_id": "货号"}


@dataclass(frozen=True)
class Question:
    stage: str
    system: str
    user: str
    prompt: str
    grammar: str
    limit: int
    labels: tuple = ()
    fields: tuple = ()


def literal(s):
    return json.dumps(s, ensure_ascii=False)


def options(values):
    return " | ".join(map(literal, values))


def display(key, value):
    if key == "sites":
        return "→".join(PLACES[v] for v in value)
    return value if key == "cargo_id" else PLACES[value]


class Context:
    def __init__(self, view, text, preview):
        require(isinstance(text, str) and text.strip(), "指令为空")
        self.raw = literal(text)
        self.preview = preview
        self.links = view.links
        self.cargo = deepcopy(view.cargo)
        self.states = deepcopy(view.states)
        self.level = {u: view.available(u) for u in self.links}
        for state in self.states.values():
            state["cargo"] = self.cargo
        kinds = {uid: role(link[2]) for uid, link in self.links.items()}
        counts = Counter(kinds.values())
        self.names = {uid: k if counts[k] == 1 else uid for uid, k in kinds.items()}
        require(len(set(self.names.values())) == len(self.names), "设备名称冲突")
        self.pairs = [(uid, name) for uid in sorted(self.links)
                      for name in capabilities(self.links[uid])
                      if self.level[uid] != "不可用" and (not preview or name == "plan_route")]
        self.places = " ".join(f"{PLACES[key]}{xy}"
                               for key, xy in SITES.items() if key != "BASE")
        self.initial = self.facts("REVIEW")

    def row(self, number, call):
        fields = [FIELDS[k] + "=" + display(k, v) for k, v in call["args"].items()]
        return " ".join([str(number), self.names[call["agent_id"]], VERBS[call["tool"]], *fields])

    def record(self, call):
        uid = call["agent_id"]
        project(self.states[uid], uid, call["tool"], call["args"])

    def facts(self, stage):
        rows = []
        if stage != "ORDER":
            for uid in sorted(self.links):
                profile = self.links[uid][2]
                limit = "<" if profile["payload_limit_exclusive"] else "≤"
                state = self.states[uid]
                rows.append(f"{self.names[uid]} 载重{limit}{profile['max_payload_kg']}kg "
                            f"基地{profile.get('home_m', [0, 0])[:2]} 初始{self.level[uid]} "
                            f"初始位置{(state['position_m'] or [])[:2]} 电量{state['sim_battery_pct']:g}%")
            rows.append("库存 " + " ".join(
                f"{item['id']}={item['label']}{item['kg']:g}kg@{self.names[item['carrier']] if item['carrier'] else PLACES[item['site']]}"
                for item in self.cargo))
        return rows

    def make(self, stage, calls, question, rule, *, parents=None, limit=32, labels=(), fields=()):
        header = ["你是园区调度员。遵守用户限制，无法满足答UNKNOWN。",
                  "仅预览，禁止移动。" if self.preview else "可按需分配多台设备。",
                  "地标(东,北) " + self.places + " 基地指各自的基地"]
        if stage == "NEXT" and not calls:
            names = {skill: [self.names[uid] for uid, name in self.pairs if name == skill]
                     for skill in SKILLS}
            header += ["只调用一项工具，只选设备和动作。移动用navigate，巡检用inspect，"
                       "充电用recharge，路线预览用plan_route，运送用deliver，单独装卸用pickup或unload。"
                       "地点未知、超载或无法完整满足时调用UNKNOWN。低电只能回基地、充电或预览。",
                       "<tools>\n" + literal({k: v for k, v in names.items() if v}) + "\n</tools>"]
        if stage == "REVIEW":
            header += [" ".join(VERBS[k] + "=" + s.description for k, s in SKILLS.items()
                                if any(k == skill for _, skill in self.pairs)),
                       "低电只能预览、回基地或充电。充电后可继续。未要求不要自行充电或返航。"]
        draft = [self.row(i, call) for i, call in enumerate(calls, 1)]
        facts = ["初始事实", *self.initial] if stage == "REVIEW" else self.facts(stage)
        if calls and stage in ("NEXT", "FILL"):
            facts.insert(0, "假设已安排动作成功后的库存与充电状态，未扣行驶耗电")
        evidence = facts + (["已安排(未执行) " + " / ".join(draft)] if calls else [])
        if parents is not None:
            edges = [f"{p}→{i}" for i, deps in parents.items() for p in sorted(deps)]
            evidence.append("已定先后 " + (",".join(edges) or "无"))
        user = "用户指令 " + self.raw
        # The opening tool request is already in the system message.
        if stage != "NEXT" or calls:
            user += "\n" + question
        return Question(stage, "\n".join([*header, *evidence]), user, question,
                        'root ::= "UNKNOWN" | ' + rule + "\n", limit, labels, fields)

    def next_action(self, calls):
        pairs = [(uid, name) for uid, name in self.pairs
                 if sum(c["agent_id"] == uid for c in calls) < MAX_STEPS]
        menu = [uid + " " + name for uid, name in pairs]
        if calls:
            menu.append("END")
        require(menu, "无可用技能")
        if calls:
            brief = "已安排的任务是否覆盖了用户的全部要求？完整答是，遗漏答否并给出缺少的设备和动作。"
            labels = {"否，" + self.names[uid] + VERBS[name]: uid + " " + name for uid, name in pairs}
            labels["是"] = "END"
        else:
            brief = "只调用一个工具，选第一项动作和设备。"
            labels = {f"<tool_call>\n<function={name}>\n<parameter=agent_id>\n"
                      f"{self.names[uid]}\n</parameter>\n</function>\n</tool_call>": uid + " " + name
                      for uid, name in pairs}
        require(len(labels) == len(menu), "动作名称冲突")
        if not calls:
            labels["<tool_call>\n<function=UNKNOWN>\n</function>\n</tool_call>"] = "UNKNOWN"

        return self.make("NEXT", calls, brief, options(labels), labels=tuple(labels.items()),
                         limit=32 if calls else 64), menu

    def fill(self, calls, call, fields):
        uid, skill = call["agent_id"], call["tool"]
        properties = self.links[uid][1][skill].inputSchema["properties"]
        values, rules = {}, []
        for field in fields:
            spec = properties[field]
            if field == "sites":
                choices = list(spec["items"]["enum"])
                if skill in ("navigate", "plan_route") and "BASE" not in choices:
                    choices.append("BASE")
            else:
                choices = list(spec["enum"])
            require(choices and all(v and not any(ch.isspace() for ch in v) and v != "UNKNOWN"
                                    for v in choices), "参数候选为空或含歧义")
            values[field] = choices
            names = choices if field == "cargo_id" else [PLACES[v] for v in choices]
            require(len(set(names)) == len(choices) and all("，" not in v and v != "UNKNOWN"
                    for v in names), "参数显示名存在歧义")
            rule = "(" + options(names) + ")"
            if field == "sites":
                rule += ' ("，" ' + rule + '){0,15}'
            rules.append(rule)
        prompt = f"当前任务 {self.row(len(calls)+1, call)}。"
        if fields == ("sites",):
            prompt += "用户指定的目的地是哪里？只写本项需要的地名，按顺序用逗号分隔，禁止添加途经点。"
        else:
            prompt += "请依次填写" + "，".join(FIELDS[k] for k in fields) + "。只写对应值，用逗号分隔。"
        return self.make("FILL", calls, prompt, ' "，" '.join(rules),
                         limit=160 if "sites" in fields else 64,
                         fields=tuple((key, tuple(vals)) for key, vals in values.items())), values
