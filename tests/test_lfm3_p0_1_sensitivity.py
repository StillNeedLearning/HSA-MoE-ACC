"""Offline P0-1 checks using the local checkpoint and upstream packer."""

import copy

import pytest
import torch
from safetensors import safe_open

from tools import lfm3_p0_1_sensitivity as a


def test_cuda():
    rng = torch.Generator(device="cuda").manual_seed(102)
    x = torch.randn(10, 512, generator=rng, device="cuda")
    x[0] = 0
    x[1, :128] = 0
    with safe_open(str(a.gpu.MODEL / "model.safetensors"), framework="pt") as f:
        key = next(
            k
            for k in f.keys()
            if k.startswith(a.gpu.PREFIX + "layers.0.") and k.endswith(".w2.weight")
        )
        real = f.get_slice(key)[:4, :].cuda()
    for sample in (x, real):
        for result in a.check(sample).values():
            assert result["max_abs"] == 0


def test_inventory_and_layout():
    c = a.board.load(a.gpu.MODEL / "config.json")["text_config"]
    ops = a.gpu.official_layers(a.gpu.MODEL / "modeling_lfm3.py", torch)
    model = a.gpu.build_text_model(c, ops, torch, torch.bfloat16, "meta")
    mats = dict(a.matrices(model, c["layer_types"]))
    assert len(mats) == 153
    assert sum(n == "gate_proj" for _, n, _, _ in mats.values()) == 11
    assert sum(n == "in_proj" for _, n, _, _ in mats.values()) == 13
    for mixed, expected in ((False, 788199808), (True, 843113920)):
        total = a.cost(512, c["hidden_size"], "int8")
        for _, n, _, m in mats.values():
            fmt = "int8" if mixed and n in a.ATTN else "fp4"
            total += a.cost(*m.weight.shape, fmt, n)
        assert total == expected
    del model.layers[0]
    with pytest.raises(ValueError):
        list(a.matrices(model, c["layer_types"]))


def test_ranking():
    rows = [dict(cos=0.98, w8=100, w4=10), dict(cos=0.99, w8=20, w4=10)]
    a.rank(rows)
    assert rows[0]["sensitivity_rank"] == rows[0]["drop_rank"] == 1
    pool = [dict(bytes=b, loss=e) for b, e in [(1, 3), (2, 2), (2, 3), (4, 1)]]
    assert a.frontier(pool) == [pool[0], pool[1], pool[3]]


def test_schema():
    with pytest.raises(ValueError):
        a.validate({"matrices": []})
    paths = sorted((a.ROOT / "output").glob("lfm3-p0-1-sensitivity-*/report.json"))
    if paths:
        data = a.board.load(paths[-1])
        a.validate(data)
        bad = copy.deepcopy(data)
        del bad["configs"]["BF16"]["cases"]["TB-021"]
        with pytest.raises(ValueError):
            a.validate(bad)
