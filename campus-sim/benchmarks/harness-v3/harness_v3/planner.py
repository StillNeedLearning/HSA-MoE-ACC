"""Plan one request without calling physical devices. No draft can be dispatched."""
import asyncio
from dataclasses import dataclass, field
import time

from harness_v2.devices import SKILLS, check_call
from harness_v2.validation import authorize
from parallel import Rejected, require

from .decomposition import steps, EXPERIMENTS
from .graph import Dependencies
from .questions import Context, options


@dataclass
class Result:
    status: str = "failed"
    reason: str = ""
    calls: list = field(default_factory=list)
    parents: dict = field(default_factory=dict)
    trace: list = field(default_factory=list)


class Refusal(Exception):
    pass


VERDICTS = ("PASS", "MISSING", "EXTRA", "WRONG", "UNSURE")


def order_question(ctx, calls, i, j, parents):
    return ctx.make("ORDER", calls,
                    f"动作{i}和{j}的关系？{i}必须先完成答BEFORE，{j}必须先完成答AFTER，"
                    "互不等待答FREE。",
                    options(["BEFORE", "AFTER", "FREE"]), parents=parents)


def review_question(ctx, calls, parents):
    return ctx.make("REVIEW", calls,
                    "独立核对原话、完整计划与先后。准确且完整答PASS，漏项MISSING，多做EXTRA，"
                    "错误WRONG，不确定UNSURE。",
                    options(VERDICTS), parents=parents)


async def fill_action(ctx, calls, choice, ask, variant):
    uid, skill = choice.split()
    args = {}
    call = dict(agent_id=uid, tool=skill, args=args)
    fields = SKILLS[skill].fields
    groups = [fields] if variant == "B" and fields else [(key,) for key in fields]
    for group in groups:
        question, values = ctx.fill(calls, call, group)
        words = (await ask(question)).split(" ")
        if group == ("sites",):
            require(all(w in values["sites"] for w in words), "未声明的目的地")
            args["sites"] = words
        else:
            require(len(words) == len(group), "参数数量错误")
            for key, value in zip(group, words):
                require(value in values[key], "未声明的参数")
                args[key] = value
    return call


async def plan(text, observe, answer, *, variant="B", preview_only=False, timeout=120, strategy=None):
    """observe() supplies a fresh snapshot. answer(Question) returns exactly one reply."""
    if variant not in ("B", "C"):
        raise ValueError("variant must be B or C")
    if strategy is not None and strategy not in EXPERIMENTS:
        raise ValueError("unknown decomposition strategy")
    result = Result()

    async def ask(q):
        item = {"stage": q.stage, "question": q.prompt}
        result.trace.append(item)
        start = time.monotonic()
        try:
            raw = await answer(q)
        finally:
            item["ms"] = round((time.monotonic() - start) * 1000, 1)
        require(isinstance(raw, str) and 0 < len(raw) <= 4096, "无效回答")
        item["answer"] = raw
        if raw == "UNKNOWN":
            raise Refusal(q.stage)
        return raw

    try:
        async with asyncio.timeout(timeout):
            view = await observe()
            ctx = Context(view, text, preview_only)
            calls = []
            async for step, choice in steps(ctx, calls, ask, strategy):
                if choice is None:
                    question, allowed = step.next_action(calls if strategy is None else [])
                    choice = await ask(question)
                    require(choice in allowed, "非法动作或空计划")
                    if choice == "END":
                        break
                call = await fill_action(step, calls, choice, ask, variant)
                check_call(call, view.links)
                calls.append(call)
                if strategy is not None:
                    result.trace[-1].setdefault("draft_actions", []).append(call)
                ctx.record(call)

            graph = Dependencies(calls)
            for i, j in graph.undecided():
                q = order_question(ctx, calls, i, j, graph.parents)
                graph.relate(i, j, await ask(q))

            verdict = await ask(review_question(ctx, calls, graph.parents))
            require(verdict in VERDICTS, "非法审核结果")
            if verdict != "PASS":
                result.status, result.reason = "veto", verdict
                return result
            current = await observe()
            require(all(c["agent_id"] not in current.busy for c in calls), "设备忙，离线原型不能排队")
            authorize({"tasks": calls}, current)
            result.parents = {i: sorted(prev) for i, prev in graph.parents.items()}
            result.calls = calls
            result.status = "preview" if calls[0]["tool"] == "plan_route" else "planned"
    except Refusal as exc:
        result.status = "veto" if str(exc) == "REVIEW" else "refused"
        result.reason = f"{exc} UNKNOWN"
    except Rejected as exc:
        result.status, result.reason = "blocked", str(exc)
    except TimeoutError:
        result.reason = "整单超时"
    except (ValueError, KeyError, TypeError, OSError) as exc:
        result.reason = str(exc)
    return result
