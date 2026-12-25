"""No board, GPU, network or weights required for evaluator regression tests."""

import importlib.util
import ast
import json
import math
from pathlib import Path
import random
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest


PATH = Path(__file__).resolve().parents[1] / "boards/zcu102/lfm3_board_eval12.py"
SPEC = importlib.util.spec_from_file_location("eval12_tests", PATH)
E = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = E
SPEC.loader.exec_module(E)


def corpus():
    def case(n, tasks, battery=(85, 85)):
        return {"id": f"TB-{n:03}", "expect": [[agent, tool, {}] for agent, tool in tasks],
                "battery": list(battery), "text": "fixture", "med8": "DOCK"}

    return [case(1, [("drone-01", "navigate")]), case(2, [("rover-01", "navigate")]),
            case(3, [("drone-01", "navigate")]), case(7, [("drone-01", "inspect")]),
            case(11, [("drone-01", "recharge")], (40, 80)),
            case(17, [("rover-01", "deliver")]), case(18, [("drone-01", "deliver")]),
            case(21, [("rover-01", "inspect")], (12, 90)),
            case(22, [("drone-01", "inspect")], (90, 6)),
            case(25, [("drone-01", "navigate"), ("rover-01", "navigate")]),
            case(26, [("drone-01", "inspect"), ("rover-01", "navigate")]), case(27, []), case(28, [])]


@pytest.mark.parametrize("seed", range(6))
def test_sampling_is_deterministic_and_balanced(seed):
    cases = corpus()
    random.Random(seed).shuffle(cases)
    result = E.select_cases(cases)
    assert [r["case"]["id"] for r in result] == [
        "TB-001", "TB-002", "TB-007", "TB-011", "TB-017", "TB-018",
        "TB-025", "TB-026", "TB-021", "TB-022", "TB-027", "TB-028"]
    assert E.Counter(r["category"] for r in result) == E.Counter(dict.fromkeys(E.CATEGORIES, 2))


def test_sampling_does_not_use_model_scores():
    cases = corpus()
    before = E.select_cases(cases)
    for case in cases:
        case["gpu_status"] = "parse"
    assert [r["case"]["id"] for r in before] == [r["case"]["id"] for r in E.select_cases(cases)]


def test_sampling_requires_each_subtype():
    with pytest.raises(ValueError, match="Missing category"):
        E.select_cases([c for c in corpus() if c["id"] != "TB-011"])


@pytest.mark.parametrize("sequences,n", [
    ([[1, 2, 3], [1, 2, 4]], 2), ([[1], [2]], 0), ([[1, 2], [1, 2, 3]], 2), ([[1], [1]], 1)])
def test_exact_prefix_length(sequences, n):
    assert E.common_prefix(sequences) == n


@pytest.mark.parametrize("sequences", [[], [[]], [[1], []]])
def test_empty_prefix_input_is_rejected(sequences):
    with pytest.raises(ValueError):
        E.common_prefix(sequences)


def grammar():
    return E.Grammar({"edges": [[[65, [1]]], []], "eps": [[], []], "start": [0], "accept": 1},
                     {5: b"A", 6: b"B", 1: b"<eos>"}, [1])


def test_mask_ignores_invalid_and_padded_high_logits_then_stops_at_eos():
    g = grammar()
    logits = [-100.0] * 512
    logits[511], logits[6], logits[1], logits[5] = 1e9, 100, 80, 1
    token, state, stopped = g.choose(logits, g.start, list(range(385)))
    assert (token, stopped) == (5, False)
    assert g.accept in state
    token, _, stopped = g.choose(logits, state, list(range(385)))
    assert (token, stopped) == (1, True)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_nonfinite_logits_fail_closed(bad):
    g = grammar()
    logits = [0.0] * 512
    logits[20] = bad
    with pytest.raises(ValueError, match="Nonfinite"):
        g.choose(logits, g.start, list(range(385)))


def test_missing_legal_id_is_not_silently_pruned():
    g = grammar()
    with pytest.raises(ValueError, match="coverage"):
        g.choose([0.0] * 512, g.start, list(range(6, 391)))


def test_mask_tie_uses_ascending_original_token_id():
    g = grammar()
    g.pieces[4] = b"A"
    ids = list(reversed(range(385)))
    token, _, _ = g.choose([1.0] * 512, g.start, ids)
    assert token == 4


def test_epsilon_closure_and_utf8_pieces():
    g = E.Grammar({"edges": [[], [[228, [2]]], [[184, [3]]], [[173, [4]]], []],
                   "eps": [[1], [], [], [], []], "start": [0, 1], "accept": 4},
                  {2: b"\xe4", 3: b"\xb8\xad", 1: b"eos"}, [1])
    state = g.consume(g.start, b"\xe4\xb8\xad")
    assert g.accept in state and 1 in g.allowed(state)


def test_ttft_decode_and_restore_are_separate():
    row = E.metrics(10_000_000, [20_000_000, 40_000_000, 70_000_000], [2, 3, 4], 99)
    assert row["warm_ttft_ms"] == 10
    assert row["host_ms"] == 60
    assert row["restore_plus_ttft_ms"] == 109
    assert row["decode_tok_per_s"] == 40
    assert row["device_ms"] == 9


def test_single_token_decode_rate_is_missing():
    assert E.metrics(0, [1], [0.1], 0)["decode_tok_per_s"] is None


@pytest.mark.parametrize("times", [[], [-1], [2, 1]])
def test_bad_token_timestamps_are_rejected(times):
    with pytest.raises(ValueError):
        E.metrics(0, times, [1], 0)


