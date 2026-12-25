"""Text-only llama.cpp experiments via an existing SSH forward to the 4070."""
import time

import httpx

from device_io import no_duplicates
from harness_v2.carrier import llama_packet
from harness_v2.native import PLACES
from model_config import LOCAL_MODEL


def format_question(q):
    messages = [dict(role="system", content=q.system), dict(role="user", content=q.user)]
    return llama_packet(messages, q.limit, q.grammar)


def decode(q, raw):
    if raw == "UNKNOWN":
        return raw
    if q.labels:
        return dict(q.labels)[raw]
    if not q.fields:
        return raw
    words = raw.split("，")
    if q.fields[0][0] == "sites":
        if not 1 <= len(words) <= 16:
            raise ValueError("地标数越界")
        fields = q.fields * len(words)
    else:
        fields = q.fields
    result = []
    for (key, values), word in zip(fields, words, strict=True):
        index = {v if key == "cargo_id" else PLACES[v]: v for v in values}
        result.append(index[word])
    return " ".join(result)


class Llama:
    def __init__(self, http):
        self.http = http
        self.metrics = []

    async def post(self, url, data):
        try:
            response = await self.http.post(url, json=data)
            response.raise_for_status()
            obj = response.json(object_pairs_hook=no_duplicates)
            if not isinstance(obj, dict):
                raise ValueError(f"{url} 响应无效")
            return obj
        except httpx.HTTPError as error:
            raise OSError(f"{url} {type(error).__name__}") from error

    async def exchange(self, packet):
        limit = packet["max_tokens"]
        prompt = (await self.post("/apply-template", {"messages": packet["messages"]}))["prompt"]
        encoded = await self.post("/tokenize", dict(content=prompt, add_special=True, parse_special=True))
        if not isinstance(prompt, str) or not isinstance(encoded["tokens"], list):
            raise ValueError("模板或分词响应无效")
        count = len(encoded["tokens"])
        if not 0 < count <= 1024 - limit:
            raise ValueError(f"本问上下文不足，输入 {count}，预留 {limit}")
        return count, await self.post("/v1/chat/completions", packet)

    async def generate(self, packet):
        start = time.monotonic()
        limit = packet["max_tokens"]
        count, data = await self.exchange(packet)
        if type(count) is not int or not 0 < count <= 1024 - limit:
            raise ValueError(f"本问上下文不足，输入 {count}，预留 {limit}")
        if (data.get("model") != LOCAL_MODEL or not isinstance(data.get("choices"), list)
                or len(data["choices"]) != 1):
            raise ValueError("模型或回复数量不符")
        choice = data["choices"][0]
        msg, usage = choice["message"], data["usage"]
        if not isinstance(msg, dict) or not isinstance(usage, dict):
            raise ValueError("回复或 token 计数缺失")
        tokens, generated = usage["prompt_tokens"], usage["completion_tokens"]
        metric = dict(input=tokens, output=generated, estimated=count, limit=limit,
                      ms=round(1000 * (time.monotonic() - start), 1))
        timings = data.get("timings") or {}
        if all(isinstance(timings.get(key), (int, float)) for key in ("prompt_ms", "predicted_ms")):
            metric["server_ms"] = round(timings["prompt_ms"] + timings["predicted_ms"], 2)
        self.metrics.append(metric)
        if (type(tokens) is not int or type(generated) is not int or
                not 0 < generated < limit or not 0 < tokens <= 1024 - limit or
                abs(tokens - count) > 1 or choice.get("finish_reason") != "stop" or
                msg.get("role") != "assistant" or not isinstance(msg.get("content"), str) or
                not msg["content"] or msg.get("tool_calls") or msg.get("function_call") or
                msg.get("reasoning_content") or msg.get("reasoning") or msg.get("refusal")):
            raise ValueError("回复截断、混杂或 token 计数不符")
        return choice

    async def __call__(self, q):
        packet = format_question(q)
        raw = (await self.generate(packet))["message"]["content"]
        self.metrics[-1].update(raw=raw, stage=q.stage)
        return decode(q, raw)


def tunnel(port):
    if not 1 <= port <= 65535:
        raise ValueError("无效转发端口")
    return httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=30)
