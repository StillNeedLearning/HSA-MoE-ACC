"""IF-01 Harness inference contract. Standard library only; no model downloads.

HTTP timings are client observations, usage is server-reported, and optional
GPU readings describe the entire selected device. Artificial completion delay
never rewrites observed TTFT/TPOT or masquerades as hardware performance.
"""

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
import ipaddress
import json
import math
import re
import socket
import subprocess
import threading
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4


MAX_BODY = 8 << 20
SCHEMA_KEYS = {"type", "properties", "required", "additionalProperties", "items", "enum", "const",
               "minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems",
               "title", "description", "$schema"}
JSON_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def _number(value, name, minimum=0, positive=False):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid or value < minimum or (positive and value == 0):
        raise ValueError(f"{name} must be finite and {'positive' if positive else 'nonnegative'}")
    return value


def _strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def reject(_):
        raise ValueError("Nonfinite JSON number")

    def floating(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Nonfinite JSON number")
        return number

    return json.loads(text, object_pairs_hook=pairs, parse_constant=reject, parse_float=floating)


def _check_schema(schema, depth=0):
    if depth > 32 or not isinstance(schema, dict) or set(schema) - SCHEMA_KEYS:
        raise ValueError("Unsupported JSON Schema keyword or nesting")
    if "type" in schema and (not isinstance(schema["type"], str) or schema["type"] not in JSON_TYPES):
        raise ValueError("Schema type must be one supported JSON type")
    properties = schema.get("properties", {})
    if not isinstance(properties, dict) or not all(isinstance(k, str) for k in properties):
        raise ValueError("Invalid schema properties")
    for child in properties.values():
        _check_schema(child, depth + 1)
    required = schema.get("required", [])
    if (not isinstance(required, list) or not all(isinstance(x, str) for x in required)
            or len(set(required)) != len(required)):
        raise ValueError("Invalid required fields")
    if "additionalProperties" in schema and type(schema["additionalProperties"]) is not bool:
        raise ValueError("Only boolean additionalProperties is supported")
    if "items" in schema:
        _check_schema(schema["items"], depth + 1)
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        raise ValueError("enum must be a nonempty list")
    for key in ("minimum", "maximum"):
        if key in schema and (type(schema[key]) not in (int, float) or not math.isfinite(schema[key])):
            raise ValueError("Invalid schema numeric bound")
    for key in ("minLength", "maxLength", "minItems", "maxItems"):
        if key in schema and (type(schema[key]) is not int or schema[key] < 0):
            raise ValueError("Invalid schema size bound")


def _json_equal(a, b):
    # JSON booleans are not numbers, despite Python's True == 1.
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    return a == b


def _validate_json(value, schema):
    kind = schema.get("type")
    checks = {"object": isinstance(value, dict), "array": isinstance(value, list),
              "string": isinstance(value, str), "number": type(value) in (int, float),
              "integer": type(value) is int, "boolean": type(value) is bool, "null": value is None}
    if kind and not checks[kind]:
        raise ValueError("JSON does not match schema type")
    if "enum" in schema and not any(_json_equal(value, x) for x in schema["enum"]):
        raise ValueError("JSON is outside schema enum")
    if "const" in schema and not _json_equal(value, schema["const"]):
        raise ValueError("JSON differs from schema const")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        if not set(schema.get("required", [])) <= value.keys():
            raise ValueError("Required JSON field missing")
        if schema.get("additionalProperties") is False and value.keys() - properties.keys():
            raise ValueError("Additional JSON fields rejected")
        for key in value.keys() & properties.keys():
            _validate_json(value[key], properties[key])
    if isinstance(value, list) and "items" in schema:
        for item in value:
            _validate_json(item, schema["items"])
    if type(value) in (int, float):
        if value < schema.get("minimum", -math.inf) or value > schema.get("maximum", math.inf):
            raise ValueError("JSON number outside schema bounds")
    if isinstance(value, (str, list)):
        suffix = "Length" if isinstance(value, str) else "Items"
        if len(value) < schema.get("min" + suffix, 0) or len(value) > schema.get("max" + suffix, math.inf):
            raise ValueError("JSON length outside schema bounds")


@dataclass
class GenerateRequest:
    prompt: str | None = None
    messages: list[dict[str, str]] | None = None
    grammar_or_schema: dict[str, Any] | str | None = None
    max_new_tokens: int = 128
    temperature: float = 0.0
    simulated_tok_per_s: float | None = None
    request_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self):
        self.validate()

    def validate(self):
        if (self.prompt is None) == (self.messages is None):
            raise ValueError("Provide exactly one of prompt or messages")
        if self.prompt is not None and (not isinstance(self.prompt, str) or not self.prompt.strip()):
            raise ValueError("prompt must be nonempty text")
        if self.messages is not None:
            if not isinstance(self.messages, list) or not self.messages:
                raise ValueError("messages must be nonempty")
            for message in self.messages:
                if (not isinstance(message, dict) or set(message) - {"role", "content", "name", "tool_call_id"}
                        or message.get("role") not in ("system", "developer", "user", "assistant", "tool")
                        or not isinstance(message.get("content"), str)
                        or not all(isinstance(x, str) for x in message.values())):
                    raise ValueError("Only text chat messages are supported")
                if message["role"] == "tool" and not message.get("tool_call_id"):
                    raise ValueError("tool message requires tool_call_id")
            if not any(m["content"].strip() for m in self.messages):
                raise ValueError("messages have no text")
        if type(self.max_new_tokens) is not int or not 1 <= self.max_new_tokens <= 32768:
            raise ValueError("max_new_tokens must be in 1..32768")
        _number(self.temperature, "temperature")
        if self.temperature > 2:
            raise ValueError("temperature must be in 0..2")
        if self.simulated_tok_per_s is not None:
            _number(self.simulated_tok_per_s, "simulated_tok_per_s", positive=True)
        if not isinstance(self.request_id, str) or not self.request_id:
            raise ValueError("request_id required")
        if self.grammar_or_schema is not None:
            if isinstance(self.grammar_or_schema, dict):
                _check_schema(self.grammar_or_schema)
            elif self.grammar_or_schema != "json":
                raise ValueError("Use a supported JSON Schema or the string 'json'; raw grammars are unsupported")
        json.dumps(self.to_dict(), allow_nan=False)

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class BackendCapabilities:
    backend_name: str
    interface_version: str = "IF-01"
    messages: bool = True
    prompt: bool = True
    streaming_observation: bool = False
    json_schema_mode: str = "client-validation"
    gpu_device_sampling: bool = False
    simulated_rate: bool = True

    def to_dict(self):
        return asdict(self)


