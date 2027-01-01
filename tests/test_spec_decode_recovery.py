import pytest
from tools.spec_decode.runtime_session import MockRuntimeCommitter, recover_mock_session
from tools.spec_decode.session import NGramDraft
from tools.spec_decode.lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture
from tools.spec_decode.multi_session import MultiSpecSession
from tools.spec_decode.rows import RowsKernel


@pytest.mark.parametrize("fault", ["axi", "first", "middle", "last", "readback"])
def test_recover_after_committed_rounds(fault):
    a = reduced_architecture()
    t = LFM3ISATarget(a, RandomWeights(a))
    p = [1,2,3,4,5,6]
    outputs = [t.prefill(p)]
    for _ in range(8):
        outputs.append(t.feed(outputs[-1], t.position))
    expected = list(t.records)
    t.reset()
    seed = t.prefill(p)
    kernel = RowsKernel(t, 2)
    old = MockRuntimeCommitter(t, kernel)
    s = MultiSpecSession(t,kernel,NGramDraft(),p,seed,committer=old)
    for _ in range(3):
        s.advance(6)
    before = s.published
    previous = old.coordinator.identity
    writes = []
    write, read = old.port.write, old.port.read

    def inject_write(addr, data):
        total = len(old.coordinator.plan[2])
        index = {"first": 0, "middle": total//2, "last": total-1}.get(fault)
        if index == len(writes):
            raise IOError(fault)
        write(addr,data)
        writes.append(addr)

    def inject_read(addr,size):
        data = read(addr,size)
        if writes and fault == "readback":
            return bytes([data[0]^1])+data[1:]
        return data

    old.port.write, old.port.read = inject_write, inject_read
    if fault == "axi":
        old.transport.regs[old.sdk.STATUS] |= old.sdk.AXI_ERR
    with pytest.raises((RuntimeError, IOError)):
        s.advance(4)
    assert s.failed and old.failed and s.published == before
    assert len(old.records) == 3
    assert bool(writes) == (fault in ("middle","last","readback"))
    new = recover_mock_session(s)
    try:
        assert new.published == before
        assert new.committer.epoch == previous.epoch+1
        with pytest.raises(RuntimeError):
            s.advance(1)
        while len(new.published)<len(p)+len(outputs):
            new.advance(len(p)+len(outputs)-len(new.published))
        assert new.published == tuple(p+outputs)
        assert len(t.records)==len(expected)
        for x,y in zip(t.records,expected):
            for k in ("position","input_token","decision","logits_sha256","state_sha256"):
                assert x[k]==y[k]
        for base,size in new.committer.regions:
            start,end = base & ~63,(base+size+63)&~63
            assert new.committer.runtime.read_ddr(start,end-start)==t.dram[start:end].tobytes()
    finally:
        new.committer.close()
