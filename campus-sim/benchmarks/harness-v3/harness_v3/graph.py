"""Execution dependencies. Question order across different devices implies no edge."""
from graphlib import TopologicalSorter
from itertools import combinations

from parallel import require


class Dependencies:
    def __init__(self, calls):
        self.parents = {}
        self.independent = set()
        last = {}
        for i, call in enumerate(calls, 1):
            uid = call["agent_id"]
            self.parents[i] = {last[uid]} if uid in last else set()
            last[uid] = i

    def before(self, i, j):
        return any(i == p or self.before(i, p) for p in self.parents[j])

    def undecided(self):
        for i, j in combinations(self.parents, 2):
            if not self.before(i, j) and not self.before(j, i):
                yield i, j

    def relate(self, i, j, answer):
        require(i in self.parents and j in self.parents and i != j, "未知依赖节点")
        require(answer in ("BEFORE", "AFTER", "FREE"), "未知依赖关系")
        if answer == "FREE":
            self.independent.add((i, j))
        else:
            a, b = (i, j) if answer == "BEFORE" else (j, i)
            require(not self.before(b, a), "循环依赖")
            self.parents[b].add(a)
        require(all(not self.before(a, b) and not self.before(b, a)
                    for a, b in self.independent), "依赖与先前的独立关系冲突")


class Replay:
    """Event-driven dry run. A failed node never releases its successors."""
    def __init__(self, plan):
        require(plan.status == "planned", "只有通过审核的运动计划可演练")
        self.graph = TopologicalSorter(plan.parents)
        self.graph.prepare()
        self.pending = set(plan.parents)
        self.running = set()
        self.outcomes = {}

    def start_ready(self):
        ids = sorted(self.graph.get_ready())
        self.pending.difference_update(ids)
        self.running.update(ids)
        return ids

    def confirm(self, node, *, success):
        require(type(node) is int and node in self.running and type(success) is bool,
                "无效、迟到或重复的回执")
        self.running.remove(node)
        self.outcomes[node] = success
        if success:
            self.graph.done(node)
