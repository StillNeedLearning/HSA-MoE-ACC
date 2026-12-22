"""Offline adapter contract, exact layouts, dual RoPE and instruction guards."""

from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np
import pytest


ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "boards/zcu102/lfm3_opentpu_baseline.py"
SPEC = importlib.util.spec_from_file_location("lfm3_adapter_test", PATH)
B = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = B
SPEC.loader.exec_module(B)


@pytest.fixture(scope="module")
def architecture(tmp_path_factory):
    path = tmp_path_factory.mktemp("lfm3-config") / "config.json"
    B.save(path, B.reference_config())
    return B.Architecture.read(path)


@pytest.fixture
def ids_file(tmp_path):
    path = tmp_path / "ids.json"
    B.save(path, {"complete_gbnf": {"token_ids": list(range(383)) + [124900, 125014]}})
    return path


@pytest.fixture(scope="module")
def adapter(architecture):
    u, image = B.make_types(architecture)
    cfg = u.target.config("configs/zcu102-qwen3-d128.toml")
    return u, image, cfg


def test_language_only_geometry(architecture):
    assert architecture.hidden == 2048
    assert architecture.ffn == 7680
    assert len(architecture.layer_types) == 24
    assert [architecture.layer_types.count(t) for t in ("conv", "full_attention", "sliding_attention")] == [13, 6, 5]
    assert (architecture.full_theta, architecture.sliding_theta, architecture.full_fraction) == (1e6, 1e4, 0.5)


@pytest.mark.parametrize("key,value", [("hidden_size", 1024), ("conv_L_cache", 3),
                                       ("sliding_window", 128), ("use_sandwich_norm", False)])
def test_config_refuses_silent_architecture_changes(tmp_path, key, value):
    config = B.reference_config()
    config["text_config"][key] = value
    path = tmp_path / "config.json"
    B.save(path, config)
    with pytest.raises(ValueError):
        B.Architecture.read(path)


def test_complete_subvocab_not_observed_trace(ids_file):
    ids = B.subset_ids(ids_file)
    assert len(ids) == len(set(ids)) == 385
    assert B.aligned(len(ids)) == 512
    assert set((124900, 125014)).issubset(ids)


@pytest.mark.parametrize("bad", [[1] * 385, list(range(384)), list(range(384)) + [128000],
                                 list(range(384)) + [True]])
def test_mapping_rejects_duplicates_missing_rows_invalid_ids(tmp_path, bad):
    path = tmp_path / "ids.json"
    B.save(path, {"complete_gbnf": {"token_ids": bad}})
    with pytest.raises(ValueError):
        B.subset_ids(path)


@pytest.mark.parametrize("size,n", [(0, 1), (-1, 1), (B.LIMIT + 1, 1), (1, 0), (1, 4097)])
def test_capacity_is_fail_closed(size, n):
    with pytest.raises(ValueError):
        B.check_limits(size, n)


def test_inclusive_hardware_limits():
    B.check_limits(1 << 30, 4096)


@pytest.mark.parametrize("pos", [0, 1, 15, 256, 1023])
def test_zero_tail_rope_is_full_head_rotation(architecture, pos):
    cosine, sine = B.rope_rows(architecture, pos)
    np.testing.assert_array_equal(cosine[32:], np.ones(32, np.float32))
    np.testing.assert_array_equal(sine[32:], np.zeros(32, np.float32))
    assert cosine.shape == sine.shape == (64,)
    c2, s2 = B.rope_rows(architecture, pos, True)
    assert c2.dtype == s2.dtype == np.float32
    if pos:
        assert not np.array_equal(sine, s2)


@pytest.mark.parametrize("mode,expected", [("fp4-subvocab", 803243008), ("mixed-subvocab", 858166272)])
def test_exact_image_and_quantization(adapter, mode, expected):
    u, Image, cfg = adapter
    image = Image(cfg, mode)
    assert image.nbytes == expected < B.LIMIT
    assert image.cfg.MCOLS == 2 and image.cfg.DRAM_BYTES == B.LIMIT
    assert image.head_format == "int8" and image.spec.vocab == 512
    layer = image.descriptors(0).layer(2)
    assert layer.wgate.shape == (16, 2048)
    assert image.layouts[image.lf[2]].mf["wgate"] == ("int8" if mode.startswith("mixed") else "fp4")
    for first, unit, repeats in image.plan:
        for repeat in range(repeats):
            for e in range(len(unit)):
                assert image.spec.semantic_types[first + e] == image.spec.semantic_types[first + repeat * len(unit) + e]
    regions = B.state_regions(image)
    assert all(0 <= a < a + n <= image.nbytes for a, n in regions)
    assert len(regions) == 13 + 11 * 4 * 4


@pytest.mark.parametrize("mode", B.MODES)
@pytest.mark.parametrize("pos", [0, 6, 15, 255, 256, 1023])
def test_real_target_compile_and_encode(adapter, mode, pos):
    _, Image, cfg = adapter
    image = Image(cfg, mode)
    program = image.compile(pos)
    B.check_limits(image.nbytes, len(program))
    raw = B.pack_program(program)
    assert len(raw) == len(program) * 32
    assert len(program) <= 2824


def test_position_and_target_mismatch(adapter):
    _, Image, cfg = adapter
    image = Image(cfg, B.MODES[0])
    for pos in (-1, 1024):
        with pytest.raises(ValueError):
            image.compile(pos)
    with pytest.raises(ValueError):
        Image(replace(cfg, MCOLS=4), B.MODES[0])


