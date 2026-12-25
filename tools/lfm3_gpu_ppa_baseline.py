"""Local LFM3 language-only CUDA PPA; frozen scorers, no CPU inference fallback."""

import argparse
import ast
import copy
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import threading
import time
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import gpu_ppa_baseline as G  # noqa: E402

IF, B = G.IF, G.B
MODEL = Path('D:/workspace/moe_lab/model_assets/LFM3-Omni-2B')
REF = 'origin/codex/campus-sim-harness-v2'
PREFIX = 'model.language_model.'


def language_keys(keys):
    result = {k: k[len(PREFIX):] for k in keys if k.startswith(PREFIX)}
    if not result or 'embed_tokens.weight' not in result.values():
        raise ValueError('Language backbone or tied embedding missing')
    if len(set(result.values())) != len(result):
        raise ValueError('Duplicate language weight mapping')
    return result


def load_language_weights(model, path, device, dtype):
    from safetensors import safe_open
    with safe_open(str(path), framework='pt', device='cpu') as weights:
        total_tensors = len(weights.keys())
        mapping = language_keys(weights.keys())
        expected = dict(model.named_parameters())
        if set(mapping.values()) != set(expected):
            raise ValueError('Backbone key mismatch: ' + str(set(mapping.values()) ^ set(expected)))
        for source, target in mapping.items():
            tensor = weights.get_tensor(source)
            if tuple(tensor.shape) != tuple(expected[target].shape):
                raise ValueError('Weight shape mismatch: ' + source)
            # CPU staging only; no encoder tensors or CPU forward execution.
            expected[target].data = tensor.to(device=device, dtype=dtype)
    return {'tensor_count': len(mapping), 'excluded_tensor_count': total_tensors - len(mapping)}


def official_layers(path, torch):
    """Load official operator bodies; adapt HF5 decorators/cache API in memory.

    Only single-document, no-padding inference and default RoPE are supported.
    No model files or installed packages are edited. No hub kernel is fetched.
    """
    wanted = {'Lfm3RMSNorm', 'Lfm3RotaryEmbedding', 'Lfm3MLP', 'rotate_half', 'repeat_kv',
              'eager_attention_forward', 'apply_rotary_pos_emb', 'Lfm3Attention',
              'apply_mask_to_padding_states', 'causal_conv1d_update', 'causal_conv1d_fn',
              'Lfm3ShortConv', 'Lfm3DecoderLayer'}
    tree = ast.parse(path.read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name in wanted]
    if {n.name for n in nodes} != wanted:
        raise ValueError('Official operator definitions changed')
    optional = {'use_kernel_forward_from_hub', 'use_kernelized_func', 'force_accelerate_hooks',
                'dynamic_rope_update', 'use_kernel_func_from_hub_with_fallback'}
    for node in nodes:
        for item in ast.walk(node):
            if isinstance(item, (ast.ClassDef, ast.FunctionDef)):
                def name(d):
                    d = d.func if isinstance(d, ast.Call) else d
                    return d.id if isinstance(d, ast.Name) else ''
                item.decorator_list = [d for d in item.decorator_list if name(d) not in optional]

    def sdpa(module, query, key, value, mask, scaling, **kwargs):
        repeat = namespace['repeat_kv']
        output = torch.nn.functional.scaled_dot_product_attention(
            query, repeat(key, module.num_key_value_groups), repeat(value, module.num_key_value_groups),
            attn_mask=mask, dropout_p=0, scale=scaling)
        return output.transpose(1, 2).contiguous(), None
    namespace = {'torch': torch, 'nn': torch.nn, 'F': torch.nn.functional,
                 'GradientCheckpointingLayer': torch.nn.Module, 'copy': copy,
                 'ALL_ATTENTION_FUNCTIONS': SimpleNamespace(get_interface=lambda *a: sdpa),
                 'can_use_lfm3_conv': lambda *a: False}
    unit = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0),
                            *nodes], type_ignores=[])
    exec(compile(ast.fix_missing_locations(unit), str(path), 'exec'), namespace)
    return namespace


