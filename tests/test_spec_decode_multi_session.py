"""Continuous numerical multirow Verify with accepted-prefix state replay."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.spec_decode.lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture
from tools.spec_decode.multi_session import MultiSpecSession
from tools.spec_decode.rows import RowsKernel
from tools.spec_decode.run_isa import ReferenceDraft
from tools.spec_decode.session import NGramDraft


class MultiSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        a = reduced_architecture()
        cls.target = LFM3ISATarget(a, RandomWeights(a))
        cls.kernel = RowsKernel(cls.target)

    def test_continuous_accept_reject_and_stop(self):
        t = self.target
        prompt = [1, 2, 3, 4, 5, 6]
        t.reset()
        seed = t.prefill(prompt)
        outputs = [seed]
        for _ in range(9):
            outputs.append(t.feed(outputs[-1], t.position))
        reference = list(t.records)
        for gamma in (1, 3):
            for reject in (None, *range(gamma)):
                with self.subTest(gamma=gamma, reject=reject):
                    t.reset()
                    actual_seed = t.prefill(prompt)
                    draft = ReferenceDraft(prompt, outputs, t.a.vocab, reject)
                    session = MultiSpecSession(t, self.kernel, draft, prompt, actual_seed)
                    actual = [actual_seed]
                    while len(actual) < len(outputs):
                        trace = session.advance(len(outputs)-len(actual), gamma)
                        actual.extend(trace.emitted_ids)
                        for x, y in zip(reference, t.records):
                            self.assertEqual(x['logits_sha256'], y['logits_sha256'])
                            self.assertEqual(x['state_sha256'], y['state_sha256'])
                    self.assertEqual(actual, outputs)
                    self.assertEqual(len(t.records), len(reference))
                    self.assertEqual(session.verifications[0]['rows'], gamma+1)
                    self.assertEqual(session.traces[0].accepted_drafts,
                                     gamma if reject is None else reject)

    def test_eos_and_ngram_fallback(self):
        t = self.target
        prompt = [1, 2, 3, 1]
        t.reset()
        seed = t.prefill(prompt)
        eos = t.feed(seed, t.position)
        t.reset()
        t.prefill(prompt)
        s = MultiSpecSession(t, self.kernel, NGramDraft(), prompt, seed, (eos,))
        trace = s.advance(4)
        self.assertEqual(trace.emitted_ids, (eos,))
        self.assertTrue(s.stopped)
        self.assertEqual(t.position, len(prompt)+1)

    def test_natural_workload_equivalence_and_traffic(self):
        from tools.spec_decode.workload import compare
        result = compare(self.target, self.kernel, [1, 2, 3, 1], 6)
        self.assertTrue(result['passed'])
        self.assertEqual(len(result['generated_ids']), 6)
        self.assertEqual(result['commit_replay_rows'], 0)
        self.assertLessEqual(result['accepted_drafts'], result['proposed_drafts'])
        # Every Verify reads the same matrices once, independent of its 1/2 rows.
        serial = result['serial_decode_mm_read_bytes']
        spec = result['spec_decode_mm_read_bytes']
        for key in ('backbone_matrix_bytes', 'head_matrix_bytes'):
            self.assertGreater(serial[key], 0)
            self.assertEqual(serial[key] * result['verify_calls'], spec[key] * 5)

    def test_natural_workload_seed_eos(self):
        from tools.spec_decode.workload import compare
        t = self.target
        prompt = [1, 2]
        t.reset()
        seed = t.prefill(prompt)
        result = compare(t, self.kernel, prompt, 6, (seed,))
        self.assertEqual(result['generated_ids'], [seed])
        self.assertEqual(result['verify_calls'], 0)
        self.assertEqual(result['proposed_drafts'], 0)
        self.assertIsNone(result['acceptance_fraction'])


if __name__ == '__main__':
    unittest.main()
