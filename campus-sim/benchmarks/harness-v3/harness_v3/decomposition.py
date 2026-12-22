"""Offline alternatives for deciding *which requirement* to plan next.

Only the model writes subgoals. The controller parses the envelope, never
matches or splits the user's words. Nothing here has an execution handle.
"""
from copy import copy
import json

from harness_v2.devices import MAX_STEPS
from parallel import require
from .questions import Question, VERBS, literal, options


STRATEGIES = ("split", "remaining", "per_device")
EXPERIMENTS = (*STRATEGIES, "skeleton")
RULES = ("每项写成一句独立的中文短指令，写清设备、动作、对象及限制。每项只做一件事。"
         "同设备同动作连续多个地点写在一项，取货并送达算一项。保持顺序，禁止补充任务。"
         "只输出短指令组成的JSON数组。整单无法满足只答UNKNOWN。")


def question(ctx, calls, strategy, uid=None):
    limit = len(ctx.links) * MAX_STEPS
    if strategy == "split":
        task = "把整条指令拆成所有需要安排的动作，不能漏掉并行或后续动作。"
    elif strategy == "remaining":
        limit = 1
        task = "对照已安排的动作，写出用户还缺的第一项具体要求。禁止重复已安排的动作。没有遗漏答[]。"
    elif strategy == "per_device":
        limit = MAX_STEPS
        task = f"仅列出{ctx.names[uid]}承担的全部动作。别把其他设备的任务也算进来。该设备没有任务答[]。"
    else:
        raise ValueError(strategy)
    # Strict, short strings. No line breaks, tag injection or nested JSON.
    rule = r'"[" item'
    if limit > 1:
        rule += ' ("," " "? item){0,' + str(limit - 1) + '}'
    rule += ' "]"'
    if strategy != "split":
        rule += ' | "[]"'
    rule += '\n' + r'item ::= "\"" [一-鿿a-zA-Z0-9] [^"\\<>\x00-\x1f]{0,63} "\""'
    system = "你负责整理用户指令。" + task + RULES
    if ctx.preview:
        system += "仅允许预览。"
    if strategy == "per_device":
        system += "\n设备 " + " ".join(
            f"{ctx.names[u]}({ctx.level[u]}，电量{ctx.states[u]['sim_battery_pct']:g}%)"
            for u in sorted(ctx.links))
    if calls:
        system += "\n已安排 " + " / ".join(ctx.row(i, c) for i, c in enumerate(calls, 1))
    return Question(strategy.upper(), system, "用户指令 " + ctx.raw, task,
                    'root ::= "UNKNOWN" | ' + rule + "\n", 96 if limit == 1 else 192)


def parse(raw, maximum):
    try:
        items = json.loads(raw)
    except (ValueError, RecursionError):
        items = None
    require(isinstance(items, list) and len(items) <= maximum and
            all(isinstance(s, str) and 0 < len(s) <= 64 and s[0].isalnum() and
                not any(c in '"\\<>' or ord(c) < 32 for c in s) for s in items),
            "子任务列表格式无效或过长")
    return items


def focus(ctx, calls, task, uid=None):
    # Retain the whole user request and projected facts. Only scope the menu
    # to a model-assigned device in the per-device experiment.
    step = copy(ctx)
    step.pairs = [(u, name) for u, name in ctx.pairs
                  if (uid is None or u == uid)
                  and sum(c["agent_id"] == u for c in calls) < MAX_STEPS]
    step.raw += "\n本次只处理这一项 " + literal(task)
    return step


async def skeleton(ctx, ask, maximum):
    labels = {ctx.names[u] + VERBS[s]: f"{u} {s}" for u, s in ctx.pairs}
    require(labels and len(labels) == len(ctx.pairs), "无可用动作或显示名重复")
    prompt = ("从可用动作中选出完成用户要求的最短动作序列。只写设备和动作，不填参数。"
              "并行的也分别列出。同设备同技能连续多地点只选一次。"
              "输出JSON数组，无法完整满足答UNKNOWN。可用动作：" + "、".join(labels))
    rule = '\"[\" item (\",\" \" \"? item){0,' + str(maximum-1) + '} \"]\"\nitem ::= '
    rule += options(literal(word) for word in labels)
    tasks = parse(await ask(ctx.make("SKELETON", [], prompt, rule, limit=128)), maximum)
    require(all(t in labels for t in tasks), "未声明的动作")
    return [labels[t] for t in tasks]


async def steps(ctx, calls, ask, strategy):
    """Yield one focused context per action, using the caller's live draft."""
    maximum = len(ctx.links) * MAX_STEPS
    if strategy is None:  # original V3 continuation question
        while True:
            yield ctx, None
    elif strategy == "skeleton":
        for choice in await skeleton(ctx, ask, maximum):
            uid, _ = choice.split()
            require(sum(c["agent_id"] == uid for c in calls) < MAX_STEPS, "单机任务步数过多")
            yield ctx, choice
    elif strategy == "split":
        tasks = parse(await ask(question(ctx, [], strategy)), maximum)
        for task in tasks:
            yield focus(ctx, calls, task), None
    elif strategy == "remaining":
        yield ctx, None  # identical opening move to original V3
        while True:
            tasks = parse(await ask(question(ctx, calls, strategy)), 1)
            if not tasks:
                break
            require(len(calls) < maximum, "子任务超出整单容量")
            yield focus(ctx, calls, tasks[0]), None
    elif strategy == "per_device":
        # Ask all agents about the same initial state before filling any slots.
        assigned = []
        for uid in sorted(ctx.links):
            tasks = parse(await ask(question(ctx, [], strategy, uid)), MAX_STEPS)
            assigned.extend((uid, task) for task in tasks)
        for uid, task in assigned:
            yield focus(ctx, calls, task, uid), None
    else:
        raise ValueError(strategy)
    require(calls, "没有分配任何动作")