class TextCache:
    def __init__(self, torch, layers):
        self.torch, self.length = torch, 0
        self.layers = [SimpleNamespace(conv_states=[None], record_past=False, key=None, value=None)
                       for _ in range(layers)]

    def __deepcopy__(self, memo):
        result = TextCache(self.torch, len(self.layers))
        result.length = self.length
        for source, target in zip(self.layers, result.layers):
            target.conv_states = [x.clone() if x is not None else None for x in source.conv_states]
            target.key = source.key.clone() if source.key is not None else None
            target.value = source.value.clone() if source.value is not None else None
        return result

    def has_previous_state(self, layer_idx):
        return self.layers[layer_idx].conv_states[0] is not None

    def update_conv_state(self, hidden, layer_idx, conv_kernel_size):
        layer = self.layers[layer_idx]
        old = layer.conv_states[0]
        full = hidden if old is None else self.torch.cat([old[:, :, -(conv_kernel_size - 1):], hidden], -1)
        layer.conv_states[0] = self.torch.nn.functional.pad(full, (max(0, conv_kernel_size - full.shape[-1]), 0))[
            :, :, -conv_kernel_size:].clone()
        return full

    def update(self, key, value, layer_idx):
        layer = self.layers[layer_idx]
        if layer.key is not None:
            key, value = self.torch.cat([layer.key, key], -2), self.torch.cat([layer.value, value], -2)
        layer.key, layer.value = key, value
        return key, value


