"""Check the independent NumPy model against the pinned OpenTPU ISA simulator."""
import csv

import numpy as np
import pytest

from tools.quant_golden import D, export_qact, q8, qact, qst
from tools.run_quant import prepare
from tools.compare_quant_runs import check_reads, check_schedule, load_isa_inputs, transactions

from opentpu import Config, isa as I
from opentpu.isasim import Machine


def run_isa(dram, *commands):
    config = Config(D=D, MCOLS=4, ACT_ROWS=16, ACT_BLOCKS=128,
                    PAIR=True, DRAM_BYTES=len(dram))
    return Machine(config, [[*commands, I.halt()]], [dram.copy()]).run().slices[0]


def inputs(x):
    dram = np.full(1 << 20, 0xA5, dtype=np.uint8)
    dram[:x.nbytes] = x.ravel().view(np.uint8)
    return dram


def test_hand_computed():
    x = np.repeat([1, -0.25, 0.0625, 0], 32)
    a = qact(x)
    np.testing.assert_array_equal(a.q[0], np.repeat([127, -127, 127, 0], 32))
    np.testing.assert_array_equal(a.da, [[0, 2, 4, 0]])
    assert int(a.records[0, 0]) == 0x000402003C010204
    np.testing.assert_array_equal(a.reconstruct()[0], x)


def test_replay_keeps_older_deadline():
    # Two writes accepted on consecutive cycles. The second would be ready
    # first. The global idle flag must still wait for the first.
    seed = bus = 0x00d0
    rows = []
    for i in range(22):
        delay = {1: 17, 2: 1}.get(i, 0)
        rows.append(dict(ns=i*10, start=str(int(i == 0)), rdy="1",
                         allow_read=str(int(bool(bus & 3))), allow_sw=str((bus >> 7) & 1),
                         a_req=str(int(delay > 0)), accepted=str(int(delay > 0)),
                         ack_delay=str(delay), wr_idle=int(i == 0 or i > 18),
                         done=str(int(i == 21))))
        if i:
            feedback = (bus >> 15 ^ bus >> 13 ^ bus >> 12 ^ bus >> 10) & 1
            bus = ((bus << 1) | feedback) & 0xffff
    assert check_schedule(rows, [10, 20], seed) == (21, 17, [17, 1])
    for index, key, value, reason in [(4, "wr_idle", 1, "wrong global idle"),
                                      (3, "done", "1", "early done"),
                                      (2, "ack_delay", "2", "delay"),
                                      (1, "allow_sw", 0, "readiness")]:
        bad = rows.copy()
        bad[index] = {**rows[index], key: value}
        with pytest.raises(ValueError, match=reason):
            check_schedule(bad, [10, 20], seed)


def test_tmem_read_needs_permission_and_matching_record():
    row = dict(ns="85", reading="1", gnt="1", allow_read="1", t_ren="00")
    check_reads([row], [(85, 0)])  # Q2 or Q3 only
    with pytest.raises(ValueError, match="permission"):
        check_reads([{**row, "allow_read": "0"}], [(85, 0)])
    for records in [[], [(95, 0)], [(85, 1)], [(85, 0), (85, 0)]]:
        with pytest.raises(ValueError, match="grant log"):
            check_reads([row], records)


def test_tmem_compare_uses_only_valid_lanes(tmp_path):
    p = tmp_path / "tmem.csv"
    p.write_text("case,ns,q_mask,q_addr,q2_mask,q2_addr,q3_mask,q3_addr\n"
                 "1,85,81,00000002" + "x"*48 + "00000001,00,x,1,00000003\n")
    row, = transactions(tmp_path, "tmem", 1)
    assert row["q_addr"] == (1, 2) and row["q2_addr"] == () and row["q3_addr"] == (3,)


def test_hsa_vectors_against_isa(tmp_path):
    """Replay the XSim input files, keeping ACT and DDR between commands."""
    cases = prepare(tmp_path, joint=True, hsa=True)
    machine, commands, expected = load_isa_inputs(tmp_path)
    assert len(commands) == len(cases) == 26
    s = machine.slices[0]
    codes = s.act.copy()
    scales = s.ascale.view("u4").copy()
    offsets = s.adoff.copy()
    for i, (name, ref) in enumerate(cases):
        inst = commands[i]
        with np.errstate(all="ignore"):
            machine.load([[inst, I.halt()]]).run()
        if isinstance(ref, dict):
            assert inst.op == I.QST
            for addr, value in ref.items():
                expected[addr] = value
        else:
            assert inst.op == I.QACT
            for r, k, values, record in ref.blocks():
                codes[r, k*D:(k+1)*D] = values
                scales[r, k] = record & 0xFFFFFFFF
                offsets[r, k] = list(record.to_bytes(8, "little")[4:])
        for got, want in [(s.act, codes), (s.ascale.view("u4"), scales),
                          (s.adoff, offsets), (s.dram, expected)]:
            np.testing.assert_array_equal(got, want, err_msg=f"case {i+1} {name}")