@dataclass
class TelemetrySample:
    backend_name: str
    model_id: str
    precision_mode: str = "unspecified"
    evidence: str = "unspecified"
    request_id: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    ttft_ms: float | None = None
    tpot_ms: float | None = None
    total_ms: float | None = None
    tok_per_s: float | None = None
    peak_vram_mb: float | None = None
    power_w: float | None = None
    throttled: bool = False
    simulated_tok_per_s: float | None = None
    unthrottled_total_ms: float | None = None
    throttle_delay_ms: float = 0.0
    effective_tok_per_s: float | None = None
    metric_sources: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    backend_metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)


@dataclass
class GenerateResponse(TelemetrySample):
    interface_version: str = "IF-01"
    text: str = ""
    parsed_json: Any = None
    ok: bool = True
    error: dict[str, str] | None = None


class InferenceBackend(ABC):
    @property
    @abstractmethod
    def capabilities(self) -> BackendCapabilities:
        """Describe configuration support, not verified device execution."""

    @abstractmethod
    def generate(self, request: GenerateRequest) -> GenerateResponse:
        """Bad caller arguments raise ValueError; runtime failures return ok=False."""

    def _response(self, request):
        return GenerateResponse(backend_name=self.capabilities.backend_name, model_id=self.model_id,
                                precision_mode=self.precision_mode, request_id=request.request_id)

    def _failure(self, request, code, started):
        result = self._response(request)
        result.ok = False
        result.error = {"code": code, "message": "Inference failed; no executable decision returned"}
        result.total_ms = (time.perf_counter() - started) * 1000
        result.metric_sources["total_ms"] = "client wall clock, failed request"
        return result