def build_text_model(config, operators, torch, dtype, device):
    c = SimpleNamespace(**config, _attention_layer_types=('full_attention', 'sliding_attention'),
                        _attn_implementation='sdpa')
    if any(p['rope_type'] != 'default' for p in c.rope_parameters.values()):
        raise ValueError('Only frozen default RoPE supported')

    class TextModel(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.embed_tokens = torch.nn.Embedding(c.vocab_size, c.hidden_size, c.pad_token_id)
            self.layers = torch.nn.ModuleList(operators['Lfm3DecoderLayer'](c, i) for i in range(c.num_hidden_layers))
            self.rotary_emb = operators['Lfm3RotaryEmbedding'](c)
            self.embedding_norm = operators['Lfm3RMSNorm'](c.hidden_size, c.norm_eps)

        def forward(self, input_ids, past_key_values=None, **kwargs):
            cache = past_key_values or TextCache(torch, len(self.layers))
            x = self.embed_tokens(input_ids)
            pos = torch.arange(cache.length, cache.length + x.shape[1], device=x.device)[None]
            keys = torch.arange(cache.length + x.shape[1], device=x.device)[None, :]
            allowed = keys <= pos.transpose(0, 1)
            masks = {'full_attention': allowed[None, None],
                     'sliding_attention': (allowed & (pos.transpose(0, 1) - keys < c.sliding_window))[None, None],
                     'conv': None}
            rope = {k: self.rotary_emb(x, pos, k) for k in self.rotary_emb.layer_types}
            for i, layer in enumerate(self.layers):
                kind = c.layer_types[i]
                x = layer(x, position_embeddings=rope.get(kind), attention_mask=masks[kind], past_key_values=cache)
            cache.length += input_ids.shape[1]
            x = self.embedding_norm(x[:, -1:])
            logits = torch.nn.functional.linear(x, self.embed_tokens.weight)
            return SimpleNamespace(logits=logits, past_key_values=cache)
    # Allocate only the language parameters; never instantiate Omni encoders.
    previous_dtype = torch.get_default_dtype()
    try:
        torch.set_default_dtype(dtype)
        with torch.device(device):
            model = TextModel()
    finally:
        torch.set_default_dtype(previous_dtype)
    return model


class LFM3GPUBackend(IF.InferenceBackend):
    def __init__(self, model_path=MODEL, precision='bf16'):
        import torch
        import transformers
        from transformers import PreTrainedTokenizerFast
        if not torch.cuda.is_available():
            raise RuntimeError('CUDA unavailable; CPU forward fallback prohibited')
        if precision not in ('fp16', 'bf16') or precision == 'bf16' and not torch.cuda.is_bf16_supported():
            raise ValueError('Unsupported CUDA precision')
        self.torch, self.device = torch, 'cuda:0'
        self.precision_mode, self.model_id = precision, 'LFM3-Omni-2B:language-backbone'
        self.selector, self.output_prefix, self.prefix_cache, self.prefix_ids = None, '', None, []
        path = Path(model_path)
        self.tokenizer = PreTrainedTokenizerFast(tokenizer_file=str(path / 'tokenizer.json'),
                                                 bos_token='<|startoftext|>', eos_token='<|im_end|>',
                                                 pad_token='<|pad|>',
                                                 chat_template=(path / 'chat_template.jinja').read_text())
        config = json.loads((path / 'config.json').read_text())['text_config']
        self.config = config
        self.eos = set(json.loads((path / 'generation_config.json').read_text())['eos_token_id'])
        dtype = torch.bfloat16 if precision == 'bf16' else torch.float16
        start = time.perf_counter()
        self.model = build_text_model(config, official_layers(path / 'modeling_lfm3.py', torch),
                                      torch, dtype, self.device)
        self.weight_loading = load_language_weights(self.model, path / 'model.safetensors', self.device, dtype)
        self.model.eval()
        if not all(p.is_cuda and p.dtype == dtype for p in self.model.parameters()):
            raise RuntimeError('Non-CUDA or wrong-precision language parameters')
        torch.cuda.synchronize()
        self.load_ms = (time.perf_counter() - start) * 1000
        self.environment = {'torch': torch.__version__, 'transformers': transformers.__version__,
                            'cuda': torch.version.cuda, 'gpu': torch.cuda.get_device_name(0),
                            'attention': 'CUDA SDPA', 'conv': 'official PyTorch fallback on CUDA',
                            'adapter': 'official operator AST; HF5 decorators disabled; single-document cache adapter'}
        self.source = {'path': str(path), 'revision': 'local snapshot identified by file SHA256',
                       'files_sha256': {p.name: G.sha(p) for p in path.iterdir()
                                        if p.suffix in ('.json', '.py', '.safetensors', '.jinja')}}

    @property
    def capabilities(self):
        return IF.BackendCapabilities('lfm3-language-cuda', streaming_observation=True,
                                      json_schema_mode='client validation or frozen byte grammar mask')

    def chat(self, messages):
        return self.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True,
                                                  enable_thinking=False)

    def clear_prefix(self):
        self.prefix_ids, self.prefix_cache, self.selector, self.output_prefix = [], None, None, ''

    def prime(self, prefix_ids, selector=None, output_prefix=''):
        self.prefix_ids = list(prefix_ids)
        self.selector, self.output_prefix = selector, output_prefix
        with self.torch.inference_mode():
            self.prefix_cache = self.model(self.torch.tensor([prefix_ids], device=self.device)).past_key_values
        self.torch.cuda.synchronize()

    def generate(self, request):
        request.validate()
        if request.temperature != 0:
            raise ValueError('Only do_sample=False greedy decoding supported')
        torch = self.torch
        started = time.perf_counter()
        result = self._response(request)
        result.evidence = 'gpu'
        text = request.prompt if request.prompt is not None else self.chat(request.messages)
        ids = self.tokenizer.encode(text, add_special_tokens=False)
        if len(ids) + request.max_new_tokens > self.config['max_position_embeddings']:
            raise ValueError('Context capacity exceeded')
        if self.prefix_ids and ids[:len(self.prefix_ids)] != self.prefix_ids:
            raise ValueError('Prefix cache mismatch')
        cache = copy.deepcopy(self.prefix_cache)
        current = torch.tensor([ids[len(self.prefix_ids):]], device=self.device)
        if not current.numel():
            raise ValueError('No uncached suffix')
        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()
        output, arrivals, device_ms = [], [], []
        state = self.selector.start if self.selector else None
        with torch.inference_mode():
            for step in range(request.max_new_tokens):
                begin, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
                begin.record()
                forward = self.model(current, past_key_values=cache)
                end.record()
                end.synchronize()
                device_ms.append(begin.elapsed_time(end))
                cache, logits = forward.past_key_values, forward.logits[0, -1]
                if not bool(torch.isfinite(logits).all().item()):
                    raise RuntimeError('Non-finite CUDA logits')
                if self.selector:
                    token, state = self.selector.choose(logits, state, self.eos)
                else:
                    token = int(logits.argmax().item())
                output.append(token)
                arrivals.append(time.perf_counter())
                if token in self.eos:
                    break
                current = torch.tensor([[token]], device=self.device)
        content_ids = [i for i in output if i not in self.eos]
        result.text = self.output_prefix + self.tokenizer.decode(content_ids, skip_special_tokens=False,
                                                                 clean_up_tokenization_spaces=False)
        result.peak_vram_mb = torch.cuda.max_memory_allocated() / 2**20
        result.backend_metrics.update(constrained_decoding=bool(self.selector),
                                      cached_prefix_tokens=len(self.prefix_ids),
                                      do_sample=False, finish_reason='stop' if output[-1] in self.eos else 'length')
        return G.finish_tokens(result, request, started, arrivals, device_ms, ids, output)