def test_git_absence_is_nonfatal():
    with patch.object(B.subprocess, "check_output", side_effect=FileNotFoundError()):
        assert B.git_info() is None
    with patch.object(B.subprocess, "check_output", side_effect=B.subprocess.CalledProcessError(1, "git")):
        assert B.git_info() is None


def test_report_cannot_claim_unrun_isa_or_hardware():
    B.validate_report({"evidence": "isa-pc", "hardware_performance": None, "passed": False})
    with pytest.raises(ValueError):
        B.validate_report({"evidence": "board", "passed": False})
    with pytest.raises(ValueError):
        B.validate_report({"evidence": "isa-pc", "hardware_performance": None, "passed": True, "modes": {}})


def test_input_rows_and_window_mask(adapter, architecture):
    _, Image, cfg = adapter
    image = Image(cfg, B.MODES[0])
    # Sparse dictionary with NumPy slices verifies the exact host writes without a 1GiB allocation.

    class Writes:
        def __init__(self):
            self.rows = {}

        def __setitem__(self, key, value):
            self.rows[key.start] = value.copy()

    dram = Writes()
    B.put_inputs(image, dram, np.ones(2048, np.float32), 256, architecture)
    mask = dram.rows[image.io["window_mask"]].view(np.float32)
    assert np.isneginf(mask[0]) and np.isposinf(mask[1:257]).all()
    assert np.isneginf(mask[257:]).all()
    assert dram.rows[image.io["x"]].nbytes == 8192


def test_subset_gather_preserves_token_order(ids_file):
    class Fake:
        def __getitem__(self, key):
            assert key == "model.embed_tokens.weight"
            return np.arange(128000 * 2, dtype=np.float32).reshape(-1, 2)

    weights = object.__new__(B.Weights)
    weights.source, weights.ids = Fake(), B.subset_ids(ids_file)
    rows = weights["model.embed_tokens.weight"]
    assert rows.shape == (512, 2)
    assert np.all(rows[385:] == 0)
    np.testing.assert_array_equal(rows[:385, 0], np.asarray(weights.ids) * 2)


@pytest.mark.parametrize("fmt", ["fp4", "int8"])
@pytest.mark.parametrize("accumulate", [False, True])
def test_parallel_isa_mm_is_bitwise_serial(adapter, fmt, accumulate):
    u, _, cfg = adapter
    from opentpu import isa
    from opentpu.isasim import Slice
    rng = np.random.default_rng(17)
    weights = rng.normal(size=(1024, 256)).astype(np.float32)
    w, s = u.quant.quantize_mxu(weights, fmt, 128)
    data, scales = u.quant.grouped(w, s, fmt, 256, 1, 128)
    machines = [Slice(replace(cfg, DRAM_BYTES=2 << 20), 0, [], None) for _ in range(2)]
    act = rng.integers(-127, 128, size=(1, 256), dtype=np.int8)
    for machine in machines:
        machine.dram[:data.nbytes] = np.ascontiguousarray(data).view(np.uint8).reshape(-1)
        machine.dram[1 << 20:(1 << 20) + scales.nbytes] = np.ascontiguousarray(scales).view(np.uint8).reshape(-1)
        machine.act[:1, :256] = act
        machine.ascale[:1, :2] = np.float32(0.25)
        machine.tmem[:1024] = np.ones(1024, np.float32).view(np.uint32)
    flags = (isa.W4F if fmt == "fp4" else isa.W8) << isa.WF_SHIFT
    if accumulate:
        flags |= isa.F_ACC
    words = [0, 1 << 20, 0, 1024 | 2 << 16, data.nbytes // 1024, 1024 | 1 << 16, scales.nbytes // 1024]
    insn = isa.Instr(isa.MM, flags=flags, w=words)
    machines[0]._mm(insn)
    pool = B.parallel_mm(machines[1], 4)
    try:
        machines[1]._mm(insn)
    finally:
        pool.shutdown()
    np.testing.assert_array_equal(machines[0].tmem, machines[1].tmem)


def test_stage_refuses_partial_isa(tmp_path):
    with pytest.raises(ValueError, match="No complete passing"):
        B.verified_reference(tmp_path)


def test_sealed_payload_refuses_tampering(tmp_path):
    asset = tmp_path / "image.bin"
    asset.write_bytes(b"original")
    package = {"modes": {m: {} for m in B.MODES}, "files": {"image.bin": B.sha(asset)}}
    B.save(tmp_path / "board-manifest.json", package)
    B.verify_package(tmp_path)
    asset.write_bytes(b"modified")
    with pytest.raises(ValueError, match="changed"):
        B.verify_package(tmp_path)


@pytest.mark.parametrize("key,shape", [
    ("model.embed_tokens.weight", (128000, 2048)), ("model.layers.0.conv.conv.weight", (2048, 1, 7)),
    ("model.layers.2.self_attn.gate_proj.weight", (16, 2048)), ("model.layers.2.self_attn.q_norm.weight", (128,)),
    ("model.layers.0.feed_forward.w2.weight", (2048, 7680))])
def test_weight_shapes_are_validated(architecture, key, shape):
    weights = object.__new__(B.Weights)
    weights.architecture = architecture
    assert weights.shape(key) == shape