def _finish(result, request, started):
    stripped = result.text.strip()
    if stripped.startswith("```"):
        match = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", stripped, flags=re.DOTALL)
        if match:
            stripped = match[1].strip()
    try:
        parsed = _strict_json(stripped)
    except (ValueError, RecursionError):
        if request.grammar_or_schema is not None:
            raise ValueError("invalid_model_json") from None
        parsed = None
    if isinstance(request.grammar_or_schema, dict):
        _validate_json(parsed, request.grammar_or_schema)
    elif request.grammar_or_schema == "json" and not isinstance(parsed, dict):
        raise ValueError("JSON object required")
    result.parsed_json = parsed
    result.unthrottled_total_ms = (time.perf_counter() - started) * 1000
    if request.simulated_tok_per_s is not None:
        if result.completion_tokens is None:
            raise ValueError("Completion usage required for accurate throttling")
        result.throttled = True
        result.simulated_tok_per_s = request.simulated_tok_per_s
        remaining = result.completion_tokens / request.simulated_tok_per_s - (time.perf_counter() - started)
        delay_start = time.perf_counter()
        if remaining > 0:
            time.sleep(remaining)
        result.throttle_delay_ms = (time.perf_counter() - delay_start) * 1000 if remaining > 0 else 0.0
        result.notes.append("Artificial completion-release delay; observed TTFT/TPOT and decode rate are unchanged")
    result.total_ms = (time.perf_counter() - started) * 1000
    if result.completion_tokens is not None and result.total_ms > 0:
        result.effective_tok_per_s = result.completion_tokens * 1000 / result.total_ms
    result.metric_sources["total_ms"] = "client wall clock including optional artificial delay"
    return result


class MockRuleBackend(InferenceBackend):
    """Deterministic protocol fixture, not a language model or GPU baseline."""
    model_id = "mock-rules-v1"
    precision_mode = "rules"

    def __init__(self, response_text=None):
        if response_text is not None and not isinstance(response_text, str):
            raise ValueError("Mock response_text must be text")
        self.response_text = response_text

    @property
    def capabilities(self):
        return BackendCapabilities("mock-rule")

    def generate(self, request):
        request.validate()
        started = time.perf_counter()
        result = self._response(request)
        result.evidence = "mock"
        text = request.prompt if request.prompt is not None else "\n".join(m["content"] for m in request.messages)
        tool = "SCAN" if re.search(r"扫描|\bscan\b", text, re.I) else "STATUS" if re.search(
            r"状态|电量|\bstatus\b|\bbattery\b", text, re.I) else "STOP"
        result.text = (self.response_text if self.response_text is not None else
                       json.dumps({"agent_id": "rover-1", "tool": tool, "args": {}}, separators=(",", ":")))
        result.prompt_tokens = len(re.findall(r"\w+|[^\w\s]", text))
        result.completion_tokens = len(re.findall(r"\w+|[^\w\s]", result.text))
        if result.completion_tokens > request.max_new_tokens:
            return self._failure(request, "mock_output_exceeds_budget", started)
        result.metric_sources["tokens"] = "mock lexical units; not model tokenizer counts"
        result.notes.append("Mock rules only; no GPU, power, VRAM or model decode timing measured")
        try:
            return _finish(result, request, started)
        except ValueError:
            return self._failure(request, "invalid_model_json_or_schema", started)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _local_url(base_url, path):
    parsed = urlsplit(base_url)
    if parsed.scheme != "http" or "@" in parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("Use a loopback HTTP URL without credentials, query or fragment")
    try:
        local = parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        local = False
    if not local or parsed.port == 0:
        raise ValueError("Only local services or loopback SSH tunnels are supported")
    return base_url.rstrip("/") + path