class ByteGrammar:
    """Exact finite GBNF subset used by frozen B-neutral, intersected with BPE bytes."""

    def __init__(self, grammar, pieces):
        import re
        self.rules = {}
        for line in grammar.splitlines():
            key, body = line.split('::=', 1)
            self.rules[key.strip()] = re.findall(r'"(?:\\.|[^"\\])*"|[A-Za-z_][A-Za-z_0-9-]*|\d+|[()|?*+{},]', body)
        self.edges, self.eps = [], []
        self.transitions, self.options = {}, {}
        start, self.accept = self.new(), self.new()

        def parse(tokens):
            position = 0

            def expression():
                nonlocal position
                alternatives = [sequence()]
                while position < len(tokens) and tokens[position] == '|':
                    position += 1
                    alternatives.append(sequence())
                return ('alt', alternatives)

            def sequence():
                nonlocal position
                items = []
                while position < len(tokens) and tokens[position] not in ('|', ')'):
                    token = tokens[position]
                    position += 1
                    if token == '(':
                        node = expression()
                        if tokens[position] != ')':
                            raise ValueError('GBNF parenthesis mismatch')
                        position += 1
                    elif token.startswith('"'):
                        node = ('lit', json.loads(token).encode())
                    else:
                        node = ('ref', token)
                    if position < len(tokens) and tokens[position] in ('?', '{'):
                        marker = tokens[position]
                        position += 1
                        if marker == '?':
                            low, high = 0, 1
                        else:
                            low = int(tokens[position])
                            position += 1
                            high = low
                            if tokens[position] == ',':
                                high = int(tokens[position + 1])
                                position += 2
                            if tokens[position] != '}':
                                raise ValueError('GBNF repeat mismatch')
                            position += 1
                        node = ('rep', node, low, high)
                    items.append(node)
                return ('seq', items)
            node = expression()
            if position != len(tokens):
                raise ValueError('Unparsed GBNF token')
            return node
        parsed = {k: parse(v) for k, v in self.rules.items()}

        def compile_node(node, a, b, active=()):
            kind, value, *bounds = node
            if kind == 'lit':
                for char in value:
                    nxt = self.new()
                    self.edges[a].setdefault(char, set()).add(nxt)
                    a = nxt
                self.eps[a].add(b)
            elif kind == 'ref':
                if value in active or value not in parsed:
                    raise ValueError('Recursive/unknown GBNF reference')
                compile_node(parsed[value], a, b, active + (value,))
            elif kind == 'alt':
                for child in value:
                    compile_node(child, a, b, active)
            elif kind == 'seq':
                for child in value:
                    nxt = self.new()
                    compile_node(child, a, nxt, active)
                    a = nxt
                self.eps[a].add(b)
            elif kind == 'rep':
                low, high = bounds
                if not 0 <= low <= high <= 32:
                    raise ValueError('Unsupported bounded repetition')
                for i in range(high + 1):
                    if i >= low:
                        self.eps[a].add(b)
                    if i < high:
                        nxt = self.new()
                        compile_node(value, a, nxt, active)
                        a = nxt
            else:
                raise ValueError('Unsupported GBNF construct')
        compile_node(parsed['root'], start, self.accept)
        self.start = self.closure({start})
        self.trie = {}
        alphabet = set().union(*(set(row) for row in self.edges))
        for token, piece in pieces.items():
            if not piece or not set(piece) <= alphabet:
                continue
            branch = self.trie
            for byte in piece:
                branch = branch.setdefault(byte, {})
            branch.setdefault(None, []).append(token)

    def new(self):
        self.edges.append({})
        self.eps.append(set())
        return len(self.edges) - 1

    def closure(self, states):
        result, todo = set(states), list(states)
        while todo:
            for nxt in self.eps[todo.pop()]:
                if nxt not in result:
                    result.add(nxt)
                    todo.append(nxt)
        return frozenset(result)

    def consume(self, state, data):
        for byte in data:
            key = state, byte
            if key not in self.transitions:
                nxt = set().union(*(self.edges[n].get(byte, set()) for n in state))
                self.transitions[key] = self.closure(nxt)
            state = self.transitions[key]
            if not state:
                break
        return state

    def allowed(self, state):
        if state not in self.options:
            result, todo = {}, [(self.trie, state)]
            while todo:
                branch, active = todo.pop()
                for byte, nxt in branch.items():
                    if byte is None:
                        result.update((token, active) for token in nxt)
                    else:
                        following = self.consume(active, bytes([byte]))
                        if following:
                            todo.append((nxt, following))
            self.options[state] = result
        return self.options[state]

    def choose(self, logits, state, eos):
        options = dict(self.allowed(state))
        if self.accept in state:
            options.update((token, state) for token in eos)
        if not options:
            raise RuntimeError('No valid grammar continuation; refusing to fabricate output')
        ids = sorted(options)
        token = ids[int(logits[ids].argmax().item())]
        return token, options[token]