def test_official_status_statistics_and_missing_gpu_timing():
    rows = [{"status": s, "expected_refusal": refuse, "warm_ttft_ms": ms}
            for s, refuse, ms in [("good", False, 10), ("refused", True, 30), ("admitted", True, None),
                                  ("parse", False, None)]]
    summary = E.aggregate(rows)
    assert summary["intent_match"] == "2/4"
    assert summary["syntax_valid_rate"] == 0.75
    assert summary["proactive_refusal_rate"] == summary["impossible_wrong_admission_rate"] == 0.5
    assert summary["wrong_admission_rate"] == 0.25
    assert summary["mean_warm_ttft_ms"] == 20
    assert E.aggregate([])["mean_warm_ttft_ms"] is None


def test_no_impossible_cases_yields_null_not_fake_zero():
    assert E.aggregate([{"status": "good", "expected_refusal": False}])["proactive_refusal_rate"] is None


def test_gpu_board_scope_is_visible_in_summary():
    text = E.markdown({"gpu_summary": {}, "modes": {}, "comparison_scope": "Different prefix scopes"})
    assert "N/A" in text and "excludes restore" in text and "full prompt" in text


def test_git_missing_does_not_crash():
    for error in (FileNotFoundError(), E.subprocess.CalledProcessError(1, "git")):
        with patch.object(E.subprocess, "check_output", side_effect=error):
            assert E.git_info() is None


def test_power_missing_is_null():
    sampler, reason = E.start_power(None, None)
    assert sampler is None
    assert E.finish_power(None, sampler, 0, 1, reason)["summary"] is None


def test_power_samples_must_be_entirely_inside_inference_window():
    samples = [{"monotonic_ns": n, "read_span_ms": 0.2} for n in (0, 200000, 600000, 1000000)]
    sampler = SimpleNamespace(stop=lambda: {"samples": samples, "selected_rails": ["VCCINT"],
                                            "poll_interval_s": 0.1})
    power = SimpleNamespace(summarize=lambda samples: {"count": len(samples)})
    result = E.finish_power(power, sampler, 100000, 900000, None)
    assert result["summary"] == {"count": 2}
    assert result["excluded_boundary_samples"] == 2


def test_evaluate_uses_live_logits_and_no_intermediate_cache_readback():
    class FakeEngine:
        def __init__(self):
            self.calls = []
            self.t = SimpleNamespace(stop=lambda: None)

        def restore(self, snapshot):
            self.calls.append(("restore", snapshot))

        def step(self, token, pos, output=False):
            self.calls.append((token, pos, output))
            logits = [0.0] * 512
            logits[5 if pos == 2 else 1] = 10
            return 0.5, logits if output else None

    engine = FakeEngine()
    manifest = {"prefix_tokens": 1, "max_new_tokens": 4, "subvocab_ids": list(range(385))}
    item = {"case": {"id": "X", "expect": [["drone-01", "navigate", {}]]}, "category": "navigation",
            "prompt_ids": [10, 20, 30], "gpu": {}}
    row = E.evaluate(engine, item, manifest, [(0, b"snapshot")], grammar())
    assert row["output_token_ids"] == [5, 1]
    assert row["raw_text"] == "A" and row["finish_reason"] == "stop"
    assert engine.calls == [("restore", [(0, b"snapshot")]), (20, 1, False), (30, 2, True), (5, 3, True)]
    assert row["power"]["summary"] is None


def test_frozen_decoder_rejection_is_scored_as_parse():
    class Rejected(Exception):
        pass

    class Codec:
        def decode(self, choice):
            raise Rejected()

    protocol = SimpleNamespace(scene=lambda c: c, Rejected=Rejected,
                               grade=lambda c, decision: "parse" if decision is None else "good")
    candidates = SimpleNamespace(Candidate=lambda *a: Codec())
    assert E.grade(protocol, candidates, {}, "bad output", "stop") == ("parse", None)


def test_pending_official_scoring_is_null_not_fake_accuracy():
    rows = [{"status": None, "expected_refusal": True, "warm_ttft_ms": 123}]
    summary = E.aggregate(rows)
    for name in ("intent_match", "intent_match_rate", "syntax_valid_rate", "proactive_refusal_rate",
                 "wrong_admission_rate", "impossible_wrong_admission_rate"):
        assert summary[name] is None
    assert not summary["official_scoring_complete"] and summary["mean_warm_ttft_ms"] == 123


@pytest.mark.parametrize("text", ['root ::= "A" | "AB"', 'root ::= "中" | "A" ("B"){0,2}'])
def test_serialized_mask_matches_original_gbnf_implementation(text):
    source = E.ROOT / "tools/lfm3_gpu_ppa_baseline.py"
    tree = ast.parse(source.read_text(encoding="utf8"))
    node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ByteGrammar")
    namespace = {"json": json}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), namespace)
    pieces = {5: b"A", 6: b"B", 7: b"AB", 8: "中".encode(), 9: b"\xe4", 10: b"\xb8\xad"}
    original = namespace["ByteGrammar"](text, pieces)
    data = {"edges": [[[key, list(value)] for key, value in row.items()] for row in original.edges],
            "eps": [list(row) for row in original.eps], "start": list(original.start), "accept": original.accept}
    serialized = E.Grammar(data, pieces, [1])
    todo, seen = [original.start], set()
    while todo:
        state = todo.pop()
        if state in seen:
            continue
        seen.add(state)
        expected = dict(original.allowed(state))
        if original.accept in state:
            expected[1] = state
        assert serialized.allowed(state) == expected
        todo.extend(expected.values())