def _read_gpu(index):
    try:
        completed = subprocess.run(
            ["nvidia-smi", f"--id={index}", "--query-gpu=memory.used,power.draw", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=0.75, check=False)
        if completed.returncode:
            return None, "nvidia-smi returned a nonzero exit code"
        fields = completed.stdout.strip().split(",")
        if len(fields) != 2:
            return None, "nvidia-smi returned an unexpected format"
        values = []
        for field_text in fields:
            try:
                values.append(_number(float(field_text.strip()), "GPU observation"))
            except ValueError:
                values.append(None)
        return {"vram_mb": values[0], "power_w": values[1]}, None
    except (OSError, subprocess.TimeoutExpired):
        return None, "nvidia-smi unavailable or timed out"


class _GpuSampler:
    def __init__(self, enabled, index):
        self.enabled, self.index = enabled, index
        self.stop_event = threading.Event()
        self.observations, self.reasons = [], []
        self.thread = None

    def start(self):
        if self.enabled:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def _run(self):
        while not self.stop_event.is_set():
            reading, reason = _read_gpu(self.index)
            if reason:
                self.reasons.append(reason)
                break
            self.observations.append((time.perf_counter(), reading))
            if self.stop_event.wait(0.2):
                break

    def finish(self, result, started, ended):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=1)
        samples = [value for when, value in self.observations if started <= when <= ended]
        memory = [s["vram_mb"] for s in samples if s["vram_mb"] is not None]
        power = [s["power_w"] for s in samples if s["power_w"] is not None]
        result.peak_vram_mb = max(memory) if memory else None
        result.power_w = sum(power) / len(power) if power else None
        result.backend_metrics["gpu_sample_count"] = len(samples)
        if samples:
            result.metric_sources["peak_vram_mb"] = "maximum sampled whole-device memory.used, MiB; not allocator peak"
            result.metric_sources["power_w"] = "mean sampled whole-device instantaneous power.draw, W; not model power"
        if not memory or not power:
            reason = ("GPU telemetry disabled" if not self.enabled else
                      "No usable GPU memory/power reading within inference window")
            result.notes.extend(self.reasons or [reason])
        result.notes.append("HTTP success does not verify GPU offload or configured precision")


class PCGPUBackend(InferenceBackend):
    """OpenAI-compatible local client; GPU execution is not inferred from HTTP."""

    def __init__(self, model_id, base_url="http://127.0.0.1:11434/v1", precision_mode="unspecified",
                 timeout_s=120, stream=True, collect_gpu_metrics=False, gpu_index=0):
        if not isinstance(model_id, str) or not model_id:
            raise ValueError("model_id required")
        _number(timeout_s, "timeout_s", positive=True)
        if type(gpu_index) is not int or gpu_index < 0:
            raise ValueError("gpu_index must be nonnegative")
        self.model_id, self.precision_mode = model_id, precision_mode
        self.url = _local_url(base_url, "/chat/completions")
        self.timeout_s, self.stream = timeout_s, stream
        self.collect_gpu_metrics, self.gpu_index = collect_gpu_metrics, gpu_index

    @property
    def capabilities(self):
        return BackendCapabilities("pc-gpu-http", streaming_observation=self.stream,
                                   json_schema_mode="forward-and-client-validate",
                                   gpu_device_sampling=self.collect_gpu_metrics)

    def generate(self, request):
        request.validate()
        started = time.perf_counter()
        result = self._response(request)
        result.evidence = "local-service-reported; GPU execution unverified"
        payload = {"model": self.model_id, "messages": request.messages if request.messages is not None else
                   [{"role": "user", "content": request.prompt}], "max_tokens": request.max_new_tokens,
                   "temperature": request.temperature, "stream": self.stream}
        if self.stream:
            payload["stream_options"] = {"include_usage": True}
        if isinstance(request.grammar_or_schema, dict):
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "if01_response", "strict": True, "schema": request.grammar_or_schema}}
        elif request.grammar_or_schema == "json":
            payload["response_format"] = {"type": "json_object"}
        sampler = _GpuSampler(self.collect_gpu_metrics, self.gpu_index)
        sampler.start()
        try:
            with _post(self.url, payload, self.timeout_s) as response:
                if response.headers.get_content_type() == "text/event-stream":
                    text, usage, first, last, chunks, model, reasoning = _stream(response, started, self.timeout_s)
                    result.text = text
                    if first is not None:
                        result.ttft_ms = (first - started) * 1000
                        result.metric_sources["ttft_ms"] = "client first nonempty SSE text chunk; may batch tokens"
                else:
                    value = _read_json(response)
                    result.text = value["choices"][0]["message"]["content"]
                    usage, model = value.get("usage"), value.get("model")
                    first, last, chunks = None, None, 1
                    reasoning = False
                    result.notes.append("Nonstreamed response: TTFT and TPOT unavailable")
            if not isinstance(result.text, str) or not result.text:
                raise ValueError("Empty or non-text model output")
            if isinstance(model, str) and model:
                result.model_id = model
            _usage(result, usage, request.max_new_tokens)
            details = usage.get("completion_tokens_details", {}) if isinstance(usage, dict) else {}
            reasoning = reasoning or (isinstance(details, dict) and bool(details.get("reasoning_tokens")))
            if (not reasoning and first is not None and last > first and chunks > 1
                    and (result.completion_tokens or 0) > 1):
                result.tpot_ms = (last - first) * 1000 / (result.completion_tokens - 1)
                result.tok_per_s = 1000 / result.tpot_ms
                result.metric_sources["tpot_ms"] = "text-chunk span / server-reported (completion_tokens - 1)"
                result.metric_sources["tok_per_s"] = "observed post-first-text decode average, not GPU kernel rate"
            else:
                result.notes.append("Decode timing unavailable: reasoning tokens, missing usage "
                                    "or insufficient text chunks")
            sampler.finish(result, started, time.perf_counter())
            result.metric_sources["precision_mode"] = "caller-declared; not verified"
            return _finish(result, request, started)
        except (TimeoutError, socket.timeout):
            code = "timeout"
        except HTTPError as exc:
            code = f"http_{exc.code}"
        except URLError as exc:
            code = "timeout" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "unavailable"
        except (ValueError, KeyError, IndexError, TypeError, UnicodeError, RecursionError):
            code = "invalid_response_or_schema"
        except OSError:
            code = "transport_error"
        sampler.finish(result, started, time.perf_counter())
        return self._failure(request, code, started)


