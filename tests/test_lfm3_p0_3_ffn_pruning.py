"""Offline alignment, compiler and generated evidence checks."""

import copy
import sys
from pathlib import Path

import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import lfm3_p0_3_ffn_pruning as p  # noqa: E402


@pytest.mark.parametrize("width", [6912, 6144])
def test_alignment(width):
    rng = torch.Generator().manual_seed(3)

    def sample(n, k):
        return torch.randn(n, k, generator=rng, dtype=torch.double)

    w = (sample(7680, 8), sample(7680, 8), sample(8, 7680))
    keep = torch.randperm(7680, generator=rng)[:width].sort().values
    gate, up, down = p.select(w, keep)
    assert torch.equal(gate, w[0][keep])
    assert torch.equal(up, w[1][keep])
    assert torch.equal(down, w[2][:, keep])
    assert p.equivalent(w, keep, sample(3, 8)) < 1e-10


@pytest.mark.parametrize("n", [0, 6911, 6913, 6145, 7681])
def test_reject_tail(n):
    with pytest.raises(ValueError):
        p.aligned(n)


def test_real_programs():
    items = [p.compile_width(w) for w in p.WIDTHS]
    stats = [x["positions"]["16"] for x in items]
    assert [x["blocks"] for x in items] == [10, 9, 8]
    assert [x["down_mm"] for x in stats] == [240, 216, 192]
    assert [x["gate_up_mm"] for x in stats] == [480, 432, 384]
    assert [x["inner_reps"] for x in stats] == [4, 3, 3]
    assert all(x["padding"] == 0 and x["chunk"] == 768 for x in items)
    for field in ("ddr", "matrix_mac", "matrix_bytes"):
        assert items[0][field] > items[1][field] > items[2][field]
    assert stats[0]["dynamic"] > stats[1]["dynamic"] > stats[2]["dynamic"]
    for before, after in zip(items, items[1:]):
        assert before["matrix_mac"] - after["matrix_mac"] == 24 * 3 * 2048 * 768
        assert before["matrix_bytes"] - after["matrix_bytes"] == sum(
            before[key] - after[key] for key in ("ffn_code", "ffn_scale")
        )


def test_plans():
    plans = list(p.plans())
    assert len(plans) == 6
    widths = plans[-1][2]
    assert widths[:2] == widths[-2:] == [7680, 7680]
    assert widths.count(6912) == 10


def test_schema():
    with pytest.raises(ValueError):
        p.validate(dict(schema="incomplete"))
    paths = sorted((p.ROOT / "output").glob("lfm3-p0-3-ffn-pruning-*/report.json"))
    if paths:
        data = p.board.load(paths[-1])
        p.validate(data)
        for item in data["compile"].values():
            for program in item["positions"].values():
                path = paths[-1].parent / program["file"]
                assert p.verify_binary(path, program, item["blocks"]) == [item["blocks"]] * 24
        for mode in ("BF16", "mixed-attn"):
            prior = p.board.load(p.A1 / "report.json")["configs"][mode]
            result = data["runs"]["base/" + mode]
            assert result["pred"] == prior["pred"]
            assert result["cases"] == prior["cases"]
        broken = copy.deepcopy(data)
        broken["runs"]["base/BF16"]["pred"].popitem()
        with pytest.raises(ValueError):
            p.validate(broken)
        broken = copy.deepcopy(data)
        broken["compile"]["6912"]["blocks"] = 10
        with pytest.raises(ValueError):
            p.validate(broken)


def test_qdq_after_compaction():
    x = torch.randn(4, 7680, generator=torch.Generator().manual_seed(17), device="cpu").cuda()
    for width in (6912, 6144):
        keep = torch.linspace(0, 7679, width, device="cuda").long()
        compact = x.index_select(1, keep)
        assert p.a1.check(compact)["fp4"]["max_abs"] == 0
