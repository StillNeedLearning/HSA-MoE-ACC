"""Actual multirow ISA versus the immutable serial LFM3 adapter."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.spec_decode.lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture
from tools.spec_decode.rows import RowsKernel
from tools.spec_decode.state_commit import publish_prefix


class RowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        a = reduced_architecture()
        cls.target = LFM3ISATarget(a, RandomWeights(a))
        cls.kernel = RowsKernel(cls.target)

    def test_rows_exact_and_weight_reuse(self):
        t = self.target
        for prefix in ([], [1, 2, 3, 4, 5, 6], list(range(12))):
            for n in (1, 2, 4):
                with self.subTest(prefix=len(prefix), rows=n):
                    t.reset()
                    if prefix:
                        t.prefill(prefix)
                    tokens = [17, 18, 19, 20][:n]
                    result = self.kernel.execute(tokens, t.position)
                    counters = t.B.instrument_matrix_reads(t.image, t.machine.slices[0])
                    for token in tokens:
                        t.feed(token, t.position)
                    self.assertEqual(result['logits_sha256'], [r['logits_sha256'] for r in t.records[-n:]])
                    self.assertEqual(result['state_sha256'], t.state_digest())
                    # ACT_ROWS=4: MXU internally replays FIFO data across two
                    # MCOLS=2 groups without fetching the weight from DDR again.
                    for category in ('backbone_matrix_bytes', 'head_matrix_bytes'):
                        self.assertEqual(result['mm_read_bytes'][category] * n,
                                         counters[category])
                    self.assertEqual(result['mm_read_bytes']['kv_matrix_bytes'], counters['kv_matrix_bytes'])

    def test_rejected_suffix_does_not_change_committed_reference(self):
        t = self.target
        t.reset()
        t.prefill([1, 2, 3, 4, 5, 6])
        checkpoint = t.checkpoint()
        original = t.state_digest()
        result = self.kernel.execute([17, 18, 19, 20], t.position)
        # execute uses a separate ISA Machine; main committed Target stays intact.
        self.assertEqual(t.state_digest(), original)
        for accepted in range(1, 5):
            t.restore(checkpoint)
            for token in [17, 18, 19, 20][:accepted]:
                t.feed(token, t.position)
            self.assertEqual(t.records[-1]['logits_sha256'], result['logits_sha256'][accepted - 1])

    def test_publication_matches_every_prefix_and_rejects_duplicate(self):
        t = self.target
        for prefix_len in (0, 6, 12):
            t.reset()
            if prefix_len:
                t.prefill(list(range(prefix_len)))
            checkpoint = t.checkpoint()
            inputs = [17, 18, 19, 20]
            for accepted in range(1, 5):
                with self.subTest(position=prefix_len, accepted=accepted):
                    t.restore(checkpoint)
                    for token in inputs[:accepted]:
                        t.feed(token, t.position)
                    expected_hash = t.state_digest()
                    pending = t.records[-1]['decision']
                    expected_next = t.feed(pending, t.position)
                    next_hash = t.state_digest()
                    t.restore(checkpoint)
                    result = self.kernel.execute(inputs, t.position)
                    metrics = publish_prefix(t, result, inputs, accepted)
                    self.assertEqual(metrics['commit_replay_rows'], 0)
                    self.assertGreater(metrics['copied_bytes'], 0)
                    self.assertEqual(t.state_digest(), expected_hash)
                    with self.assertRaises(ValueError):
                        publish_prefix(t, result, inputs, accepted)
                    self.assertEqual(t.feed(pending, t.position), expected_next)
                    self.assertEqual(t.state_digest(), next_hash)

    def test_changed_state_invalidates_verify(self):
        t = self.target
        t.reset()
        t.prefill([1, 2, 3])
        result = self.kernel.execute([17, 18], t.position)
        address, _ = t.B.state_regions(t.image)[0]
        t.dram[address] ^= 1
        changed = t.state_digest()
        with self.assertRaises(ValueError):
            publish_prefix(t, result, [17, 18], 1)
        self.assertEqual(t.state_digest(), changed)


if __name__ == '__main__':
    unittest.main()
