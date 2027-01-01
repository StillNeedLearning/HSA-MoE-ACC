import unittest
from unittest.mock import patch

from tools.spec_decode.generate import generate
from tools.spec_decode.lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        arch = reduced_architecture()
        cls.target = LFM3ISATarget(arch, RandomWeights(arch))

    def test_independent_generation(self):
        t = self.target
        prompt = [1, 2, 3, 4, 5, 6]
        ref = generate(t, prompt, max_new_tokens=7)
        digest = t.state_digest()
        self.assertEqual(ref.rounds, ())
        for mode in ("serial", "rows2"):
            actual = generate(t, prompt, mode=mode, max_new_tokens=7)
            self.assertEqual(actual.token_ids, ref.token_ids)
            self.assertEqual(actual.committed_inputs, 12)
            self.assertEqual(actual.pending_token, ref.token_ids[-1])
            self.assertEqual(t.state_digest(), digest)
            for eos in ((), (ref.token_ids[0],)):
                r = generate(t, prompt, mode=mode, max_new_tokens=7 if eos else 1, eos_ids=eos)
                self.assertEqual(r.token_ids, ref.token_ids[:1])
                self.assertEqual(r.finish_reason, "eos" if eos else "length")
                self.assertEqual(r.rounds, ())

    def test_two_rows_without_serial_decode(self):
        t = self.target
        prompt = [1, 2, 3, 4, 5, 6]
        ref = generate(t, prompt, max_new_tokens=7)
        digest = t.state_digest()
        with patch.object(t, "feed", wraps=t.feed) as feed:
            r = generate(t, prompt, max_new_tokens=7, mode="rows2")
            self.assertEqual(feed.call_count, len(prompt))
        self.assertEqual(sum(x.accepted_drafts for x in r.rounds), 1)
        self.assertEqual(r.token_ids, ref.token_ids)
        self.assertEqual(t.state_digest(), digest)

    def test_invalid_request_preserves_active_target(self):
        t = self.target
        with patch.object(t, "reset") as reset:
            for prompt, budget in (([], 1), ([True], 1), ([1], 128), ([1], 0)):
                with self.assertRaises(ValueError):
                    generate(t, prompt, max_new_tokens=budget)
            reset.assert_not_called()


    def test_accept_reject_eos_and_prefix_state(self):
        t = self.target
        prompt = [1, 2, 3, 4, 5, 6]
        baseline = generate(t, prompt, max_new_tokens=7)
        steps = list(t.records)
        seed, second = baseline.token_ids[:2]
        self.assertNotEqual(seed, second)
        for accept in (False, True):
            for stop in (False, True):
                with self.subTest(accept=accept, stop=stop):
                    class FirstProposal:
                        def propose(self, history, limit):
                            if len(history) != len(prompt) + 1 or not limit:
                                return ()
                            return (second if accept else (second + 1) % t.a.vocab,)
                    for mode in ("serial", "rows2"):
                        result = generate(t, prompt, max_new_tokens=7, mode=mode,
                                          draft=FirstProposal(), eos_ids=(second,) if stop else ())
                        self.assertEqual(result.rounds[0].accepted_drafts, int(accept))
                        self.assertEqual(result.token_ids, baseline.token_ids[:2 if stop else 7])
                        self.assertEqual(result.finish_reason, "eos" if stop else "length")
                        pos = len(prompt) - 1
                        for trace in result.rounds:
                            self.assertEqual(trace.state_pos_before, pos)
                            pos += len(trace.emitted_ids)
                            self.assertEqual(trace.state_pos_after, pos)
                            self.assertEqual(trace.pending_token, steps[pos]["decision"])
                            self.assertEqual(trace.state_digest, steps[pos]["state_sha256"])
                        self.assertEqual(t.position, pos + 1)

    def test_last_legal_request(self):
        t = self.target
        prompt = [i % t.a.vocab for i in range(125)]
        ref = generate(t, prompt, max_new_tokens=3)
        digest = t.state_digest()
        class Proposal:
            def propose(self, history, limit):
                return ref.token_ids[1:1+limit]
        result = generate(t, prompt, mode="rows2", max_new_tokens=3, draft=Proposal())
        self.assertEqual(result.token_ids, ref.token_ids)
        self.assertEqual(result.committed_inputs, 127)
        self.assertEqual(result.rounds[0].state_pos_after, 126)
        self.assertEqual(t.state_digest(), digest)
