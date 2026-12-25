"""Fast offline contracts; no large model loading and no hardware metrics claimed."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tools import lfm3_gpu_ppa_baseline as L


def test_language_filter_excludes_all_encoders():
    keys = ['model.language_model.embed_tokens.weight', 'model.language_model.layers.0.conv.weight',
            'model.audio_encoder.weight', 'model.vision_encoder.weight', 'model.depth_decoder.weight']
    assert L.language_keys(keys) == {keys[0]: 'embed_tokens.weight', keys[1]: 'layers.0.conv.weight'}


@pytest.mark.parametrize('keys', [[], ['model.audio_encoder.weight'], ['model.language_model.layers.0.weight']])
def test_missing_backbone_rejected(keys):
    with pytest.raises(ValueError):
        L.language_keys(keys)


def test_loading_only_expected_language_tensors():
    import torch
    model = torch.nn.Module()
    model.embed_tokens = torch.nn.Embedding(4, 3)
    reads = []

    class Reader:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def keys(self):
            return ['model.language_model.embed_tokens.weight', 'model.audio_encoder.weight']

        def get_tensor(self, key):
            reads.append(key)
            assert key.startswith(L.PREFIX)
            return torch.arange(12).reshape(4, 3).float()

    with patch('safetensors.safe_open', return_value=Reader()):
        report = L.load_language_weights(model, 'unused', 'cpu', torch.float32)
    assert report == {'tensor_count': 1, 'excluded_tensor_count': 1}
    assert reads == ['model.language_model.embed_tokens.weight']
    assert model.embed_tokens.weight.tolist() == torch.arange(12).reshape(4, 3).tolist()


def test_cuda_unavailable_is_hard_failure():
    import torch
    import transformers  # noqa: F401
    with patch.object(torch.cuda, 'is_available', return_value=False):
        with pytest.raises(RuntimeError, match='fallback prohibited'):
            L.LFM3GPUBackend(Path('unused'))


@pytest.mark.parametrize('text,accepted', [('UNKNOWN', True), ('GOTO A', True), ('GOTO B', True),
                                           ('GOTO C', False), ('UNKNOWN extra', False), ('GOTO', False)])
def test_grammar_language(text, accepted):
    pieces = {i: bytes([i]) for i in range(128)}
    grammar = L.ByteGrammar('root ::= "UNKNOWN" | "GOTO " ("A" | "B")', pieces)
    state = grammar.consume(grammar.start, text.encode())
    assert (grammar.accept in state) is accepted


def test_utf8_split_and_multi_byte_token_mask():
    import torch
    data = '通信塔'.encode()
    pieces = {0: data[:2], 1: data[2:], 2: data, 3: b'MARS'}
    grammar = L.ByteGrammar('root ::= "通信塔"', pieces)
    logits = torch.tensor([1., 0., 2., 100.])
    token, state = grammar.choose(logits, grammar.start, {9})
    assert token == 2 and grammar.accept in state
    token, _ = grammar.choose(torch.zeros(10), state, {9})
    assert token == 9


def test_grammar_budgeted_repeat_and_field_order():
    grammar = L.ByteGrammar('root ::= "[" item ("," item){0,2} "]"\nitem ::= "A" | "B"', {})
    for value in ('[A]', '[A,B]', '[B,B,A]'):
        assert grammar.accept in grammar.consume(grammar.start, value.encode())
    for value in ('[]', '[A,B,B,A]', '[C]'):
        assert grammar.accept not in grammar.consume(grammar.start, value.encode())


def test_grammar_no_valid_token_never_fabricates():
    import torch
    grammar = L.ByteGrammar('root ::= "ABC"', {0: b'Z'})
    with pytest.raises(RuntimeError, match='fabricate'):
        grammar.choose(torch.zeros(2), grammar.start, {1})


def test_recursive_rules_rejected():
    with pytest.raises(ValueError):
        L.ByteGrammar('root ::= root', {})


def test_metric_summary_separates_process_memory_and_forward_time():
    rows = [{'response': {'ttft_ms': 10., 'tpot_ms': 5., 'peak_vram_mb': 100., 'prompt_tokens': 10,
                          'backend_metrics': {'inter_token_ms': [4., 6.]}}}]
    result = L.metric_summary(rows)
    assert result['warm_ttft_ms'] == 10
    assert result['decode_tok_per_s'] == 200
    assert result['process_peak_vram_mib'] == 100
    assert 'power_w' not in result


def test_tb_rates_use_impossible_denominator():
    rows = [{'status': 'good', 'expected_refusal': False}, {'status': 'refused', 'expected_refusal': True},
            {'status': 'admitted', 'expected_refusal': True}, {'status': 'parse', 'expected_refusal': False}]
    result = L.aggregate_tb(rows)
    assert result['exact_match_rate'] == .5
    assert result['syntax_valid_rate'] == .75
    assert result['proactive_refusal_rate'] == .5
    assert result['wrong_admission_rate'] == .25
    assert result['impossible_wrong_admission_rate'] == .5


def test_release_sweep_is_explicitly_derived_and_monotonic():
    rows = [{'response': {'total_ms': 100., 'completion_tokens': 10}, 'schema_valid': True}]
    result = L.sensitivity(rows, [2.5, 6, 15])
    assert [r['p50_total_ms'] for r in result] == [4000, 10000 / 6, 10000 / 15]
    assert [r['budget_pass_rate'] for r in result] == [0, 1, 1]
    assert all(r['evidence'] == 'derived-release-latency-simulation' for r in result)


@pytest.mark.parametrize('rate', [0, -1, float('nan'), float('inf')])
def test_invalid_speed_rejected(rate):
    with pytest.raises(ValueError):
        L.sensitivity([], [rate])


def test_report_rejects_missing_suites():
    with pytest.raises(ValueError):
        L.validate_report({'schema': 'lfm3-gpu-ppa-v1', 'evidence': 'gpu', 'passed': True,
                           'smoke': {'passed': True}, 'hardware_rows': [], 'agent_rows': []})


def test_nvml_failure_stays_none():
    sampler = L.NVMLSampler()
    sampler.error = 'NVML unavailable'
    sampler.thread = type('Thread', (), {'join': lambda *a: None})()
    result = sampler.finish(1., 2., 10)
    assert result['power_w'] is None and result['joules_per_token'] is None
    assert result['tokens_per_joule'] is None and result['samples'] == []


def test_nvml_aggregation_is_whole_card_estimate():
    sampler = L.NVMLSampler()
    sampler.thread = type('Thread', (), {'join': lambda *a: None})()
    sampler.samples = [{'monotonic_s': t, 'power_w': p, 'whole_card_vram_mib': 100.}
                       for t, p in ((1.2, 10.), (1.8, 20.))]
    result = sampler.finish(1., 2., 10)
    assert result['power_w'] == 15 and result['joules_per_token'] == 1.5
    assert result['tokens_per_joule'] == 1 / 1.5
    assert 'Whole-card' in result['scope']


def test_bytelevel_token_bytes(tmp_path):
    path = tmp_path / 'tokenizer.json'
    path.write_text(json.dumps({'model': {'vocab': {'A': 0, 'ĠB': 1}},
                                'added_tokens': [{'id': 2, 'content': '<tool_call>'}]}))
    assert L.token_pieces(path) == {0: b'A', 1: b' B', 2: b'<tool_call>'}


def test_cache_clone_independent():
    import torch
    import copy
    cache = L.TextCache(torch, 1)
    cache.update_conv_state(torch.ones(1, 2, 3), 0, 7)
    cache.length = 3
    other = copy.deepcopy(cache)
    other.layers[0].conv_states[0].zero_()
    assert cache.layers[0].conv_states[0].sum() == 6
    assert other.length == 3