def _post(url, payload, timeout):
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(data) > MAX_BODY:
        raise ValueError("Request exceeds size limit")
    request = Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    return build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=timeout)


def _read_json(response):
    data = response.read(MAX_BODY + 1)
    if len(data) > MAX_BODY:
        raise ValueError("Response exceeds size limit")
    return _strict_json(data.decode("utf-8"))


def _usage(result, usage, maximum):
    if usage is None:
        result.notes.append("Server omitted usage; tokenizer counts are unknown")
        return
    if not isinstance(usage, dict):
        raise ValueError("Invalid usage")
    for field_name in ("prompt_tokens", "completion_tokens"):
        value = usage.get(field_name)
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("Invalid token usage")
        setattr(result, field_name, value)
    if result.completion_tokens is not None and result.completion_tokens > maximum:
        raise ValueError("Server exceeded output token limit")
    result.metric_sources["tokens"] = "server-reported usage; no local tokenizer estimate"


def _stream(response, started, timeout):
    text, usage, first, last, chunks, model = [], None, None, None, 0, None
    data_lines, total, finished, done = [], 0, False, False
    reasoning = False

    def event(lines):
        nonlocal usage, first, last, chunks, model, finished, done, reasoning
        if not lines:
            return
        value = "\n".join(lines)
        if value == "[DONE]":
            done = True
            return
        payload = _strict_json(value)
        if not isinstance(payload, dict) or "error" in payload:
            raise ValueError("Invalid SSE event")
        if payload.get("usage") is not None:
            usage = payload["usage"]
        model = payload.get("model", model)
        choices = payload.get("choices", [])
        if not isinstance(choices, list) or len(choices) > 1:
            raise ValueError("Only one streamed choice is supported")
        if choices:
            choice = choices[0]
            if not isinstance(choice, dict) or not isinstance(choice.get("delta", {}), dict):
                raise ValueError("Invalid choice or delta")
            if choice.get("index", 0) != 0:
                raise ValueError("Unexpected choice index")
            delta = choice.get("delta", {})
            reasoning = reasoning or any(delta.get(key) for key in ("reasoning", "reasoning_content"))
            fragment = choice.get("delta", {}).get("content")
            if fragment is not None and not isinstance(fragment, str):
                raise ValueError("Non-text delta")
            if fragment:
                now = time.perf_counter()
                first = now if first is None else first
                last = now
                chunks += 1
                text.append(fragment)
            finished = finished or choice.get("finish_reason") is not None

    while not done:
        if time.perf_counter() - started > timeout:
            raise TimeoutError("Stream deadline exceeded")
        raw = response.readline((1 << 20) + 1)
        total += len(raw)
        if len(raw) > 1 << 20 or total > MAX_BODY:
            raise ValueError("SSE size limit exceeded")
        if not raw:
            event(data_lines)
            break
        line = raw.decode("utf-8").rstrip("\r\n")
        if not line:
            event(data_lines)
            data_lines = []
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip(" "))
        elif not (line.startswith(":") or line.startswith("event:") or line.startswith("id:")):
            raise ValueError("Invalid SSE framing")
    if not (finished or done):
        raise ValueError("Stream ended without completion")
    return "".join(text), usage, first, last, chunks, model, bool(reasoning)