@pytest.mark.parametrize("rows,kb,ab,dup,row,rs,cs", [
    (1, 16, 0, False, False, False, False),  # pos 15, PC 12
    (1, 16, 16, True, False, False, False),
    (1, 6, 48, False, False, False, False),
    (4, 1, 34, False, False, False, True),   # PC 302, padded input stride
    (2, 3, 125, True, False, True, True),
    (3, 5, 3, False, True, True, False),
    (16, 1, 127, False, False, False, False),
    (1, 128, 0, False, False, False, False),
    (1, 63, 0, False, False, False, False),
    (1, 64, 0, False, False, False, False),
    (1, 65, 0, False, False, False, False),
])
def test_qact_isa(rows, kb, ab, dup, row, rs, cs):
    rng = np.random.default_rng(2026)
    cols = kb * D
    stride = cols + int(rows == 4)
    data = rng.standard_normal((rows, stride)).astype("f")
    x = data[:, :cols]
    x *= np.exp2(rng.integers(-32, 3, (rows, cols // 32))).repeat(32, axis=1)
    factors = rng.standard_normal(rows + cols).astype("f")
    image = np.concatenate([data.ravel(), factors])
    a = qact(x, ab=ab, dup=dup, row_mode=row, rscale=factors[:rows] if rs else None,
             cscale=factors[rows:] if cs else None)
    cmd = I.qact(0, rows, ab, kb, stride, row=row, dup=dup,
                 rscale=data.size if rs else None, cscale=data.size + rows if cs else None)
    s = run_isa(inputs(image), I.ld(0, 0, image.size), cmd)
    seen = set()
    for r, b, codes, record in a.blocks():
        seen.add((r, b))
        np.testing.assert_array_equal(codes, s.act[r, b*D:(b+1)*D])
        assert record.to_bytes(8, "little") == s.ascale[r, b].tobytes() + s.adoff[r, b].tobytes()
    assert seen == {(r, b) for r in range(rows * (2 if dup else 1)) for b in range(ab, ab + kb)}


def test_zero_extremes_and_ties():
    x = np.zeros((6, D), "f")
    x[1, :7] = [127, 0.5, 1.5, 2.5, -0.5, -1.5, -2.5]
    x[2, ::32] = [1, 2**-32, -2**-60, 0]
    x[3, :3] = [np.finfo("f").tiny, -np.finfo("f").tiny, 1e-42]
    x[4, :2] = [np.finfo("f").max, -np.finfo("f").max]
    x[5] = np.repeat([1, -0.25, 0.0625, 0], 32)
    a = qact(x)
    assert not a.records[0, 0] and not a.q[0].any()
    assert a.q[1, :7].tolist() == [127, 0, 2, 2, 0, -2, -2]
    assert a.da[2].tolist() == [0, 31, 31, 0]
    with np.errstate(over="ignore", invalid="ignore"):
        s = run_isa(inputs(x), I.ld(0, 0, x.size), I.qact(0, len(x), 0, 1, D))
    np.testing.assert_array_equal(a.q, s.act[:len(x), :D])
    np.testing.assert_array_equal(a.sa.view("u4"), s.ascale[:len(x), 0].view("u4"))
    np.testing.assert_array_equal(a.da, s.adoff[:len(x), 0])


@pytest.mark.parametrize("row,kb,drs,es", [(True, 1, 128, 1), (True, 1, 1, 128),
                                         (False, 5, 640, 1)])
def test_qst_isa(row, kb, drs, es):
    x = np.random.default_rng(242).normal(size=(2, kb * D)).astype("f")
    x[:, :D] *= 0.0625
    dst, sdst = 32768, 65536
    image = inputs(x)
    s = run_isa(image, I.ld(0, 0, x.size),
                I.qst(0, dst, sdst, len(x), kb, kb * D, drs, es, row=row))
    qst(x, image, dst=dst, sdst=sdst, drs=drs, es=es, row_mode=row)
    np.testing.assert_array_equal(image, s.dram)  # also checks adjacent bytes and padding


def test_nonfinite_and_q8():
    v = np.array([np.nan, np.inf, -np.inf, 127.5, -127.5, .5, 1.5, -1.5, -0.], "f")
    assert q8(v).tolist() == [0, 127, -127, 127, -127, 0, 2, -2, 0]
    x = np.zeros((3, D), "f")
    x[:, 0] = [np.inf, np.nan, -0.]
    x[:, 32] = 2.
    x[:, 64] = np.finfo("f").max
    x[:, 96] = -1.e-41
    a = qact(x)
    with np.errstate(all="ignore"):
        s = run_isa(inputs(x), I.ld(0, 0, x.size), I.qact(0, 3, 0, 1, D))
    np.testing.assert_array_equal(a.q, s.act[:3, :D])
    np.testing.assert_array_equal(a.sa.view("u4"), s.ascale[:3, 0].view("u4"))
    np.testing.assert_array_equal(a.da, s.adoff[:3, 0])


def test_qst_half_and_tile_boundary():
    x = np.arange(2*D, dtype="f").reshape(2, D)
    x[0, -1] = 4096
    image = inputs(x)
    program = [I.ld(0, 0, x.size)]
    for i, dst in enumerate((1024+127, 1024+D*D)):
        scale = 40960+4*(127+i)
        program.append(I.qst(i*D, dst, scale, 1, 1, D, 1, D, row=True))
    program.append(I.qst(0, 65536, 65536+D//2, 1, 1, D, D, 1, row=True, half=True))
    s = run_isa(image, *program)
    for i, dst in enumerate((1024+127, 1024+D*D)):
        qst(x[i], image, dst=dst, sdst=40960+4*(127+i), drs=1, es=D)
    qst(x[0], image, dst=65536, sdst=65536+D//2, drs=D, half=True)
    np.testing.assert_array_equal(image, s.dram)
    with pytest.raises(ValueError):
        qst(x[0], image, dst=0, sdst=65536, drs=D, half=True, row_mode=False)


def test_qact_mm_w8_consumer():
    # Unit weight scales, one-hot weights select one element from each group.
    x = np.repeat([1, -0.25, 0.0625, 0], 32).astype("f")
    image = inputs(x)
    weights, out = 32768, 4096
    w = image[weights:weights + D*4].reshape(4, D)
    w.fill(0)
    w[np.arange(4), np.arange(4) * 32] = 1
    s = run_isa(image, I.ld(0, 0, D), I.qact(0, 1, 16, 1, D),
                I.mm(weights, 0, out, 4, 1, D, 4, 1, 16, 0, unit=True),
                I.mm(weights, 0, out+4, 4, 1, D, 4, 1, 16, 0, unit=True))
    expected = qact(x, ab=16).reconstruct()[0, ::32]
    np.testing.assert_array_equal(expected.view("u4"), s.tget(out + np.arange(4)).view("u4"))
    np.testing.assert_array_equal(expected.view("u4"), s.tget(out + 4 + np.arange(4)).view("u4"))


def test_export(tmp_path):
    x = np.arange(-128, 128, dtype="f")
    a = export_qact(tmp_path, x, ab=16, dup=True)
    def words(name):
        return [int(line, 16) for line in (tmp_path / name).read_text().splitlines()]
    assert words("input_fp32.mem") == x.view("u4").tolist()
    assert words("act_int8.mem") == a.q.view("u1").ravel().tolist() * 2
    assert words("asc64.mem") == a.records.ravel().tolist() * 2
    with (tmp_path / "writes.csv").open() as f:
        writes = list(csv.DictReader(f))
    assert len(writes) == 32
    for i, entry in enumerate(writes):
        assert int(entry["act_idx"]) == 16 * D + 8 * i
        assert int(entry["act_data_hex"], 16).to_bytes(8, "little") == a.q[0, i*8:i*8+8].tobytes()
        assert entry["act_dup"] == entry["act_off"] == "1"
        assert int(entry["asc_we"]) == (i % 16 == 0)
        if i % 16 == 0:
            assert int(entry["asc_blk"]) == 16 + i // 16
            assert int(entry["asc_data_hex"], 16) == a.records[0, i // 16]


def test_invalid_writes_are_rejected():
    for x, kwargs in [(np.zeros(127), {}), (np.zeros(256), {"ab": 127}),
                      (np.zeros((3, D)), {"dup": True}), (np.zeros(D), {"rscale": [1, 2]})]:
        with pytest.raises(ValueError):
            qact(x, **kwargs)
    image = np.zeros(512, "u1")
    for sdst in [4, 129, 512]:
        with pytest.raises(ValueError):
            qst(np.ones(D), image, dst=0, sdst=sdst, drs=D)
    assert not image.any()
