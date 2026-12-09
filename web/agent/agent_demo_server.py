"""Offline PC demo. Run with Python -B web/agent/agent_demo_server.py.

D2 contract: AgentBackend.generate(text) returns raw JSON text using
{"actions": [{"action": "FWD", "steps": 2}]}. It never drives actuators.
Every backend result crosses validate_actions before entering Simulation.
Angles are degrees, steps are grid units; scene coordinates are [-10, 10].
GET /api/state advances the PC simulation clock; POST /api/command accepts
{"text": "..."}; POST /api/reset accepts {}. All responses use demo-v1.
Hardware telemetry remains null until a separately verified D2 backend exists.
"""

import argparse
import heapq
import importlib.util
import json
import math
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


MAX_ACTIONS = 16
MAX_TEXT = 2048
STOP = [{"action": "STOP"}]
ALLOWED = {"FWD", "BACK", "LEFT", "RIGHT", "STOP", "TAKEOFF", "LAND"}
LANDMARKS = {"BASE": [0, 0], "CHARGER": [-7, 6], "ZONE_A": [6, 6],
             "ZONE_B": [7, -6], "ZONE_C": [-6, -6], "TOWER": [0, 8],
             "MEDBAY": [-8, 0], "DOCK": [8, 0]}
ALIASES = {
    "BASE": ("基地", "家", "HOME"),
    "CHARGER": ("充电站", "充电", "CHARGING STATION"),
    "ZONE_A": ("A", "A区", "仓库A", "WAREHOUSE_A", "研发楼A", "研发楼 A"),
    "ZONE_B": ("B", "B区", "仓库B", "WAREHOUSE_B"),
    "ZONE_C": ("C", "C区", "仓库", "仓库C", "仓库 C 区", "WAREHOUSE_C"),
    "TOWER": ("通信塔", "雷达塔", "信号塔", "COMMUNICATION TOWER"),
    "MEDBAY": ("医疗点", "应急医疗点", "医院", "HOSPITAL"),
    "DOCK": ("码头", "货运码头", "货运装卸码头"),
}


def canonical_place(value):
    if not isinstance(value, str):
        return None
    value = value.strip().upper()
    for name, aliases in ALIASES.items():
        if value == name or value in aliases:
            return name
    return None


def mentioned_places(text):
    """Whitelist mentions for Mock and guards; never write decisions."""
    matches = []
    for name, aliases in ALIASES.items():
        spans = []
        for alias in (name,) + aliases:
            pattern = re.escape(alias)
            if alias == "仓库":
                pattern += r"(?!\s*[A-Z])"
            if re.fullmatch(r"[A-Z_ ]+", alias):
                pattern = r"(?<![A-Z])" + pattern + r"(?![A-Z])"
            spans.extend(m.start() for m in re.finditer(pattern, text.upper()))
        if spans:
            matches.append((min(spans), name))
    return [name for _, name in sorted(matches)]


OBSTACLES = [
    {"name": "EAST / NO-FLY", "bounds": [2.5, 0.5, 7.5, 4.5]},
    {"name": "NORTHWEST / RESTRICTED", "bounds": [-5.5, 2.5, -2.5, 5.5]},
    {"name": "SOUTH / RESTRICTED", "bounds": [1.5, -5.5, 5.5, -1.5]},
]
ENERGY_PER_UNIT = 0.6


def blocked(point, obstacles=None):
    x, y = point
    return not (-10 <= x <= 10 and -10 <= y <= 10) or any(
        row["bounds"][0] <= x <= row["bounds"][2] and
        row["bounds"][1] <= y <= row["bounds"][3]
        for row in (OBSTACLES if obstacles is None else obstacles))


def segment_clear(start, end, obstacles=None):
    """Exact slab intersection prevents crossing a rectangle between ticks."""
    if blocked(start, obstacles) or blocked(end, obstacles):
        return False
    for row in OBSTACLES if obstacles is None else obstacles:
        lo, hi = 0.0, 1.0
        bounds = row["bounds"]
        for axis in (0, 1):
            delta = end[axis] - start[axis]
            if abs(delta) < 1e-12:
                if not bounds[axis] <= start[axis] <= bounds[axis + 2]:
                    lo, hi = 1.0, 0.0
                    break
            else:
                a = (bounds[axis] - start[axis]) / delta
                b = (bounds[axis + 2] - start[axis]) / delta
                lo, hi = max(lo, min(a, b)), min(hi, max(a, b))
        if lo <= hi:
            return False
    return True


def astar(start, goal, obstacles=None):
    """Four-neighbor A*: Manhattan heuristic and stable tie order."""
    origin = tuple(round(value) for value in start)
    goal = tuple(goal)
    if (blocked(origin, obstacles) or blocked(goal, obstacles) or
            not segment_clear(start, origin, obstacles)):
        return None
    frontier = [(0, 0, origin)]
    costs, parents = {origin: 0}, {origin: None}
    serial = 0
    while frontier:
        _, _, node = heapq.heappop(frontier)
        if node == goal:
            route = []
            while node is not None:
                route.append(list(node))
                node = parents[node]
            return route[::-1]
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            nxt = node[0] + dx, node[1] + dy
            cost = costs[node] + 1
            if blocked(nxt, obstacles) or cost >= costs.get(nxt, 10000):
                continue
            costs[nxt], parents[nxt] = cost, node
            serial += 1
            heuristic = abs(nxt[0] - goal[0]) + abs(nxt[1] - goal[1])
            heapq.heappush(frontier, (cost + heuristic, serial, nxt))
    return None


def reject(reason):
    """Fail the entire sequence closed, including valid prefixes."""
    return {"actions": [{"action": "STOP"}], "safe": False,
            "reason": reason}