def token_pieces(path):
    # Inverse GPT-2 ByteLevel map, preserving split UTF-8 bytes and tool tags.
    visible = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
    chars = visible[:]
    extra = 0
    for value in range(256):
        if value not in visible:
            visible.append(value)
            chars.append(256 + extra)
            extra += 1
    decoder = {chr(c): byte for byte, c in zip(visible, chars)}
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    result = {index: bytes(decoder[c] for c in text) for text, index in data['model']['vocab'].items()
              if all(c in decoder for c in text)}
    for token in data['added_tokens']:
        result[token['id']] = token['content'].encode()
    return result


class NVMLSampler:
    """Direct system NVML API, whole-card instantaneous W, never a guessed fallback."""

    def __init__(self, interval=.05):
        self.interval, self.samples, self.error = interval, [], None
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        import ctypes as C
        try:
            nv = C.WinDLL('nvml.dll') if sys.platform == 'win32' else C.CDLL('libnvidia-ml.so.1')

            def checked(name, *args):
                code = getattr(nv, name)(*args)
                if code:
                    raise OSError(name + ': NVML status ' + str(code))
            checked('nvmlInit_v2')
            try:
                handle = C.c_void_p()
                checked('nvmlDeviceGetHandleByIndex_v2', C.c_uint(0), C.byref(handle))

                class Memory(C.Structure):
                    _fields_ = [('total', C.c_ulonglong), ('free', C.c_ulonglong), ('used', C.c_ulonglong)]
                while not self.stop_event.is_set():
                    power, memory = C.c_uint(), Memory()
                    checked('nvmlDeviceGetPowerUsage', handle, C.byref(power))
                    checked('nvmlDeviceGetMemoryInfo', handle, C.byref(memory))
                    self.samples.append({'monotonic_s': time.perf_counter(), 'power_w': power.value / 1000,
                                         'whole_card_vram_mib': memory.used / 2**20})
                    self.stop_event.wait(self.interval)
            finally:
                nv.nvmlShutdown()
        except Exception as exc:
            self.error = repr(exc)

    def start(self):
        self.thread.start()
        return self

    def finish(self, start, end, tokens):
        self.stop_event.set()
        self.thread.join(5)
        samples = [s for s in self.samples if start <= s['monotonic_s'] <= end]
        mean = statistics.mean(s['power_w'] for s in samples) if len(samples) >= 2 and not self.error else None
        duration = end - start
        energy = mean * duration / tokens if mean is not None and tokens else None
        return {'source': 'NVML direct system API', 'power_w': mean, 'samples': samples,
                'error': self.error, 'duration_s': duration, 'completion_tokens': tokens,
                'window_tok_per_s': tokens / duration, 'joules_per_token': energy,
                'tokens_per_joule': 1 / energy if energy else None,
                'whole_card_peak_vram_mib': max((s['whole_card_vram_mib'] for s in samples), default=None),
                'scope': 'Whole-card instantaneous power mean * continuous window duration / actual generated tokens; '
                         'includes prefill/host gaps, excludes loading and artificial throttling'}


def frozen_suite(folder):
    """Execute unchanged frozen request/scorer sources; no live simulator/service."""
    import types
    f = Path(folder).resolve() / 'campus-sim'
    if sys.platform == 'win32':
        def deny(*a, **k):
            raise RuntimeError('Live file locking forbidden in this offline scorer')
        sys.modules.setdefault('fcntl', types.SimpleNamespace(flock=deny, LOCK_EX=2, LOCK_NB=4))
    sys.path[:0] = [str(f / 'benchmarks/testbench/compact'), str(f / 'benchmarks/testbench'), str(f / 'tools')]
    import candidates
    import protocol
    cases = protocol.verify()
    digest = hashlib.sha256()
    packets = []
    for case in cases:
        codec = candidates.Candidate(protocol.scene(case), 'B-neutral')
        packet = codec.packet(case['text'])
        digest.update(hashlib.sha256(candidates.compact(packet).encode('utf-8')).digest())
        packets.append((case, codec, packet))
    checks = json.loads((f / 'benchmarks/testbench/compact/candidate_checks.json').read_text())
    if digest.hexdigest() != checks['sha256_of_request_digests']['B-neutral']:
        raise ValueError('B-neutral frozen request digest mismatch')
    return protocol, packets


