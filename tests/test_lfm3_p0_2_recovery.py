"""Offline A3 checks with no network access or parameter downloads."""

import copy
import json
import sys
from pathlib import Path

import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import lfm3_p0_2_recovery as a  # noqa: E402


class Block(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.w1 = torch.nn.Linear(8, 6912, bias=False)
        self.w3 = torch.nn.Linear(8, 6912, bias=False)
        self.w2 = torch.nn.Linear(6912, 8, bias=False)

    def forward(self, x):
        return self.w2(torch.nn.functional.silu(self.w1(x)) * self.w3(x))


def test_alignment_and_merge():
    torch.manual_seed(27)
    m = Block()
    x = torch.randn(4, 8)
    initial = m(x).detach()
    mounted = a.attach(m)
    torch.testing.assert_close(m(x), initial)
    assert set(mounted) == {"w1", "w2", "w3"}
    with torch.no_grad():
        for module in mounted.values():
            module.b.normal_(std=0.003)
    before = m(x).detach()
    assert not torch.equal(initial, before)
    stats = a.merge(m, mounted)
    torch.testing.assert_close(m(x), before, atol=1e-5, rtol=1e-5)
    assert stats["bf16_weight_round_max"] == 0
    assert all(isinstance(getattr(m, k), torch.nn.Linear) for k in mounted)


def test_scope_24_layers():
    with torch.device("meta"):
        model = torch.nn.ModuleList(Block() for _ in range(24))
        layers = a.attach(model)
    assert len(layers) == 72
    assert all(m.a.shape[0] == m.b.shape[1] == 8 for m in layers.values())


def test_distillation_update():
    torch.manual_seed(40)
    m = Block()
    modules = a.attach(m)
    param = modules["w2"].b
    base = modules["w2"].base.weight.detach().clone()
    optim = torch.optim.AdamW([p for p in m.parameters() if p.requires_grad], lr=1e-4)
    x = torch.randn(5, 8)
    t = torch.randn(5, 8)
    loss = a.kl(m(x), t)
    assert loss.item() > 0 and abs(a.kl(t, t).item()) < 1e-6
    loss.backward()
    assert torch.isfinite(param.grad).all() and param.grad.norm() > 0
    optim.step()
    assert param.norm() > 0 and torch.equal(base, modules["w2"].base.weight)


def test_frozen_training_separation():
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(a.gpu.MODEL / "tokenizer.json"))
    train = [tokenizer.encode(t, add_special_tokens=False).ids for t in a.fragments()]
    tb = [
        json.loads(line)["response"]["backend_metrics"]["prompt_token_ids"]
        for line in (a.board.GPU / "tb-constrained.jsonl").read_text(encoding="utf8").splitlines()
    ]
    twelve = [x["prompt_ids"] for x in a.board.load(a.DATA / "manifest.json")["cases"]]
    wiki = tokenizer.encode(a.a2.WIKI.read_text(encoding="utf8").strip(), add_special_tokens=False).ids
    assert len(tb) == 240 and len(twelve) == 12 and all(x in tb for x in twelve)
    assert len(train) == 64 and sum(map(len, train)) == 4938
    a.disjoint(train, tb + twelve + [wiki])
    with pytest.raises(ValueError):
        a.disjoint([tb[0]], tb)


def test_schema_and_gate():
    with pytest.raises(ValueError):
        a.validate({})
    old = a.frozen()
    ref = old["runs"]["base/mixed-attn"]
    assert a.release(ref, ref)
    assert not a.release(old["runs"]["activation-6912/mixed-attn"], ref)
    paths = sorted((a.ROOT / "output").glob("lfm3-p0-2-recovery-*/report.json"))
    if paths:
        r = a.board.load(paths[-1])
        a.validate(r)
        bad = copy.deepcopy(r)
        bad["runs"]["merged/BF16"]["pred"].popitem()
        with pytest.raises(ValueError):
            a.validate(bad)
        assert bool(r["snapshot"]) == r["release"]
