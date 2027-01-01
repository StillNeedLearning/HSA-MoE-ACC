"""Rejected numerical ISA states cannot leak into subsequent committed steps."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.spec_decode.lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture
from tools.spec_decode.transaction import CheckpointVerifier


class TransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        a = reduced_architecture()
        cls.target = LFM3ISATarget(a, RandomWeights(a))

    def setUp(self):
        self.target.reset()

    def test_all_prefixes_match_serial_after_full_verify(self):
        target = self.target
        # Cross convolution ring slot 6/7 and the reduced sliding boundary 7/8.
        prompt = [1, 2, 3, 4, 5, 6]
        target.prefill(prompt)
        initial = target.checkpoint()
        initial_hash = target.state_digest()
        for n in (1, 2, 4):
            for accepted in range(1, n + 1):
                with self.subTest(n=n, accepted=accepted):
                    target.restore(initial)
                    inputs = (17, 18, 19, 20)[:n]
                    expected_ids = []
                    for token in inputs[:accepted]:
                        expected_ids.append(target.feed(token, target.position))
                    expected_hash = target.state_digest()
                    # Check next token AFTER committing; this catches stale rejected history.
                    pending = expected_ids[-1]
                    expected_next = target.feed(pending, target.position)
                    next_hash = target.state_digest()
                    target.restore(initial)
                    verifier = CheckpointVerifier(target)
                    result = verifier.verify(inputs)
                    self.assertEqual(target.position, len(prompt))
                    self.assertEqual(target.state_digest(), initial_hash)
                    self.assertEqual(result.decisions[:accepted], tuple(expected_ids))
                    self.assertEqual(verifier.commit(result, accepted), pending)
                    self.assertEqual(target.state_digest(), expected_hash)
                    self.assertEqual(target.feed(pending, target.position), expected_next)
                    self.assertEqual(target.state_digest(), next_hash)
                    with self.assertRaises(ValueError):
                        verifier.commit(result, accepted)

    def test_verify_done_cancel_and_stale_identity(self):
        target = self.target
        target.prefill([1, 2, 3])
        before = target.state_digest()
        verifier = CheckpointVerifier(target, request="session-a", epoch=4)
        result = verifier.verify([4, 5])
        self.assertEqual(target.state_digest(), before)
        with self.assertRaises(RuntimeError):
            verifier.verify([6, 7])
        with self.assertRaises(ValueError):
            verifier.commit(replace(result, epoch=3), 1)
        with self.assertRaises(ValueError):
            verifier.commit(result, 0)
        verifier.cancel(result)
        self.assertEqual(target.state_digest(), before)
        with self.assertRaises(ValueError):
            verifier.commit(result, 1)
        later = verifier.verify([4])
        self.assertEqual(later.round_id, 1)
        verifier.commit(later, 1)
        self.assertEqual(target.position, 4)


if __name__ == "__main__":
    unittest.main()