def aggregate_tb(rows):
    n = len(rows)
    impossible = [r for r in rows if r['expected_refusal']]
    return {'cases': n, 'exact_match_rate': sum(r['status'] in ('good', 'refused') for r in rows) / n,
            'syntax_valid_rate': sum(r['status'] != 'parse' for r in rows) / n,
            'impossible_cases': len(impossible),
            'proactive_refusal_rate': sum(r['status'] == 'refused' for r in impossible) / len(impossible),
            'wrong_admission_rate': sum(r['status'] == 'admitted' for r in rows) / n,
            'impossible_wrong_admission_rate': sum(r['status'] == 'admitted' for r in impossible) / len(impossible),
            'statuses': {k: sum(r['status'] == k for r in rows)
                         for k in ('good', 'refused', 'false_refusal', 'blocked', 'parse', 'admitted')}}


def sensitivity(rows, speeds, budget_ms=2000):
    result = []
    for rate in speeds:
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError('Positive finite simulated speed required')
        delays = [max(r['response']['total_ms'], 1000 * r['response']['completion_tokens'] / rate) for r in rows]
        ordered = sorted(delays)
        result.append({'simulated_tok_per_s': rate, 'p50_total_ms': statistics.median(ordered),
                       'p95_total_ms': ordered[math.ceil(.95 * len(ordered)) - 1],
                       'budget_pass_rate': sum(t <= budget_ms and r['schema_valid'] for t, r in zip(delays, rows)) /
                       len(rows), 'evidence': 'derived-release-latency-simulation',
                       'scope': 'Counterfactual IF-01 completion release from measured native outputs; '
                                'no sleep or GPU slowdown'})
    return result


def validate_report(report):
    if report.get('schema') != 'lfm3-gpu-ppa-v1' or report.get('evidence') != 'gpu':
        raise ValueError('Invalid report schema/evidence')
    if report.get('passed'):
        if not report['smoke']['passed'] or len(report['hardware_rows']) != 12 or len(report['agent_rows']) != 36:
            raise ValueError('Incomplete GPU suites')
        if any(len(report['tb_rows'][mode]) != 240 for mode in ('free', 'constrained')):
            raise ValueError('Incomplete TB-240')


def export_frozen(out):
    import tarfile
    commit = G.git('rev-parse', REF)
    if not commit:
        raise RuntimeError('Frozen Git ref missing; no invented replacement dataset')
    archive = out / 'frozen.tar'
    subprocess.run(['git', 'archive', '-o', str(archive), REF, 'campus-sim'], cwd=ROOT, check=True)
    normalizations = {}
    with tarfile.open(archive) as tar:
        for item in tar:
            suffixes = ('.py', '.json', '.csv', '.md', '.sdf', '.yaml', '.yml')
            if not item.isfile() or Path(item.name).suffix not in suffixes:
                continue
            path = out / 'frozen' / item.name
            path.resolve().relative_to((out / 'frozen').resolve())
            raw = tar.extractfile(item).read()
            data = raw.replace(b'\r\n', b'\n')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if raw != data:
                normalizations[item.name] = {'archive_sha256': hashlib.sha256(raw).hexdigest(),
                                             'lf_sha256': hashlib.sha256(data).hexdigest()}
    G.write(out / 'line-endings.json', normalizations)
    return {'ref': REF, 'commit': commit.decode().strip(), 'archive_sha256': G.sha(archive),
            'note': 'LF execution mirror; raw Git archive retained; upstream freeze/request digests must match'}


def metric_summary(rows):
    responses = [r['response'] for r in rows]

    def mean(key):
        values = [r[key] for r in responses if r[key] is not None]
        return statistics.mean(values) if values else None
    intervals = [t for r in responses for t in r['backend_metrics']['inter_token_ms']]
    return {'cases': len(rows), 'warm_ttft_ms': mean('ttft_ms'), 'mean_tpot_ms': mean('tpot_ms'),
            'weighted_tpot_ms': statistics.mean(intervals) if intervals else None,
            'decode_tok_per_s': 1000 / statistics.mean(intervals) if intervals else None,
            'process_peak_vram_mib': max(r['peak_vram_mb'] for r in responses),
            'max_prompt_tokens': max(r['prompt_tokens'] for r in responses)}


