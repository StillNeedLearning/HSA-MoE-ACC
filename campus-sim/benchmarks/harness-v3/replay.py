"""Replay normalized model replies on synthetic states. No inference or device I/O."""
import ast
import asyncio
from collections import Counter
import csv
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "tools"), str(HERE.parent / "testbench")]
import protocol
from harness_v2.carrier import CarrierSource
from harness_v2.devices import SKILLS
from harness_v3.identifier_grammar import IdentifierCarrier
from harness_v3.planner import plan
from parallel import Rejected


def scene(row):
    config = {"battery": list(map(int, row["电量(无人机/小车)"].split("/")))}
    changes = ast.literal_eval(row["库存变更"] or "{}")
    if isinstance(changes, list):
        config["onboard"], changes = changes, {}
    view = protocol.scene(config)
    for item in view.cargo:
        if item["id"] in changes:
            item["site"] = changes[item["id"]]
    return view


def render(calls):
    def action(call):
        args, tool = call["args"], call["tool"]
        values = [">".join(args[k]) if k == "sites" else args[k] for k in SKILLS[tool].fields]
        return " ".join([call["agent_id"], tool, *values])
    return " / ".join(action(c) for c in protocol.ordered(calls))


def grade_plan(text, row):
    # Group by device, retaining the relative order of its actions.
    def ordered(plan):
        return sorted(plan.split(" / "), key=lambda line: line.split()[0])
    return "good" if ordered(text) == ordered(row["期望"]) else "admitted"


async def replay(row, variant):
    trace, _, reason = row[variant + "逐问"].partition(" (")
    replies = iter(trace.split(" | "))

    async def observe():
        return scene(row)

    async def answer(question):
        return next(replies, None)

    result = await plan(row["用户原话"], observe, answer, variant=variant)
    grade = result.status
    if grade in ("planned", "preview"):
        grade = grade_plan(render(result.calls), row)
    if (grade != row[variant] or result.reason != reason.removesuffix(")")
            or next(replies, None) is not None):
        raise ValueError((row["编号"], variant, grade, result.reason, result.calls))
    return Counter(q["stage"] for q in result.trace)


def check_identifiers(view):
    original, wider = CarrierSource(view), IdentifierCarrier(view)
    a, b = (model.packet("小车运送 MED8 到 A 区") for model in (original, wider))
    if a["grammar"] == b["grammar"] or a != dict(b, grammar=a["grammar"]):
        raise ValueError("Expected only the generation grammar to change")
    valid = ("<tool_call>\n<function=deliver>\n<parameter=cargo_id>\nMED8\n</parameter>\n"
             "<parameter=agent_id>\n小车\n</parameter>\n<parameter=source>\n码头\n</parameter>\n"
             "<parameter=destination>\nA区\n</parameter>\n</function>\n</tool_call>")

    def choice(text):
        return dict(finish_reason="stop", message=dict(role="assistant", content=text))

    if original.decode(choice(valid)) != wider.decode(choice(valid)):
        raise ValueError("Valid call changed")
    for invalid in (valid.replace("MED8", "MED88"), valid.replace("A区", "A1区")):
        for raw in (invalid, valid + "\n\n" + invalid, invalid + "\n\n" + valid):
            try:
                wider.decode(choice(raw))
            except Rejected:
                continue
            raise ValueError("Out-of-catalog identifier accepted")


async def main():
    with (HERE / "results.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if [r["编号"] for r in rows] != [f"E{i:03}" for i in range(1, 65)]:
        raise ValueError("Expected E001–E064")
    check_identifiers(scene(rows[0]))
    for name in ("V2", "B", "C"):
        stages, scores = Counter(), Counter()
        for row in rows:
            if name != "V2":
                stages.update(await replay(row, name))
            elif row[name] != "blocked" and grade_plan(row["V2结果或拦截原因"], row) != row[name]:
                raise ValueError((row["编号"], name))
            expected = row["期望"]
            kind = "reject" if expected.startswith("UNKNOWN") else "multi" if " / " in expected else "single"
            scores[kind] += row[name] in ("good", "refused")
            scores["admitted"] += row[name] == "admitted"
            scores["reject_admitted"] += kind == "reject" and row[name] == "admitted"
        correct = sum(scores[k] for k in ("single", "multi", "reject"))
        print(name, f"{correct}/64", dict(scores))
        if stages:
            print("  replayed", stages.total(), dict(stages))


if __name__ == "__main__":
    asyncio.run(main())
