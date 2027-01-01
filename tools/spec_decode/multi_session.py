"""Continuous E4-B functional reference with actual multirow ISA Verify.

Accepted KV and convolution bytes are published from the separate Verify state.
CPU copies establish functionality, not AXI/PS coherency or FPGA speedup.
"""

from .session import RoundTrace
from .state_commit import publish_prefix


class MultiSpecSession:
    def __init__(self, target, kernel, draft, prompt, seed, eos_ids=(), last_input_pos=126, committer=None):
        if not prompt or target.position != len(prompt):
            raise ValueError("Target must already contain the prompt")
        self.target, self.kernel, self.draft = target, kernel, draft
        self.published = tuple(prompt) + (seed,)
        self.pending = seed
        self.state_pos = len(prompt) - 1
        self.eos_ids = frozenset(eos_ids)
        self.last_input_pos = min(last_input_pos, target.image.cap - 1)
        self.stopped = seed in self.eos_ids or self.state_pos >= self.last_input_pos
        self.failed = False
        self.traces = []
        self.verifications = []
        self.committer = committer or publish_prefix

    def advance(self, remaining, gamma=1):
        if self.failed or self.stopped:
            raise RuntimeError("Session stopped or requires recovery")
        if type(remaining) is not int or remaining < 1 or gamma not in (0, 1, 3):
            raise ValueError("Invalid budget or draft length")
        budget = min(gamma + 1, remaining, self.last_input_pos - self.state_pos)
        guesses = tuple(self.draft.propose(self.published, budget - 1))
        if len(guesses) > budget - 1 or any(type(t) is not int or not 0 <= t < self.target.a.vocab for t in guesses):
            raise ValueError("Invalid draft output")
        # Only frozen 1/2/4-row programs. Partial 3-row proposal falls back to 2.
        n = max(k for k in (1, 2, 4) if k <= len(guesses) + 1 and k <= self.kernel.max_rows)
        guesses = guesses[:n - 1]
        seed, before = self.pending, self.state_pos
        inputs = (seed,) + guesses
        checkpoint = self.target.checkpoint()
        try:
            result = self.kernel.execute(inputs, self.target.position)
            ids = self.target.output_ids
            decisions = tuple(min(ids[i] for i, v in enumerate(row) if v == row.max())
                              for row in result['logits'])
            emitted = []
            accepted = 0
            for row, decision in enumerate(decisions):
                emitted.append(decision)
                matched = row < len(guesses) and guesses[row] == decision
                accepted += int(matched)
                if decision in self.eos_ids or len(emitted) >= remaining:
                    self.stopped = True
                    break
                if not matched:
                    break
            commit = self.committer(self.target, result, inputs, len(emitted))
            if len(emitted) == n and self.target.state_digest() != result['state_sha256']:
                raise AssertionError("Full accepted multirow state differs from replay")
            self.state_pos += len(emitted)
            self.pending = emitted[-1]
            self.published += tuple(emitted)
            self.stopped |= self.state_pos >= self.last_input_pos
            self.verifications.append({k: v for k, v in result.items()
                                       if k not in ('logits', 'prefix_states')})
            self.verifications[-1].update(commit_backend=getattr(self.committer,'backend_name','byte-precise-prefix-publication'), **commit,
                                         discarded_verify_rows=n-len(emitted))
            trace = RoundTrace(len(self.traces), before, seed, guesses, decisions, accepted,
                               inputs[:len(emitted)], tuple(emitted), self.pending,
                               self.state_pos, self.target.state_digest(), self.stopped)
            self.traces.append(trace)
            return trace
        except Exception:
            self.target.restore(checkpoint)
            self.failed = True
            raise