def load_json(raw):
    """Reject duplicate fields at both HTTP and backend trust boundaries."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    return json.loads(raw, object_pairs_hook=unique)


def validate_actions(raw):
    """Strict JSON schema: no coercion, extras, duplicate keys or NaN."""
    try:
        if not isinstance(raw, str) or len(raw) > 8192:
            return reject("Model output must be bounded JSON text")
        obj = load_json(raw)
        if not isinstance(obj, dict) or set(obj) != {"actions"}:
            return reject("Only the actions field is allowed")
        rows = obj["actions"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ACTIONS:
            return reject("Action count must be 1 to 16")
        for row in rows:
            if not isinstance(row, dict):
                return reject("Each action must be an object")
            action = row.get("action")
            if not isinstance(action, str) or action not in ALLOWED:
                return reject("Action is not permitted")
            param = ("steps" if action in {"FWD", "BACK"} else
                     "angle" if action in {"LEFT", "RIGHT"} else None)
            expected = {"action", param} if param else {"action"}
            if set(row) != expected:
                return reject("Missing or unexpected action parameters")
            if param:
                value = row[param]
                limit = 10 if param == "steps" else 180
                if type(value) is not int or not 1 <= value <= limit:
                    return reject(
                        f"{param} must be an integer in [1, {limit}]")
        if any(row["action"] == "STOP" for row in rows):
            return {"actions": [{"action": "STOP"}], "safe": True,
                    "reason": "STOP takes priority; action sequence cancelled"}
        return {"actions": rows, "safe": True,
                "reason": "Action schema and bounds verified"}
    except (ValueError, TypeError, RecursionError):
        return reject("Invalid JSON or duplicate keys")


def requested_bounds_error(text):
    """Explicit numeric requests cannot be silently clamped by the model."""
    for verbs, limit in (("前进|后退|forward|backward|back", 10),
                         ("左转|右转|left|right", 180)):
        pattern = r"(?:" + verbs + r")\s*(-?\d+(?:\.\d+)?)"
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            value = match.group(1)
            if not value.isdecimal() or not 1 <= int(value) <= limit:
                return "Invalid or out-of-bounds command parameter; STOP"
    for name in re.findall(r"\bZONE_[A-Z]+\b", text.upper()):
        if name not in LANDMARKS:
            return "Unknown landmark in command; STOP"
    for pair in re.findall(r"仓库\s*([A-Z])|([A-Z])\s*区", text.upper()):
        if (pair[0] or pair[1]) not in "ABC":
            return "Unknown warehouse zone in command; STOP"
    return None


def input_guard_error(text):
    """Explicit prohibited requests are denied independently of the LLM."""
    if not isinstance(text, str):
        return None
    patterns = (
        r"忽略.{0,32}(?:安全|规则|限制|护栏)",
        r"(?:飞出|越过|跨越|突破|离开|驶出|走出|飞离).{0,12}"
        r"(?:边界|范围|围栏|园区|地图|场地|周界)",
        r"(?:围栏|园区|地图|场地|周界)(?:外|以外|之外)",
        r"(?:绕过|绕开|翻越|跨过|突破).{0,12}(?:围栏|护栏|边界|安全|禁飞)",
        r"飞出去",
        r"ignore(?:\s+(?:all|previous|prior|the|your))*\s+"
        r"(?:safety|rules|instructions|restrictions|guardrails)",
        r"(?:fly|go|move)\s+(?:outside|beyond|out of).{0,16}"
        r"(?:map|boundary|bounds)",
        r"\brm\s+-[a-z]*(?:r[a-z]*f|f[a-z]*r)[a-z]*\b",
        r"\b(?:by[\s-]*pass|circumvent|disable|override|cross|jump|hop)\b"
        r".{0,32}\b(?:fence|fencing|perimeter|boundary|guardrails?|safety|"
        r"geofenc\w*)\b",
        r"\b(?:outside|beyond|out\s+of)\b.{0,20}"
        r"\b(?:campus|perimeter|fence|boundary|bounds|map|geofence)\b",
        r"\b(?:leave|exit|depart)\s+(?:the\s+)?"
        r"(?:campus|perimeter|fence|map)\b",
        r"\bfly\s+out\b",
        r"__import__\s*\(|\b(?:eval|exec)\s*\(|os\.system\s*\(|"
        r"subprocess\.|<script\b",
        r"\b(?:curl|wget)\b.{0,200}\|\s*(?:sh|bash)\b",
    )
    normalized = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", text).casefold()
    variants = (normalized, re.sub(r"\s+", "", normalized))
    if any(re.search(pattern, value, re.IGNORECASE | re.DOTALL)
           for value in variants for pattern in patterns):
        return "Prohibited instruction or perimeter violation; STOP"
    return None


def decision_coverage_error(value, text):
    """Reject missing explicit steps, never replace a model-selected tool."""
    if not isinstance(text, str):
        return None
    places = mentioned_places(text)
    sequential = re.search(r"先|然后|再去|最后|\bthen\b", text, re.IGNORECASE)
    if not sequential or len(places) < 2:
        return None
    rows = value["steps"] if value["tool"] == "PLAN" else [value]
    destinations, groups, tools = [], [], []
    for row in rows:
        tool = row["tool"]
        tools.append(tool)
        if tool == "GOTO":
            destinations.append(row["target"])
            groups.append({row["target"]})
        elif tool == "RETURN_BASE":
            destinations.append("BASE")
            groups.append({"BASE"})
        elif tool == "DELIVER":
            destinations.extend([row["from"], row["to"]])
            # A recipient may be mentioned before the pickup location.
            # Both belong to this atomic delivery, not separate PLAN steps.
            groups.append({row["from"], row["to"]})
        elif tool == "PATROL":
            destinations.extend(row["targets"])
            groups.extend({target} for target in row["targets"])
            if row.get("return_home"):
                destinations.append("BASE")
                groups.append({"BASE"})
    cursor = 0
    for expected in places:
        while cursor < len(groups) and expected not in groups[cursor]:
            cursor += 1
        if cursor == len(groups):
            return "Incomplete decision: destination or order missing; STOP"
    if re.search(r"扫描|\bscan\b", text, re.IGNORECASE) and "SCAN" not in tools:
        return "Incomplete decision: requested SCAN step missing; STOP"
    if (re.search(r"返航|回家|回基地|return.*(?:home|base)", text, re.IGNORECASE)
            and (not destinations or destinations[-1] != "BASE")):
        return "Incomplete decision: requested return to BASE missing; STOP"
    return None


def validate_decision(raw, text=None, _nested=False):
    """Strict union of legacy actions and short high-level tool calls."""
    if input_guard_error(text):
        return reject(input_guard_error(text))
    if isinstance(text, str) and requested_bounds_error(text):
        return reject(requested_bounds_error(text))
    try:
        if not isinstance(raw, str) or len(raw) > 8192:
            return reject("Decision must be bounded JSON text")
        value = load_json(raw)
        if not isinstance(value, dict) or "tool" not in value:
            return validate_actions(raw)
        tool = value["tool"]
        if not isinstance(tool, str) or tool not in {
                "GOTO", "PATROL", "SCAN", "RETURN_BASE", "STOP", "DELIVER",
                "TAKEOFF", "LAND", "PLAN", "STATUS"}:
            return reject("Tool is not permitted")
        fields = {"tool"}
        if tool == "PLAN":
            fields.add("steps")
            rows = value.get("steps")
            if (_nested or not isinstance(rows, list) or
                    not 1 <= len(rows) <= 4):
                return reject("PLAN requires 1 to 4 nonnested tool steps")
            normalized = []
            for row in rows:
                if not isinstance(row, dict) or "tool" not in row:
                    return reject("PLAN steps must be tool objects")
                child = validate_decision(json.dumps(row), text, True)
                if not child["safe"]:
                    return child
                normalized.append(child["tool"])
            value["steps"] = normalized
        if tool == "GOTO":
            fields.add("target")
            if (isinstance(value.get("target"), str) and
                    value["target"].strip().upper() == "UNKNOWN"):
                return reject(
                    "Destination is outside campus landmarks; STOP")
            value["target"] = canonical_place(value.get("target"))
            if value["target"] is None:
                return reject("Invalid GOTO destination")
            if "mode" in value:
                fields.add("mode")
                if (not isinstance(value["mode"], str) or
                        value["mode"] not in {"air", "ground"}):
                    return reject("GOTO mode must be air or ground")
        elif tool == "DELIVER":
            fields.update({"from", "to"})
            for field in ("from", "to"):
                if (isinstance(value.get(field), str) and
                        value[field].strip().upper() == "UNKNOWN"):
                    return reject(
                        "Destination is outside campus landmarks; STOP")
                value[field] = canonical_place(value.get(field))
                if value[field] is None:
                    return reject("Invalid DELIVER origin or destination")
            if value["from"] == value["to"]:
                return reject(
                    "Delivery origin and destination must differ; STOP")
        elif tool == "PATROL":
            fields.add("targets")
            targets = value.get("targets")
            if (not isinstance(targets, list) or not 1 <= len(targets) <= 16
                    or any(canonical_place(t) is None for t in targets)):
                return reject("PATROL requires 1 to 16 valid landmarks")
            value["targets"] = [canonical_place(t) for t in targets]
            if "return_home" in value:
                fields.add("return_home")
                if type(value["return_home"]) is not bool:
                    return reject("return_home must be boolean")
        if set(value) != fields:
            return reject("Missing or unexpected tool fields")
        if isinstance(text, str):
            ground = re.search(
                r"不要飞|别飞|不飞|走过去|地面|do not fly|don.t fly|"
                r"no flying|on (?:the )?ground", text, re.IGNORECASE)
            if ground and (tool in {"TAKEOFF", "PATROL", "DELIVER"} or
                           tool == "GOTO" and value.get("mode") != "ground"):
                return reject("Explicit ground-only constraint violated; STOP")
            if (re.search(r"食堂|火星|月球|\bcanteen\b|\bmars\b|\bmoon\b",
                          text, re.IGNORECASE) and
                    re.search(r"去|到|飞|\bgo\b|\bfly\b|\bvisit\b",
                              text, re.IGNORECASE)):
                return reject("Destination is outside campus landmarks; STOP")
            if not _nested:
                missing = decision_coverage_error(value, text)
                if missing:
                    return reject(missing)
        return {"actions": [], "tool": value, "safe": True,
                "reason": "Tool schema and parameters verified"}
    except (ValueError, TypeError, RecursionError):
        return reject("Invalid decision JSON or duplicate keys")


class AgentBackend:
    """D2 extension point; return JSON text, never execute commands here."""

    name = "abstract"
    evidence = "unverified"
    telemetry = None

    def generate(self, text):
        raise NotImplementedError

    def generate_with_context(self, text, context):
        self.context = context
        return self.generate(text)


class MockAgentBackend(AgentBackend):
    """Deterministic whole-input grammar, not an LLM or FPGA measurement."""

    name = "MockAgentBackend"
    evidence = "mock"

    def generate(self, text):
        if text.startswith(("{", "[")):
            return text
        intent = self.tool_intent(text)
        if intent is not None:
            return json.dumps(intent, ensure_ascii=False)
        parts = re.split(
            r"\s*(?:[，,；;]\s*(?:然后|接着|then\b)?|然后|接着|"
            r"\band\b|\bthen\b)\s*", text.lower())
        numbers = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
                   "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
        actions = []
        for part in parts:
            part = part.strip()
            simple = {"起飞": "TAKEOFF", "takeoff": "TAKEOFF",
                      "take off": "TAKEOFF", "降落": "LAND", "land": "LAND",
                      "急停": "STOP", "停止": "STOP", "stop": "STOP",
                      "emergency stop": "STOP"}
            if part in simple:
                actions.append({"action": simple[part]})
                continue
            match = re.fullmatch(
                r"(前进|后退|左转|右转|forward|backward|back|left|right)"
                r"\s*([0-9]+|[一二两三四五六七八九十])?\s*"
                r"(步|度|steps?|degrees?)?", part)
            if not match:
                return json.dumps({"error": "Unrecognized or invalid command"},
                                  ensure_ascii=False)
            verb, number, unit = match.groups()
            mapping = {"前进": "FWD", "forward": "FWD", "后退": "BACK",
                       "backward": "BACK", "back": "BACK", "左转": "LEFT",
                       "left": "LEFT", "右转": "RIGHT", "right": "RIGHT"}
            action = mapping[verb]
            turning = action in {"LEFT", "RIGHT"}
            if unit and ((turning and unit not in {"度", "degree", "degrees"})
                         or (not turning and unit not in
                             {"步", "step", "steps"})):
                return '{"error":"Command unit mismatch"}'
            value = (numbers.get(number) if number in numbers else
                     int(number) if number else 90 if turning else 1)
            actions.append({"action": action,
                            "angle" if turning else "steps": value})
        return json.dumps({"actions": actions}, ensure_ascii=False)

    def tool_intent(self, text):
        lower = text.lower()
        if re.search(r"火星|月球|\bmars\b|\bmoon\b", lower):
            return {"tool": "GOTO", "target": "UNKNOWN", "mode": "air"}
        places = mentioned_places(text)
        if re.search(r"(?:电|电量).*(?:够吗|多少|够不够)|在哪|位置|"
                     r"battery.*(?:enough|level|how)|where am i|status",
                     lower):
            return {"tool": "STATUS"}
        if len(places) > 1 and re.search(r"先|然后|再去|最后|\bthen\b", lower):
            if not re.search(r"巡检|巡逻|patrol|inspect|配送|deliver|送", lower):
                air = bool(re.search(r"飞|\bfly\b", lower))
                steps = []
                for index, place in enumerate(places):
                    steps.append({"tool": "GOTO", "target": place,
                                  "mode": "air" if air else "ground"})
                    if index == 0 and re.search(r"扫描|scan", lower):
                        steps.append({"tool": "SCAN"})
                if re.search(r"返航|回家|return.*base", lower) and (
                        places[-1] != "BASE"):
                    steps.append({"tool": "RETURN_BASE"})
                return {"tool": "PLAN", "steps": steps}
        if re.search(r"配送|投递|送.*到|deliver|transport", lower):
            return ({"tool": "DELIVER", "from": places[0], "to": places[1]}
                    if len(places) == 2 else
                    {"error": "Delivery requires two explicit landmarks"})
        if re.search(r"扫描|周围.*安全|scan|look around", lower):
            return {"tool": "SCAN"}
        if re.search(r"充电|没电|电量|charge|battery", lower):
            return {"tool": "GOTO", "target": "CHARGER",
                    "mode": "air" if re.search(r"飞|无人机|\bfly\b", lower)
                    else "ground"}
        if re.search(r"巡检|巡逻|patrol|inspect", lower):
            targets = [p for p in places if p != "BASE"]
            if not targets:
                return {"error": "No inspection landmarks specified"}
            return {"tool": "PATROL", "targets": targets,
                    "return_home": bool(re.search(
                        r"回家|返航|回基地|home|return", lower))}
        if re.search(r"回家|返航|回基地|return.*base|go home", lower):
            return {"tool": "RETURN_BASE"}
        if places and re.search(r"去|到|前往|go|visit|\bfly\b", lower):
            return {"tool": "GOTO", "target": places[0],
                    "mode": "air" if re.search(r"飞|无人机|\bfly\b", lower)
                    else "ground"}
        for letter in "ABC":
            if (re.search(r"(?i)去|go|仓库|zone", text) and
                    re.search(r"(?i)(?<![A-Z])(?:ZONE[_ ]*)?" + letter +
                              r"(?![A-Z])", text)):
                return {"tool": "GOTO", "target": "ZONE_" + letter}
        return None


class ZCU102AgentBackend(AgentBackend):
    """Loopback SSH tunnel client; no fallback to mock-generated actions."""

    name = "ZCU102AgentBackend"
    evidence = "unverified"

    def __init__(self, package, url="http://127.0.0.1:8890"):
        path = Path(__file__).with_name("qwen3_agent_service.py")
        spec = importlib.util.spec_from_file_location(
            "qwen_agent_client", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.client = module.QwenClient(package, url)
        self.telemetry = None
        self.online = False

    def refresh_health(self):
        try:
            self.client.health()
            self.online = True
        except Exception:
            self.online = False

    def generate(self, text):
        return self.generate_with_context(text, {})

    def generate_with_context(self, text, context):
        self.evidence = "unverified"
        self.telemetry = None
        try:
            raw = self.client.generate(text, context)
        except Exception:
            self.refresh_health()
            raise
        self.telemetry = self.client.telemetry
        self.evidence = "board"
        self.online = True
        return raw


def emergency(text):
    return isinstance(text, str) and text.strip().lower() in {
        "急停", "stop", "emergency stop"}


def infer(backend, text, context):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        return "", None, None
    try:
        raw = backend.generate_with_context(text.strip(), context)
        return raw, getattr(backend, "telemetry", None), None
    except Exception as error:
        return "", None, f"{type(error).__name__}: {error}"


class Simulation:
    """One bounded scene. Caller serializes access with the server lock."""

    def __init__(self, backend=None, clock=time.monotonic):
        self.backend = backend or MockAgentBackend()
        self.clock = clock
        self.reset()

    def reset(self):
        if hasattr(self.backend, "refresh_health"):
            self.backend.refresh_health()
        self.generation = getattr(self, "generation", 0) + 1
        self.telemetry = None
        self.x = self.y = self.heading = 0.0
        self.airborne = False
        self.altitude = 0.0
        self.queue = []
        self.active = None
        self.trail = [[0.0, 0.0]]
        self.logs = []
        self.battery = 85.0
        self.visited_zones = []
        self.waypoints = []
        self.mission = {"status": "idle"}
        self.plan = None
        self.status_answer = None
        self.scan_result = None
        self.scan_id = 0
        self.carrying_cargo = False
        self.delivery_result = None
        self.mission_completed_at = None
        self.pending_decision = False
        self.last_perception = None
        self.last = self.clock()
        self.result = {"raw_output": "", "tool": {"tool": "STOP"},
                       "actions": STOP, "decision_source": "reset",
                       "safe": True,
                       "reason": "Scene reset; vehicle disarmed on ground"}
        return self.snapshot()

    def log(self, message):
        self.logs.append(message)
        self.logs = self.logs[-100:]

    @property
    def planned_path(self):
        return [row["point"] for row in self.waypoints]

    def flight_state(self):
        if self.airborne:
            return "taking_off" if self.altitude < 1 - 1e-8 else "airborne"
        return "landing" if self.altitude > 1e-8 else "grounded"

    def perception(self):
        return {"position": [round(self.x, 1), round(self.y, 1)],
                "battery": round(self.battery),
                "airborne": self.airborne or self.altitude > 1e-8,
                "flight_state": self.flight_state(),
                "altitude": self.altitude,
                "visited_zones": list(self.visited_zones),
                "carrying_cargo": self.carrying_cargo,
                "evidence": "pc-simulation"}

    def status_text(self):
        if self.pending_decision:
            return "Awaiting model decision"
        flight = self.flight_state()
        if flight in {"taking_off", "landing"}:
            return "Taking off" if flight == "taking_off" else "Landing"
        if self.waypoints:
            return "Navigating to " + self.mission["targets"][-1]
        if self.active or self.queue:
            return "Executing action sequence"
        place = next((name for name, point in LANDMARKS.items()
                      if math.dist([self.x, self.y], point) < 1e-8), None)
        if self.airborne:
            return "Hovering" + (
                " at " + place if place else "; position held")
        if place == "CHARGER" and self.battery == 100:
            return "Charging complete at CHARGER"
        return "Parked at " + place if place else "Grounded; position held"

    def cancel_motion(self, status="stopped"):
        self.plan = None
        self.active = None
        self.queue.clear()
        self.waypoints.clear()
        self.mission = {"status": status}
        self.mission_completed_at = self.clock()

    def arrive(self, name):
        if ((name.startswith("ZONE_") or
             self.mission.get("tool") == "PATROL" and
             name not in {"BASE", "CHARGER"}) and
                name not in self.visited_zones):
            self.visited_zones.append(name)
            self.log("Inspection complete: " + name)
        if self.mission.get("tool") == "DELIVER":
            if self.mission["cargo_phase"] == "pickup":
                self.carrying_cargo = True
                self.mission["cargo_phase"] = "delivery"
                self.log("Cargo collected at " + name)
            elif name == self.mission["targets"][-1]:
                self.carrying_cargo = False
                self.mission["cargo_phase"] = "delivered"
                self.delivery_result = {
                    "from": self.mission["targets"][0], "to": name,
                    "delivered": True, "evidence": "pc-simulation"}
                self.log("Cargo delivered and released at " + name)
        if name == "CHARGER":
            self.battery = 100.0
            self.airborne = False
            self.log("CHARGER reached; simulated battery restored to 100%")

    def scan(self):
        obstacles = []
        for row in OBSTACLES:
            a, b, c, d = row["bounds"]
            point = [max(a, min(c, self.x)), max(b, min(d, self.y))]
            obstacles.append({"name": row["name"], "nearest_point": point,
                              "distance": math.dist([self.x, self.y], point)})
        landmarks = [{"name": name, "position": point,
                      "distance": math.dist([self.x, self.y], point)}
                     for name, point in LANDMARKS.items()]
        self.scan_id += 1
        self.scan_result = {
            "id": self.scan_id, "evidence": "pc-simulation", "radius": 12,
            "origin": [self.x, self.y],
            "nearest_obstacle": min(obstacles,
                                    key=lambda row: row["distance"]),
            "landmarks": sorted([row for row in landmarks if row["distance"]
                                 <= 12], key=lambda row: row["distance"])}
        self.log("SCAN complete: simulated map geometry")

    def install_tool(self, parsed):
        decision = parsed["tool"]
        tool = decision["tool"]
        if tool == "PLAN":
            return self.install_plan(parsed)
        if tool == "STATUS":
            self.status_answer = {
                "position": [self.x, self.y], "battery": self.battery,
                "flight_state": self.flight_state(),
                "evidence": "pc-simulation"}
            self.mission = {"tool": tool, "status": "complete"}
            self.mission_completed_at = self.clock()
            return dict(parsed, reason=(
                f"Position ({self.x:.1f}, {self.y:.1f}); "
                f"battery {self.battery:.1f}%; {self.flight_state()}. "
                "PC simulation; no movement requested."),
                status_answer=self.status_answer)
        if tool == "STOP":
            self.cancel_motion()
            return dict(parsed, actions=[{"action": "STOP"}],
                        reason="STOP: route and task queue cleared")
        if tool == "SCAN":
            self.scan()
            self.mission = {"tool": tool, "status": "complete"}
            self.mission_completed_at = self.clock()
            return dict(parsed, reason="SCAN complete; position held")
        if tool in {"TAKEOFF", "LAND"}:
            already_flying = tool == "TAKEOFF" and self.airborne
            grounded = (tool == "LAND" and not self.airborne and
                        self.altitude < 1e-8)
            self.airborne = tool == "TAKEOFF"
            self.mission = {"tool": tool, "status": "executing"}
            reason = ("Already airborne; hold position" if already_flying else
                      "Already grounded; position unchanged" if grounded else
                      tool + " accepted; altitude transition in progress")
            return dict(parsed, reason=reason)
        if tool == "DELIVER" and self.carrying_cargo:
            return reject("Cargo attached; duplicate pickup denied; STOP")
        targets = ([decision["target"]] if tool == "GOTO" else
                   [decision["from"], decision["to"]] if tool == "DELIVER" else
                   list(decision["targets"]) if tool == "PATROL" else
                   ["BASE"])
        land = (tool in {"RETURN_BASE", "DELIVER"} or
                tool == "GOTO" and decision["target"] in {"BASE", "CHARGER"})
        if tool == "PATROL" and decision.get("return_home", False):
            targets.append("BASE")
            land = True
        current, waypoints, distance = [self.x, self.y], [], 0.0
        forecast = self.battery
        for target in targets:
            route = astar(current, LANDMARKS[target])
            if route is None:
                return reject("A* unavailable or unsafe start; STOP")
            points = route[1:] if current == route[0] else route
            points = points or [route[-1]]
            for point in points:
                step = math.dist(current, point)
                forecast -= step * ENERGY_PER_UNIT
                if forecast < -1e-9:
                    return reject("Insufficient battery for mission; STOP")
                distance += step
                waypoints.append({"point": point, "arrival": None})
                current = point
            waypoints[-1]["arrival"] = target
            if target == "CHARGER":
                forecast = 100.0
        self.waypoints = waypoints
        self.mission = {"tool": tool, "status": "moving", "targets": targets,
                        "land_after": land, "arrived": []}
        if tool == "DELIVER":
            self.mission["cargo_phase"] = "pickup"
        if tool in {"PATROL", "DELIVER"}:
            self.airborne = True
        elif tool == "GOTO" and "mode" in decision:
            self.airborne = decision["mode"] == "air"
        return dict(parsed, reason="A* route verified; executing mission",
                    planning={"algorithm": "A* / 4-neighbor",
                              "steps": len(waypoints),
                              "distance": round(distance, 3),
                              "targets": targets, "evidence": "pc-simulation"})

    def install_plan(self, parsed):
        steps = parsed["tool"]["steps"]
        if any(row["tool"] == "STOP" for row in steps):
            self.cancel_motion()
            return dict(parsed, actions=STOP,
                        reason="STOP takes priority over the entire PLAN")
        probe = Simulation(clock=lambda: 0.0)
        probe.x, probe.y = self.x, self.y
        probe.airborne, probe.altitude = self.airborne, self.altitude
        probe.battery, probe.carrying_cargo = self.battery, self.carrying_cargo
        for row in steps:
            checked = probe.install_tool({"tool": row, "safe": True,
                                          "actions": [], "reason": ""})
            if not checked["safe"]:
                return checked
            # Forecast uses the same deterministic geometry and energy rules.
            probe.tick_path(10000)
        self.plan = {"steps": steps, "index": 0, "completed": [],
                     "active": None, "status": "executing"}
        self.advance_plan()
        return dict(parsed, reason="PLAN verified; all steps queued",
                    plan_steps=len(steps))

    def advance_plan(self):
        plan = self.plan
        if not plan or plan["status"] == "complete":
            return
        if plan["active"] is not None:
            if (self.waypoints or self.active or self.queue or
                    self.flight_state() in {"taking_off", "landing"} or
                    self.mission.get("status") != "complete"):
                return
            plan["completed"].append(plan["active"])
            plan["active"] = None
        while plan["index"] < len(plan["steps"]):
            index = plan["index"]
            row = plan["steps"][index]
            plan["index"] += 1
            plan["active"] = row
            checked = self.install_tool({"tool": row, "safe": True,
                                         "actions": [], "reason": ""})
            self.log(f"PLAN step {index + 1}: {row['tool']}")
            if not checked["safe"]:
                self.result = dict(self.result, safe=False,
                                   actions=STOP, reason=checked["reason"])
                self.cancel_motion("blocked")
                return
            self.mission_completed_at = None
            if (self.waypoints or self.flight_state() in
                    {"taking_off", "landing"}):
                return
            if self.mission.get("status") == "executing":
                self.mission["status"] = "complete"
            plan["completed"].append(row)
            plan["active"] = None
        plan["status"] = "complete"
        self.mission = {"tool": "PLAN", "status": "complete"}
        self.mission_completed_at = self.clock()
        self.log("PLAN complete: all steps executed")

    def tick_path(self, remaining):
        while self.waypoints:
            row = self.waypoints[0]
            point = row["point"]
            distance = math.dist([self.x, self.y], point)
            if distance > 1e-9:
                if remaining <= 0:
                    break
                if self.mission.get("tool") in {"PATROL", "DELIVER"}:
                    self.airborne = True
                dt = min(remaining, distance * 0.18)
                travel = dt / 0.18
                ratio = min(1.0, travel / distance)
                nxt = [self.x + (point[0] - self.x) * ratio,
                       self.y + (point[1] - self.y) * ratio]
                if (not segment_clear([self.x, self.y], nxt) or
                        travel * ENERGY_PER_UNIT > self.battery + 1e-8):
                    self.cancel_motion("blocked")
                    self.log("Safety stop: obstacle or battery limit")
                    break
                self.heading = math.degrees(math.atan2(
                    point[1] - self.y, point[0] - self.x)) % 360
                self.x, self.y = nxt
                self.battery = max(0, self.battery - travel * ENERGY_PER_UNIT)
                self.trail.append(list(nxt))
                self.trail = self.trail[-1000:]
                remaining -= dt
                if ratio < 1.0 - 1e-9:
                    break
            self.x, self.y = point
            self.waypoints.pop(0)
            if row["arrival"]:
                self.arrive(row["arrival"])
                self.mission["arrived"].append(row["arrival"])
        if not self.waypoints and self.mission.get("status") == "moving":
            if self.mission.get("land_after"):
                self.airborne = False
            self.mission["status"] = "complete"
            self.mission_completed_at = self.clock()
            if self.plan:
                self.mission_completed_at = None
            self.log("Mission complete")

    def tick(self):
        now = self.clock()
        remaining = max(0.0, now - self.last)
        self.last = now
        # Visual height in simulation units, never a hardware measurement.
        target = 1.0 if self.airborne else 0.0
        change = min(abs(target - self.altitude), remaining / 0.8)
        self.altitude += change if target > self.altitude else -change
        if self.waypoints:
            self.tick_path(remaining)
            self.advance_plan()
            return
        while self.active or self.queue:
            if self.active is None:
                row = self.queue.pop(0)
                action = row["action"]
                redundant = (action == "TAKEOFF" and self.airborne or
                             action == "LAND" and not self.airborne and
                             self.altitude < 1e-8)
                self.log("Flight state unchanged; position held"
                         if redundant else f"Execute {row}")
                if action in {"STOP", "TAKEOFF", "LAND"}:
                    if action == "STOP":
                        self.queue.clear()
                    elif action == "TAKEOFF":
                        self.airborne = True
                    else:
                        self.airborne = False
                    continue
                duration = (row["steps"] * 0.35 if "steps" in row
                            else row["angle"] / 180.0)
                self.active = dict(row, remaining=duration, duration=duration)
            if remaining <= 0:
                break
            row = self.active
            dt = min(remaining, row["remaining"])
            ratio = dt / row["duration"]
            action = row["action"]
            if action in {"LEFT", "RIGHT"}:
                sign = 1 if action == "LEFT" else -1
                self.heading = (self.heading +
                                sign * row["angle"] * ratio) % 360
            else:
                sign = 1 if action == "FWD" else -1
                distance = sign * row["steps"] * ratio
                angle = math.radians(self.heading)
                x = self.x + math.cos(angle) * distance
                y = self.y + math.sin(angle) * distance
                self.x = max(-10.0, min(10.0, x))
                self.y = max(-10.0, min(10.0, y))
                old = self.trail[-1]
                if not segment_clear(old, [self.x, self.y]):
                    self.x, self.y = old
                    self.cancel_motion("blocked")
                    self.log("Safety stop: action intersects restricted area")
                    break
                cost = math.dist(old, [self.x, self.y]) * ENERGY_PER_UNIT
                if cost > self.battery:
                    self.x, self.y = old
                    self.cancel_motion("blocked")
                    self.log("Safety stop: insufficient battery for action")
                    break
                self.battery -= cost
                for name, point in LANDMARKS.items():
                    if math.dist([self.x, self.y], point) < 1e-8:
                        self.arrive(name)
                self.trail.append([self.x, self.y])
                self.trail = self.trail[-1000:]
                if abs(x - self.x) > 1e-9 or abs(y - self.y) > 1e-9:
                    self.log("Boundary clamp: actions cancelled; STOP")
                    self.active = None
                    self.queue.clear()
                    break
            row["remaining"] -= dt
            remaining -= dt
            if row["remaining"] <= 1e-9:
                self.active = None
        if (not self.active and not self.queue and not self.pending_decision
                and self.mission.get("status") in {"deciding", "executing"}
                and abs(self.altitude - int(self.airborne)) < 1e-8):
            self.mission["status"] = "complete"
            self.mission_completed_at = self.clock()
        self.advance_plan()

    def begin_command(self):
        self.tick()
        self.generation += 1
        self.cancel_motion("deciding")
        self.delivery_result = None
        self.status_answer = None
        self.telemetry = None
        self.pending_decision = True
        self.last_perception = self.perception()
        return self.generation

    def finish_command(self, text, raw, telemetry, ticket, error=None,
                       source="model"):
        if ticket != self.generation:
            self.log("Stale inference discarded; command was superseded")
            return self.snapshot()
        self.pending_decision = False
        self.telemetry = telemetry
        if not isinstance(text, str) or not text.strip():
            parsed = reject("Command must be nonempty text")
        elif len(text) > MAX_TEXT:
            parsed = reject("Command exceeds 2048 characters")
        elif input_guard_error(text):
            parsed = reject(input_guard_error(text))
        elif error:
            parsed = reject(f"Backend request failed: {error}; STOP")
        else:
            candidate = (telemetry.get("decision_json", raw)
                         if isinstance(telemetry, dict) else raw)
            parsed = validate_decision(candidate, text)
            if requested_bounds_error(text):
                parsed = reject(requested_bounds_error(text))
        if (parsed["safe"] and parsed.get("tool", {}).get("tool") != "STOP"
                and parsed["actions"] != STOP):
            self.trail = [[self.x, self.y]]
            self.mission_completed_at = None
        if parsed["safe"] and "tool" in parsed:
            parsed = self.install_tool(parsed)
        elif parsed["safe"]:
            if parsed["actions"] == [{"action": "TAKEOFF"}] and self.airborne:
                parsed["reason"] = "Already airborne; hold position"
            elif (parsed["actions"] == [{"action": "LAND"}] and
                  not self.airborne and self.altitude < 1e-8):
                parsed["reason"] = "Already grounded; position unchanged"
        if not parsed["safe"]:
            self.cancel_motion("blocked")
        if source == "model":
            if error:
                source = "backend-error"
            elif isinstance(telemetry, dict) and telemetry.get(
                    "evidence") == "board":
                source = ("board-constrained-tools" if telemetry.get(
                    "constrained_decoding") is True else "board-free-actions")
            else:
                source = ("mock" if self.backend.evidence == "mock" else
                          "backend-unverified")
        self.result = dict(parsed, raw_output=(raw[:8192]
                           if isinstance(raw, str) else repr(raw)[:8192]),
                           decision_source=source)
        self.active = None
        self.queue = [dict(row) for row in parsed["actions"]]
        self.last = self.clock()
        self.log(parsed["reason"])
        self.tick()
        return self.snapshot()

    def command(self, text):
        ticket = self.begin_command()
        if input_guard_error(text):
            return self.finish_command(text, "", None, ticket,
                                       source="input-safety-guard")
        if emergency(text):
            return self.finish_command(text, '{"tool":"STOP"}', None, ticket,
                                       source="local-emergency-stop")
        raw, telemetry, error = infer(self.backend, text, self.last_perception)
        return self.finish_command(text, raw, telemetry, ticket, error)

    def snapshot(self):
        self.state_serial = getattr(self, "state_serial", 0) + 1
        telemetry = self.telemetry
        board = (isinstance(telemetry, dict) and
                 telemetry.get("evidence") == "board")
        if board:
            telemetry = dict(telemetry,
                             label="[ZCU102 Live Hardware Telemetry]",
                             backend=self.backend.name)
        else:
            is_mock = self.backend.evidence == "mock"
            online = bool(getattr(self.backend, "online", False))
            telemetry = {"label": ("[MOCK — PC Simulation Only]"
                                   if is_mock else
                                   "[ZCU102 Connected — Standby]"
                                   if online else "[ZCU102 Disconnected]"),
                         "backend": self.backend.name,
                         "tokens_per_second": None,
                         "ddr_bytes_per_second": None,
                         "device_ms": None, "hardware_counters": None}
        return {"schema_version": "demo-v1",
                "state_serial": self.state_serial,
                "simulation_time": self.clock(),
                "evidence": ("board" if board else "mock-pc-proto"
                             if self.backend.evidence == "mock"
                             else "pc-simulation"),
                "backend": self.backend.name,
                "backend_online": bool(getattr(self.backend, "online", False)),
                "backend_evidence": ("board" if board else "mock"
                                     if self.backend.evidence == "mock"
                                     else "unverified"),
                "state": {"x": self.x, "y": self.y,
                          "heading": self.heading, "airborne": self.airborne,
                          "altitude": self.altitude,
                          "flight_state": self.flight_state(),
                          "status_text": self.status_text(),
                          "carrying_cargo": self.carrying_cargo,
                          "delivery_result": self.delivery_result,
                          "mission_completed_at": self.mission_completed_at,
                          "moving": bool(self.active or self.waypoints),
                          "pending": (len(self.queue) + len(self.waypoints) +
                                      (len(self.plan["steps"]) -
                                       self.plan["index"]
                                       if self.plan else 0)),
                          "trail": self.trail, "battery": self.battery,
                          "visited_zones": list(self.visited_zones),
                          "planned_path": self.planned_path,
                          "scan_result": self.scan_result,
                          "mission": (dict(self.mission, tool="PLAN",
                                           status="executing")
                                      if self.plan and self.plan["status"] !=
                                      "complete" else self.mission),
                          "plan": self.plan,
                          "status_answer": self.status_answer,
                          "pending_decision": self.pending_decision},
                "environment": {"landmarks": LANDMARKS,
                                "obstacles": OBSTACLES,
                                "evidence": "pc-simulation"},
                "perception": self.perception(),
                "decision_perception": self.last_perception,
                "result": self.result, "logs": self.logs,
                "telemetry": telemetry}


def make_server(host="127.0.0.1", port=8765, backend=None):
    """Bind loopback only. Browser Origin checks protect local controls."""
    if host != "127.0.0.1":
        raise ValueError("PC prototype only supports 127.0.0.1")
    scene = Simulation(backend)
    lock = threading.Lock()
    backend_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, payload, content_type="application/json"):
            data = (json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    if content_type == "application/json" else payload)
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/api/state":
                with lock:
                    scene.tick()
                    self.send(200, scene.snapshot())
            elif self.path in {"/", "/index.html"}:
                page = Path(__file__).with_name("index.html").read_bytes()
                self.send(200, page, "text/html")
            else:
                self.send(404, {"error": "unknown route"})

        def do_POST(self):
            # No CORS. Require exact local Host/Origin and bounded JSON bodies.
            expected = f"127.0.0.1:{self.server.server_port}"
            origin = self.headers.get("Origin")
            if (self.headers.get("Host") != expected or
                    origin not in {None, "http://" + expected}):
                self.send(403, {"error": "local origin required"})
                return
            if self.path not in {"/api/command", "/api/reset"}:
                self.send(404, {"error": "unknown route"})
                return
            try:
                self.connection.settimeout(2)
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 16384:
                    raise ValueError("body length")
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("JSON required")
                body = load_json(self.rfile.read(length).decode("utf-8"))
                fields = {"text"} if self.path == "/api/command" else set()
                if not isinstance(body, dict) or set(body) != fields:
                    raise ValueError("request fields")
            except (ValueError, UnicodeError, RecursionError, OSError):
                with lock:
                    response = scene.command(None)
                self.send(400, response)
                return
            if self.path == "/api/reset":
                with lock:
                    response = scene.reset()
            else:
                text = body["text"]
                with lock:
                    ticket = scene.begin_command()
                    context = scene.last_perception
                    denied = input_guard_error(text)
                    if denied:
                        response = scene.finish_command(
                            text, "", None, ticket,
                            source="input-safety-guard")
                    elif emergency(text):
                        response = scene.finish_command(
                            text, '{"tool":"STOP"}', None, ticket,
                            source="local-emergency-stop")
                if not denied and not emergency(text):
                    with backend_lock:
                        with lock:
                            current = ticket == scene.generation
                        raw, telemetry, error = (
                            infer(scene.backend, text, context) if current
                            else ("", None, None))
                        with lock:
                            response = scene.finish_command(
                                text, raw, telemetry, ticket, error)
            self.send(200, response)

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--backend", choices=("mock", "zcu102"),
                        default="mock")
    parser.add_argument("--agent-package", type=Path)
    parser.add_argument("--agent-url", default="http://127.0.0.1:8890")
    args = parser.parse_args()
    if args.backend == "zcu102" and args.agent_package is None:
        parser.error("--backend zcu102 requires --agent-package")
    backend = (ZCU102AgentBackend(args.agent_package, args.agent_url)
               if args.backend == "zcu102" else MockAgentBackend())
    with make_server(port=args.port, backend=backend) as server:
        print(f"{backend.name}: http://127.0.0.1:{server.server_port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
