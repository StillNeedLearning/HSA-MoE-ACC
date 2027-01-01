"""CPU checkpoint reference for VERIFY_DONE/COMMIT and rejection-state tests.

Rows execute serially via the real ISA Target. This is NOT a multirow compiler,
hardware shadow implementation or weight-reuse demonstration.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class VerifyResult:
    request: str
    epoch: int
    round_id: int
    inputs: tuple[int, ...]
    decisions: tuple[int, ...]
    prefix_state_hashes: tuple[str, ...]


class CheckpointVerifier:
    def __init__(self, target, request="local", epoch=0):
        self.target, self.request, self.epoch = target, request, epoch
        self.next_round = 0
        self.pending = None
        self.failed = False

    def verify(self, inputs):
        if self.failed or self.pending is not None:
            raise RuntimeError("Resolve current transaction or recover before Verify")
        inputs = tuple(inputs)
        if len(inputs) not in (1, 2, 4):
            raise ValueError("Verify requires 1, 2 or 4 rows")
        if self.target.position + len(inputs) > min(self.target.image.cap, 127):
            raise ValueError("Verify would exceed position budget")
        if any(type(t) is not int or not 0 <= t < self.target.a.vocab for t in inputs):
            raise ValueError("Invalid Verify input token")
        committed = self.target.checkpoint()
        decisions, hashes, prefixes = [], [], []
        try:
            for token in inputs:
                decisions.append(self.target.feed(token, self.target.position))
                hashes.append(self.target.state_digest())
                prefixes.append(self.target.checkpoint())
        except Exception:
            self.target.restore(committed)
            self.failed = True
            raise
        self.target.restore(committed)
        result = VerifyResult(self.request, self.epoch, self.next_round, inputs,
                              tuple(decisions), tuple(hashes))
        self.pending = (result, prefixes)
        return result

    def _identity(self, result):
        if self.failed or self.pending is None or result is not self.pending[0]:
            raise ValueError("Unknown, stale, duplicate or failed transaction")

    def commit(self, result, accepted_input_len):
        self._identity(result)
        if type(accepted_input_len) is not int or not 1 <= accepted_input_len <= len(result.inputs):
            raise ValueError("Invalid accepted input prefix")
        self.target.restore(self.pending[1][accepted_input_len - 1])
        self.pending = None
        self.next_round += 1
        return result.decisions[accepted_input_len - 1]

    def cancel(self, result):
        self._identity(result)
        # Target was restored at VERIFY_DONE; do not expose any speculative rows.
        self.pending = None
        self.next_round += 1
