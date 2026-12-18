"""Opt-in IF-01 planner. Inject the backend and its own GenerateRequest class.

    planner = partial(infer_if01, backend=backend, request_cls=GenerateRequest)
    hub = Harness(backend=planner)

The scheduler still re-reads the world and authorizes the plan before execution.
"""
import asyncio
import json

from device_io import no_duplicates
from parallel import Rejected, require
from .compact import Compact


async def infer_if01(job, snapshot, backend, request_cls, *, variant='AB', max_new_tokens=256):
    """Request one JSON decision. No retries, free-text fallback or device calls."""
    require(variant in ('AA', 'AB'), 'IF-01 不支持通过原始 GBNF 约束短文本')
    try:
        caps = backend.capabilities
        require(caps.interface_version == 'IF-01' and caps.messages, '推理后端不支持 IF-01 消息接口')
        codec = Compact(snapshot, variant)
        schema = codec.schema()
        require(isinstance(schema, dict) and schema, '缺少 IF-01 JSON Schema')
        request = request_cls(messages=codec.messages(job['text']), grammar_or_schema=schema,
                              max_new_tokens=max_new_tokens, temperature=0)
        # IF-01 generate() blocks on HTTP. Keep the scheduler's event loop responsive.
        result = await asyncio.to_thread(backend.generate, request)
        require(result.interface_version == 'IF-01' and result.request_id == request.request_id
                and result.backend_name == caps.backend_name, 'IF-01 响应与请求不匹配')
        job['modelOutput'] = result.to_dict()
        job['metrics'].update(model=result.model_id, backend_name=result.backend_name,
                              schema_mode=caps.json_schema_mode, elapsed_ms=result.total_ms,
                              prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens,
                              ttft_ms=result.ttft_ms, tpot_ms=result.tpot_ms,
                              decode_tps=result.tok_per_s, recomputed_tokens=None)
        require(result.ok is True and result.error is None, 'IF-01 推理失败，未派单')
        # This IF-01 revision does not expose finish_reason. Never run a capped reply.
        require(result.completion_tokens is None or result.completion_tokens < max_new_tokens,
                'IF-01 输出触及生成上限，无法确认完整结束')
        require(isinstance(result.parsed_json, dict) and isinstance(result.text, str)
                and result.parsed_json == json.loads(result.text, object_pairs_hook=no_duplicates),
                'IF-01 响应缺少一致的 JSON 原文与解析结果')
        return codec.decode(result.text)
    except (AttributeError, KeyError, ValueError, TypeError, RecursionError, OSError) as exc:
        raise Rejected('IF-01 请求或响应异常，未重试') from exc