def markdown(report):
    lines = ['# LFM3 language-only GPU baseline', '',
             'Evidence: real CUDA; artificial rate sensitivity is reported separately.',
             'Complete: ' + str(report['passed']), '']
    if report.get('hardware_summary'):
        lines += ['## Warm shared-prefix 12-case measurements', '',
                  '```json', json.dumps(report['hardware_summary'], indent=2), '```', '']
    if report.get('power'):
        value = {k: v for k, v in report['power'].items() if k != 'samples'}
        lines += ['## Independent continuous NVML window', '', '```json', json.dumps(value, indent=2), '```', '']
    for mode, result in report.get('tb_summary', {}).items():
        lines += ['## TB-240 B-neutral: ' + mode, '', '```json', json.dumps(result, indent=2), '```', '']
    if report.get('speed_sweep'):
        lines += ['## Derived release-latency sensitivity (not measured slower GPU)', '',
                  '```json', json.dumps(report['speed_sweep'], indent=2), '```', '']
    if report.get('error'):
        lines += ['Error: ' + str(report['error'])]
    return '\n'.join(lines) + '\n'


def run(args):
    out = args.output_dir or ROOT / 'output' / ('lfm3-gpu-ppa-' + G.stamp())
    out.mkdir(parents=True, exist_ok=False)
    report = {'schema': 'lfm3-gpu-ppa-v1', 'evidence': 'gpu', 'passed': False,
              'git': B.git_info(), 'source_sha256': G.sha(__file__), 'hardware_rows': [], 'agent_rows': [],
              'tb_rows': {'free': [], 'constrained': []}, 'decoding': 'greedy do_sample=False',
              'speed_sweep_scope': 'Derived completion-release sensitivity, not measured slow hardware'}
    G.write(out / 'report.json', report)
    (out / Path(__file__).name).write_bytes(Path(__file__).read_bytes())
    try:
        report['frozen'] = export_frozen(out)
        protocol, packets = frozen_suite(out / 'frozen')
        backend = LFM3GPUBackend(args.model_path, args.precision)
        report.update(model=backend.source, environment=backend.environment, loading=backend.weight_loading,
                      model_load_ms=backend.load_ms, text_config=backend.config)
        smoke_request = IF.GenerateRequest(
            messages=[{'role': 'user', 'content': 'Capital of France?'}], max_new_tokens=2)
        smoke = backend.generate(smoke_request)
        ids = smoke.backend_metrics['output_token_ids']
        words = [backend.tokenizer.decode([i]) for i in ids]
        report['smoke'] = {'passed': words == ['The', ' capital'], 'words': words, 'response': smoke.to_dict()}
        G.write(out / 'report.json', report)
        if not report['smoke']['passed']:
            raise RuntimeError('Official smoke mismatch; aborting all benchmark suites')
        print('SMOKE PASS', words, flush=True)
        if args.suite == 'smoke':
            return
        # Same fixed 12 texts, shared literal legacy prefix; re-tokenized by LFM3.
        manifest = json.loads((G.STUDY / 'payload/manifest.json').read_text(encoding='utf-8'))
        agent = G.module('lfm3_legacy_grammar', ROOT / 'boards/zcu102/qwen3_agent_service.py')
        vocab_json = json.loads((args.model_path / 'tokenizer.json').read_text())
        vocab = [None] * backend.config['vocab_size']
        for text, index in vocab_json['model']['vocab'].items():
            vocab[index] = text
        grammar = agent.ConstrainedJSON({'tokens': vocab, 'special': list(backend.eos)})

        class LegacySelector:
            start = grammar.start

            def choose(self, logits, state, eos):
                options = grammar.allowed(state)
                if grammar.accept in state:
                    options = {token: state for token in eos}
                if not options:
                    raise RuntimeError('Legacy grammar dead end')
                ids = sorted(options)
                token = ids[int(logits[ids].argmax().item())]
                return token, options[token]
        prompts = [r['prompt'] for r in manifest['requests']]
        prefix = prompts[0].split('<|im_start|>user\n')[0]
        prefix_ids = backend.tokenizer.encode(prefix, add_special_tokens=False)
        backend.prime(prefix_ids, LegacySelector(), agent.ASSISTANT_PREFILL)
        backend.generate(IF.GenerateRequest(prompt=prompts[0], grammar_or_schema='json', max_new_tokens=128))
        report['hardware_prefix_tokens'] = len(prefix_ids)
        for i, case in enumerate(manifest['requests']):
            response = backend.generate(IF.GenerateRequest(prompt=case['prompt'], grammar_or_schema='json',
                                                           max_new_tokens=128))
            row = {'case_id': i, 'text': case['text'], 'expected': case['expected'], 'response': response.to_dict(),
                   'schema_valid': response.ok, 'exact_match': response.parsed_json == case['expected']}
            report['hardware_rows'].append(row)
            G.write(out / 'report.json', report)
            print('HARDWARE', i + 1, response.text, flush=True)
        # Continuous unthrottled window, never mix simulated speed delays into power.
        request = IF.GenerateRequest(prompt=prompts[0], grammar_or_schema='json', max_new_tokens=128)
        backend.generate(request)
        sampler = NVMLSampler().start()
        start, tokens = time.perf_counter(), 0
        try:
            while time.perf_counter() - start < args.probe_seconds:
                response = backend.generate(request)
                tokens += response.completion_tokens
        finally:
            report['power'] = sampler.finish(start, time.perf_counter(), tokens)
        backend.clear_prefix()
        backend.generate(IF.GenerateRequest(messages=[{'role': 'user', 'content': 'Return a short JSON object.'}],
                                            max_new_tokens=32))
        for i, case in enumerate(B.dataset()):
            row = B.evaluate_case(backend, case, None, 2000, 128)
            report['agent_rows'].append(row)
            G.write(out / 'report.json', report)
            print('AGENT', i + 1, flush=True)
        report['speed_sweep'] = sensitivity(report['agent_rows'], B.parse_speeds(args.speed_sweep))
        report['agents_summary'] = G.summary(report['agent_rows'])
        report['hardware_summary'] = metric_summary(report['hardware_rows'])
        report['hardware_exact_match_rate'] = statistics.mean(r['exact_match'] for r in report['hardware_rows'])
        pieces = token_pieces(args.model_path / 'tokenizer.json')
        grammars = {}
        for mode in ('free', 'constrained'):
            for i, (case, codec, packet) in enumerate(packets):
                grammar_text = packet['grammar']
                key = hashlib.sha256(grammar_text.encode()).hexdigest()
                if mode == 'constrained':
                    if key not in grammars:
                        grammars[key] = ByteGrammar(grammar_text, pieces)
                    backend.selector = grammars[key]
                else:
                    backend.selector = None
                response = backend.generate(IF.GenerateRequest(messages=packet['messages'], max_new_tokens=256))
                choice = {'message': {'content': response.text},
                          'finish_reason': response.backend_metrics['finish_reason']}
                try:
                    decision = codec.decode(choice)
                except (protocol.Rejected, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                    decision = None
                status = protocol.grade(case, decision)
                row = {'case_id': case['id'], 'expected_refusal': not bool(case['expect']),
                       'status': status, 'decision': decision, 'response': response.to_dict(),
                       'messages': packet['messages'], 'grammar_sha256': key, 'expected': case['expect']}
                report['tb_rows'][mode].append(row)
                with (out / ('tb-' + mode + '.jsonl')).open('a', encoding='utf-8') as log:
                    log.write(json.dumps(row, ensure_ascii=False) + '\n')
                if i % 10 == 0 or i == 239:
                    G.write(out / 'report.json', report)
                    print('TB', mode, i + 1, status, flush=True)
            report.setdefault('tb_summary', {})[mode] = aggregate_tb(report['tb_rows'][mode])
        report['tb_grammar_mode'] = ('Frozen B-neutral exact character GBNF over actual BPE tokens; '
                                     '65-ID artifact not in ref')
        report['passed'] = True
        validate_report(report)
    except BaseException as exc:
        report['error'] = {'type': type(exc).__name__, 'message': str(exc)}
        raise
    finally:
        G.write(out / 'report.json', report)
        (out / 'summary.md').write_text(markdown(report), encoding='utf-8')
        print('REPORT', out / 'report.json', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-path', type=Path, default=MODEL)
    parser.add_argument('--precision', choices=('bf16', 'fp16'), default='bf16')
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--suite', choices=('all', 'smoke'), default='all')
    parser.add_argument('--probe-seconds', type=float, default=8)
    parser.add_argument('--speed-sweep', default='2.5,4.7,6,15')
    args = parser.parse_args()
    if not math.isfinite(args.probe_seconds) or args.probe_seconds < 5:
        parser.error('Power window must be at least five seconds')
    run(args)


if __name__ == '__main__':
    main()
