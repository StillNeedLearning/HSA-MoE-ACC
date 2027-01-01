"""Delayed writes and poisoned partial commits, without /dev/mem access."""
from dataclasses import replace
from pathlib import Path
import sys
import importlib.util
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.spec_decode.commit_protocol import (CommitCoordinator, LineUpdate, RoundIdentity,
                                               RuntimeCommitPort, make_lines)


class DelayedPort:
    capacity = 256
    def __init__(self, fail=False, corrupt=False):
        self.memory = bytearray(range(256))
        self.queued = []
        self.events = []
        self.fail, self.corrupt = fail, corrupt

    def drain(self):
        self.events.append('drain')
        for address, data in self.queued:
            self.memory[address:address+len(data)] = data
        if self.corrupt and self.queued:
            self.memory[self.queued[-1][0]] ^= 1
        self.queued.clear()

    def read(self, address, length):
        self.events.append('read')
        return bytes(self.memory[address:address+length])

    def write(self, address, data):
        self.events.append('write')
        if self.fail and self.queued:
            raise IOError('Injected second-write failure')
        self.queued.append((address, bytes(data)))


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.identity = RoundIdentity('run-a', 4, 7, 'program-1', 'layout-1')
        self.lines = make_lines([(3,b'abc','k'),(65,b'xy','v')], [(0,128)], 256)

    def test_mask_merge_and_no_premature_publication(self):
        p = DelayedPort()
        c = CommitCoordinator(p,self.identity,10,2)
        original = bytes(p.memory)
        c.decide(self.identity,1,99,self.lines)
        self.assertEqual(bytes(p.memory),original)
        self.assertIsNone(c.commit_record)
        record = c.commit(self.identity)
        expected = bytearray(original)
        expected[3:6]=b'abc';expected[65:67]=b'xy'
        self.assertEqual(p.memory,expected)
        self.assertEqual(record['payload_bytes'],5)
        self.assertEqual(record['aligned_write_bytes'],128)
        self.assertEqual(record['state_pos'],11)
        self.assertEqual(p.events,['drain','read','read','write','write','drain','read','read'])
        with self.assertRaises(ValueError):c.commit(self.identity)

    def test_partial_failure_quarantines_without_rollback_claim(self):
        p=DelayedPort(fail=True)
        c=CommitCoordinator(p,self.identity,10,2)
        c.decide(self.identity,2,88,self.lines)
        with self.assertRaises(IOError):c.commit(self.identity)
        self.assertEqual(c.state,'QUARANTINED')
        self.assertEqual(c.state_pos,10)
        self.assertIsNone(c.commit_record)
        # In-flight first write can still land after the software error.
        p.drain()
        self.assertEqual(p.memory[3:6],b'abc')
        with self.assertRaises(ValueError):c.commit(self.identity)

    def test_bad_readback_quarantines(self):
        c=CommitCoordinator(DelayedPort(corrupt=True),self.identity,10,2)
        c.decide(self.identity,1,88,self.lines)
        with self.assertRaises(IOError):c.commit(self.identity)
        self.assertEqual(c.state,'QUARANTINED')

    def test_identity_cancel_and_invalid_lengths(self):
        c=CommitCoordinator(DelayedPort(),self.identity,10,2)
        with self.assertRaises(ValueError):c.decide(replace(self.identity,epoch=3),1,0,self.lines)
        for n in (0,3,True):
            with self.assertRaises(ValueError):c.decide(self.identity,n,0,self.lines)
        c.cancel(self.identity)
        with self.assertRaises(ValueError):c.commit(self.identity)

    def test_patch_ownership_overlap_alignment(self):
        for patches in ([(200,b'x','bad')], [(3,b'xy','a'),(4,b'z','b')]):
            with self.assertRaises(ValueError):make_lines(patches,[(0,128)],256)
        c=CommitCoordinator(DelayedPort(),self.identity,10,2)
        with self.assertRaises(ValueError):c.decide(self.identity,1,0,[LineUpdate(1,1,bytes(64))])

    def test_existing_runtime_public_methods_adapter(self):
        class Runtime:
            def stop_and_drain(self):self.drained=True
            def read_ddr(self,a,n):return bytes(n)
            def write_ddr(self,a,data,verify_sha):self.last=(a,data,verify_sha)
        runtime=Runtime()
        port=RuntimeCommitPort(runtime,256)
        port.drain();port.write(64,bytes(64))
        self.assertTrue(runtime.drained)
        self.assertTrue(runtime.last[2])
        self.assertEqual(len(port.read(0,64)),64)

    def test_actual_multirow_patches_through_aligned_protocol(self):
        from tools.spec_decode.lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture
        from tools.spec_decode.rows import RowsKernel
        a=reduced_architecture()
        target=LFM3ISATarget(a,RandomWeights(a))
        target.prefill([1,2,3,4,5,6])
        checkpoint=target.checkpoint()
        result=RowsKernel(target).execute([17,18],target.position)
        for accepted in (1,2):
            target.restore(checkpoint)
            for token in [17,18][:accepted]:target.feed(token,target.position)
            expected=target.state_digest()
            target.restore(checkpoint)
            class ArrayPort:
                capacity=len(target.dram)
                def drain(self):pass
                def read(self,address,length):return target.dram[address:address+length].tobytes()
                def write(self,address,data):
                    import numpy as np
                    target.dram[address:address+len(data)]=np.frombuffer(data,dtype=np.uint8)
            prefix=result['prefix_states'][accepted-1]
            lines=make_lines(prefix['patches'],target.B.state_regions(target.image),len(target.dram))
            coordinator=CommitCoordinator(ArrayPort(),self.identity,5,2)
            coordinator.decide(self.identity,accepted,99,lines)
            record=coordinator.commit(self.identity)
            self.assertEqual(target.state_digest(),expected)
            self.assertEqual(record['payload_bytes'],prefix['copied_bytes'])

    def team_runtime(self):
        path=ROOT/'boards/zcu102/hsa_shell_runtime.py'
        name='_lsn_existing_hsa_runtime'
        if name not in sys.modules:
            spec=importlib.util.spec_from_file_location(name,path)
            module=importlib.util.module_from_spec(spec)
            sys.modules[name]=module;spec.loader.exec_module(module)
        return sys.modules[name]

    def test_actual_team_runtime_mock_transport(self):
        module=self.team_runtime()
        transport=module.MockShellTransport()
        with module.HSAShellRuntime(transport,poll_s=.0001) as runtime:
            original=bytes(range(128))
            runtime.write_ddr(0,original)
            port=RuntimeCommitPort(runtime,128)
            coordinator=CommitCoordinator(port,self.identity,10,2)
            coordinator.decide(self.identity,1,99,self.lines)
            record=coordinator.commit(self.identity)
            expected=bytearray(original);expected[3:6]=b'abc';expected[65:67]=b'xy'
            self.assertEqual(runtime.read_ddr(0,128),bytes(expected))
            self.assertEqual(record['state_pos'],11)
            self.assertEqual(transport.evidence,'mock')

    def test_existing_runtime_sticky_error_blocks_commit(self):
        module=self.team_runtime()
        transport=module.MockShellTransport()
        runtime=module.HSAShellRuntime(transport,poll_s=.0001)
        runtime.preflight()
        coordinator=CommitCoordinator(RuntimeCommitPort(runtime,128),self.identity,10,2)
        coordinator.decide(self.identity,1,99,self.lines)
        transport.regs[module.STATUS]|=module.AXI_ERR
        try:
            with self.assertRaises(RuntimeError):coordinator.commit(self.identity)
            self.assertEqual(coordinator.state,'QUARANTINED')
            self.assertTrue(runtime.quarantined)
            self.assertEqual(coordinator.state_pos,10)
        finally:runtime.close()


if __name__=='__main__':unittest.main()
