"""Independent stateful fixtures for E4-A control, not LFM3 numerical tests."""

import hashlib
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.spec_decode.session import NGramDraft, SerialSpecSession


def decision(prefix):
    # Depends on the entire accepted prefix, exposing stale/wrong draft feeds.
    return (sum((i + 1) * token for i, token in enumerate(prefix)) + len(prefix)) % 29


class StatefulTarget:
    def __init__(self, prompt, decide=decision):
        self.tokens = list(prompt)
        self.decide = decide
        self.calls = 0

    def feed(self, token, position):
        if position != len(self.tokens):
            raise AssertionError("wrong position or repeated seed")
        self.tokens.append(token)
        self.calls += 1
        return self.decide(self.tokens)

    def state_digest(self):
        # Surrogate full KV history and last six convolution inputs.
        state = (tuple(self.tokens), tuple(self.tokens[-6:]))
        return hashlib.sha256(repr(state).encode()).hexdigest()


class ForcedDraft:
    def __init__(self, rejection=None, decide=decision):
        self.rejection, self.decide = rejection, decide

    def propose(self, published, limit):
        prefix = list(published)
        guesses = []
        for i in range(limit):
            token = self.decide(prefix)
            if i == self.rejection:
                token = (token + 1) % 29
            guesses.append(token)
            prefix.append(token)
        return guesses


class SessionTests(unittest.TestCase):
    def assert_matches_serial(self, prompt, draft, gamma, count=19, eos=(),
                              last=126, decide=decision):
        target = StatefulTarget(prompt, decide)
        seed = decide(prompt)
        session = SerialSpecSession(target, draft, prompt, seed, eos, last)
        reference = StatefulTarget(prompt, decide)
        pending = seed
        output = []
        while len(output) < count and not session.stopped:
            trace = session.advance(count - len(output), gamma)
            expected = []
            for _ in trace.emitted_ids:
                pending = reference.feed(pending, len(reference.tokens))
                expected.append(pending)
            self.assertEqual(trace.emitted_ids, tuple(expected))
            self.assertEqual(trace.state_digest, reference.state_digest())
            self.assertEqual(trace.state_pos_after, len(reference.tokens) - 1)
            self.assertEqual(trace.pending_token, pending)
            self.assertEqual(len(trace.accepted_input_ids), len(trace.emitted_ids))
            self.assertEqual(trace.accepted_input_ids[0], trace.seed)
            self.assertEqual(trace.accepted_input_ids[1:], trace.emitted_ids[:-1])
            output.extend(trace.emitted_ids)
        self.assertEqual(target.tokens, reference.tokens)
        self.assertEqual(target.calls, len(output))
        return session, output

    def test_every_rejection_and_full_acceptance(self):
        for gamma in (0, 1, 3):
            for reject in [None, *range(gamma)]:
                with self.subTest(gamma=gamma, rejection=reject):
                    s, _ = self.assert_matches_serial([4, 8, 2], ForcedDraft(reject), gamma)
                    expected = gamma + 1 if reject is None else reject + 1
                    self.assertEqual(len(s.traces[0].emitted_ids), expected)
                    self.assertEqual(s.traces[0].accepted_drafts,
                                     gamma if reject is None else reject)

    def test_length_clips_without_feeding_pending(self):
        for remaining in (1, 2, 3, 4):
            with self.subTest(remaining=remaining):
                s, output = self.assert_matches_serial([9], ForcedDraft(), 3, count=remaining)
                self.assertEqual(len(output), remaining)
                self.assertTrue(s.stopped)

    def test_eos_at_each_output_position(self):
        def increment(prefix):
            return prefix[-1] + 1
        for eos in (2, 3, 4, 5):
            with self.subTest(eos=eos):
                s, output = self.assert_matches_serial(
                    [0], ForcedDraft(decide=increment), 3,
                    eos=(eos,), decide=increment)
                self.assertEqual(output[-1], eos)
                self.assertNotEqual(s.target.tokens[-1], eos)
                self.assertTrue(s.stopped)

    def test_seed_eos_and_position_boundary(self):
        s = SerialSpecSession(StatefulTarget([1]), NGramDraft(), [1], 7, (7,))
        with self.assertRaises(RuntimeError):
            s.advance(3)
        for last in (6, 7, 13, 14, 126):
            with self.subTest(last=last):
                s, _ = self.assert_matches_serial([1] * last, ForcedDraft(), 3)
                self.assertEqual(s.state_pos, min(last - 1 + 19, 126))
        s, output = self.assert_matches_serial([1] * 126, ForcedDraft(), 3, last=126)
        self.assertEqual(len(output), 1)
        self.assertEqual(s.state_pos, 126)

    def test_ngram_empty_and_repeated_history(self):
        draft = NGramDraft(3)
        self.assertEqual(draft.propose([1, 2, 3], 3), ())
        self.assertEqual(draft.propose([1, 2, 3, 1, 2], 3), (3, 1, 2))
        s, _ = self.assert_matches_serial([1, 2, 3], draft, 3)
        self.assertEqual(len(s.traces[0].draft_ids), 0)
        self.assertEqual(len(s.traces[0].emitted_ids), 1)

    def test_randomized_histories(self):
        rng = random.Random(20261227)
        for _ in range(100):
            prompt = [rng.randrange(29) for _ in range(rng.randrange(1, 16))]
            self.assert_matches_serial(prompt, NGramDraft(), rng.choice((0, 1, 3)))

    def test_invalid_draft_does_not_mutate_target(self):
        class BadDraft:
            def propose(self, published, limit):
                return [-1]
        target = StatefulTarget([1])
        s = SerialSpecSession(target, BadDraft(), [1], 3)
        with self.assertRaises(ValueError):
            s.advance(4)
        self.assertEqual(target.calls, 0)

    def test_target_failure_prevents_reuse(self):
        class FailingTarget(StatefulTarget):
            def feed(self, token, position):
                super().feed(token, position)
                raise OSError("simulated backend failure after state write")
        target = FailingTarget([1])
        s = SerialSpecSession(target, NGramDraft(), [1], 3)
        with self.assertRaises(OSError):
            s.advance(3)
        with self.assertRaises(RuntimeError):
            s.advance(3)
        self.assertEqual(target.calls, 1)


if __name__ == "__main__":
    unittest.main()
