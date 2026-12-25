"""PC IF-01 backend bound to one llama.cpp preset. No board or model startup."""
import json
import time

import httpx

from device_io import no_duplicates
from model_config import LOCAL_MODEL
from parallel import Rejected, require
from .carrier import PRESET_SHA256, llama_packet, preset


class CarrierLlamaBackend:
    """Inject the group's inference_backend module for its IF-01 data classes."""
    carrier_preset_sha256 = PRESET_SHA256

    def __init__(self, api, *, port=18080):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Invalid local port')
        self.url = f'http://127.0.0.1:{port}/v1/chat/completions'
        self.api = api
        self.capabilities = api.BackendCapabilities(
            'pc-llama-carrier-source', json_schema_mode='fixed-gbnf', simulated_rate=False)
        self.grammar = preset()

    def generate(self, request):
        request.validate()
        if (not request.messages or request.grammar_or_schema is not None
                or request.temperature != 0 or request.simulated_tok_per_s is not None):
            raise ValueError('carrier-source requires messages, greedy decoding and the fixed preset')
        payload = llama_packet(request.messages, request.max_new_tokens, self.grammar)
        start = time.perf_counter()
        result = self.api.GenerateResponse(backend_name=self.capabilities.backend_name,
                                           model_id=LOCAL_MODEL, request_id=request.request_id,
                                           evidence='local-service-reported; GPU execution unverified')
        try:
            response = httpx.post(self.url, json=payload, timeout=150, trust_env=False)
            response.raise_for_status()
            data = json.loads(response.content, object_pairs_hook=no_duplicates)
            choices = data['choices']
            require(data['model'] == LOCAL_MODEL and isinstance(choices, list)
                    and len(choices) == 1, '模型标识或返回数量异常')
            choice = choices[0]
            result.backend_metrics.update(finish_reason=choice.get('finish_reason'))
            msg = choice['message']
            require(choice.get('finish_reason') == 'stop' and msg['role'] == 'assistant'
                    and isinstance(msg['content'], str) and msg['content']
                    and not any(msg.get(k) for k in ('reasoning', 'reasoning_content', 'tool_calls',
                                                     'function_call', 'refusal')), '回复截断或混杂')
            usage = data.get('usage') or {}
            for field in ('prompt_tokens', 'completion_tokens'):
                count = usage.get(field)
                if count is not None:
                    require(type(count) is int and count > 0, '无效 token 计数')
                    setattr(result, field, count)
                    result.metric_sources[field] = 'server usage'
            require(result.completion_tokens is None or result.completion_tokens < request.max_new_tokens,
                    '触及生成上限')
            result.text = msg['content']
        except (httpx.HTTPError, Rejected, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            result.ok = False
            code = 'transport_error' if isinstance(exc, httpx.HTTPError) else 'invalid_response'
            result.error = dict(code=code, message='No complete carrier-source response')
        result.total_ms = (time.perf_counter() - start) * 1000
        result.metric_sources['total_ms'] = 'client wall clock'
        return result
