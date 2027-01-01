"""Greedy E4-A: sequential Target, early rejection, no speculative Target writes.

This module supplies control semantics, not an LFM3 implementation or speedup.
The caller prefills Target and supplies its first, already emitted, pending token.
"""

from dataclasses import dataclass
from typing import Protocol, Sequence


class Target(Protocol):
    def feed(self, token: int, position: int) -> int:
        """Commit one input at position and return the greedy next token ID."""

    def state_digest(self) -> str:
        """Digest the effective committed state for correctness tracing."""


class Draft(Protocol):
    def propose(self, published: Sequence[int], limit: int) -> Sequence[int]:
        """Return up to limit guesses; published includes the pending seed."""


@dataclass(frozen=True)
class RoundTrace:
    round_id: int
    state_pos_before: int
    seed: int
    draft_ids: tuple[int, ...]
    target_ids: tuple[int, ...]
    accepted_drafts: int
    accepted_input_ids: tuple[int, ...]
    emitted_ids: tuple[int, ...]
    pending_token: int
    state_pos_after: int
    state_digest: str
    stopped: bool


class NGramDraft:
    """Longest suffix match, most recent historical occurrence wins.

    Uses only published history, with ephemeral guesses within this proposal.
    No independent neural state or rollback is necessary.
    """

    def __init__(self, max_ngram: int = 4):
        if type(max_ngram) is not int or max_ngram < 1:
            raise ValueError("max_ngram must be a positive integer")
        self.max_ngram = max_ngram

    def propose(self, published: Sequence[int], limit: int) -> tuple[int, ...]:
        history = tuple(published)
        guesses: list[int] = []
        for _ in range(limit):
            context = history + tuple(guesses)
            next_id = None
            for width in range(min(self.max_ngram, len(context)), 0, -1):
                suffix = context[-width:]
                for start in range(len(history) - width - 1, -1, -1):
                    if history[start:start + width] == suffix:
                        next_id = history[start + width]
                        break
                if next_id is not None:
                    break
            if next_id is None:
                break
            guesses.append(next_id)
        return tuple(guesses)


class SerialSpecSession:
    """One Target owner; call advance until an explicit generation stop.

    prompt is already processed. seed is already published but not fed to Target.
    remaining counts NEW outputs after seed, not the complete answer length.
    Target errors poison this wrapper: rebuild from a known prefix before reuse.
    """

    def __init__(self, target: Target, draft: Draft, prompt: Sequence[int],
                 seed: int, eos_ids: Sequence[int] = (), last_input_pos: int = 126):
        if not prompt:
            raise ValueError("a nonempty, already-prefilled prompt is required")
        if type(last_input_pos) is not int or last_input_pos < 0:
            raise ValueError("invalid last input position")
        self.target, self.draft = target, draft
        self.published = tuple(prompt) + (seed,)
        self.pending = seed
        self.state_pos = len(prompt) - 1
        self.eos_ids = frozenset(eos_ids)
        self.last_input_pos = last_input_pos
        self.stopped = seed in self.eos_ids or self.state_pos >= last_input_pos
        self.failed = False
        self.traces: list[RoundTrace] = []

    def advance(self, remaining: int, gamma: int = 1) -> RoundTrace:
        if self.failed:
            raise RuntimeError("Target failure: rebuild session from committed checkpoint")
        if self.stopped:
            raise RuntimeError("session is stopped")
        if type(remaining) is not int or remaining < 1:
            raise ValueError("remaining must be positive")
        if type(gamma) is not int or gamma not in (0, 1, 3):
            raise ValueError("first reference supports gamma=0, 1, 3")
        budget = min(gamma + 1, remaining, self.last_input_pos - self.state_pos)
        guesses = tuple(self.draft.propose(self.published, budget - 1))
        if len(guesses) > budget - 1 or any(type(t) is not int or t < 0 for t in guesses):
            raise ValueError("invalid draft result")
        # A partial proposal is valid; no proposal naturally falls back to one row.
        before, seed = self.state_pos, self.pending
        decisions: list[int] = []
        inputs: list[int] = []
        emitted: list[int] = []
        accepted = 0
        current = seed
        try:
            for row in range(len(guesses) + 1):
                decision = self.target.feed(current, self.state_pos + 1)
                if type(decision) is not int or decision < 0:
                    raise ValueError("Target must return a nonnegative integer token ID")
                self.state_pos += 1
                inputs.append(current)
                decisions.append(decision)
                emitted.append(decision)
                matched = row < len(guesses) and guesses[row] == decision
                accepted += int(matched)
                if decision in self.eos_ids or len(emitted) >= remaining:
                    self.stopped = True
                    break
                if not matched:
                    break
                current = decision
            self.pending = emitted[-1]
            self.published += tuple(emitted)
            self.stopped |= self.state_pos >= self.last_input_pos
            digest = self.target.state_digest()
        except Exception:
            self.failed = True
            raise
        trace = RoundTrace(len(self.traces), before, seed, guesses, tuple(decisions),
                           accepted, tuple(inputs), tuple(emitted), self.pending,
                           self.state_pos, digest, self.stopped)
        self.traces.append(trace)
        return trace
