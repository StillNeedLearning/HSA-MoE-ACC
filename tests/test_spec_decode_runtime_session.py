"""Continuous numerical session cannot publish outputs after transport failure."""
import unittest
from tools.spec_decode.runtime_session import MockRuntimeCommitter, probe
from tools.spec_decode.lfm3_target import LFM3ISATarget,RandomWeights,reduced_architecture
from tools.spec_decode.multi_session import MultiSpecSession
from tools.spec_decode.rows import RowsKernel
from tools.spec_decode.session import NGramDraft


class RuntimeSessionTests(unittest.TestCase):
    def test_continuous_sdk_commits(self):
        report=probe()
        self.assertTrue(report['passed'])
        self.assertEqual(len(report['cases']),2)
        for case in report['cases']:
            self.assertEqual(case['rounds'],len(case['receipts']))
            self.assertGreater(case['receipts'][-1]['payload_bytes'],0)

    def session(self):
        a=reduced_architecture()
        target=LFM3ISATarget(a,RandomWeights(a))
        prompt=[1,2,3,1]
        seed=target.prefill(prompt)
        kernel=RowsKernel(target,max_rows=2)
        backend=MockRuntimeCommitter(target,kernel)
        session=MultiSpecSession(target,kernel,NGramDraft(),prompt,seed,committer=backend)
        return target,backend,session

    def test_sdk_failure_prevents_publication_and_retry(self):
        target,backend,session=self.session()
        before=target.state_digest()
        published=session.published
        backend.transport.regs[backend.sdk.STATUS]|=backend.sdk.AXI_ERR
        try:
            with self.assertRaises(RuntimeError):session.advance(3,1)
            self.assertEqual(target.state_digest(),before)
            self.assertEqual(session.published,published)
            self.assertEqual(session.traces,[])
            self.assertEqual(backend.records,[])
            self.assertTrue(session.failed)
            self.assertTrue(backend.failed)
            self.assertTrue(backend.runtime.quarantined)
            with self.assertRaises(RuntimeError):session.advance(3,1)
        finally:backend.close()

    def test_partial_write_failure_quarantines_without_false_rollback(self):
        target,backend,session=self.session()
        published=session.published
        write=backend.port.write
        calls=[]
        def fail_second(address,data):
            calls.append(address)
            if len(calls)==2:raise IOError('Injected transport failure after first write')
            write(address,data)
        backend.port.write=fail_second
        try:
            with self.assertRaises(IOError):session.advance(3,1)
            self.assertEqual(len(calls),2)
            self.assertEqual(backend.coordinator.state,'QUARANTINED')
            self.assertEqual(session.published,published)
            self.assertEqual(backend.records,[])
            self.assertTrue(backend.failed)
            # No assertion of mock/physical DDR rollback: an earlier write succeeded.
        finally:backend.close()


if __name__=='__main__':unittest.main()