class ZCU102HttpBackend(InferenceBackend):
    """Thin /generate adapter. The injected encoder owns tokenizer/ChatML.

    Its six-field payload must match the existing service. This module neither
    invents token IDs nor changes the board's fixed tool grammar or KV policy.
    """

    def __init__(self, request_encoder: Callable[[GenerateRequest], dict] | None = None,
                 base_url="http://127.0.0.1:8890", model_id="Qwen/Qwen3-0.6B", timeout_s=180):
        _number(timeout_s, "timeout_s", positive=True)
        self.url = _local_url(base_url, "/generate")
        self.request_encoder = request_encoder
        self.model_id, self.precision_mode = model_id, "fp4+int8-head"
        self.timeout_s = timeout_s

    @property
    def capabilities(self):
        return BackendCapabilities("zcu102-http", json_schema_mode="client-validation; fixed board grammar")

    def generate(self, request):
        request.validate()
        started = time.perf_counter()
        if self.request_encoder is None or request.temperature != 0:
            return self._failure(request, "encoder_required_or_temperature_unsupported", started)
        try:
            payload = self.request_encoder(request)
            if not isinstance(payload, dict) or set(payload) != {
                    "text", "prompt", "prompt_token_ids", "max_new_tokens", "perception", "protocol"}:
                raise ValueError("Encoder must supply the existing six-field board payload")
            ids = payload["prompt_token_ids"]
            if (not isinstance(ids, list) or not ids or any(type(x) is not int or x < 0 for x in ids)
                    or payload["max_new_tokens"] != request.max_new_tokens):
                raise ValueError("Invalid encoded token IDs or token budget")
            with _post(self.url, payload, self.timeout_s) as response:
                value = _read_json(response)
            telemetry = value["telemetry"]
            outputs = value["output_token_ids"]
            if (not isinstance(telemetry, dict) or telemetry.get("evidence") != "board" or not isinstance(outputs, list)
                    or any(type(x) is not int or x < 0 for x in outputs) or not outputs
                    or len(outputs) > request.max_new_tokens):
                raise ValueError("Incomplete board response")
            result = self._response(request)
            result.evidence = "board-reported"
            result.text = value["raw_output"]
            if not isinstance(result.text, str) or not result.text:
                raise ValueError("No board output")
            result.prompt_tokens, result.completion_tokens = len(ids), len(outputs)
            result.tok_per_s = _number(telemetry["tokens_per_second"], "board decode rate")
            result.model_id = telemetry["model_id"]
            result.backend_metrics["board"] = telemetry
            result.metric_sources["tokens"] = "encoded prompt IDs and returned output_token_ids"
            result.metric_sources["tok_per_s"] = "board-reported device decode rate; not client throughput"
            result.notes.append("Board endpoint supplies no TTFT/TPOT, GPU VRAM or power; these remain null")
            return _finish(result, request, started)
        except (TimeoutError, socket.timeout):
            code = "timeout"
        except HTTPError as exc:
            code = f"http_{exc.code}"
        except URLError:
            code = "unavailable"
        except (ValueError, KeyError, TypeError, UnicodeError, RecursionError):
            code = "invalid_board_response_or_schema"
        except OSError:
            code = "transport_error"
        return self._failure(request, code, started)
