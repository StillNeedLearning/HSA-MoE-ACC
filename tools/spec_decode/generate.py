"""Single-request greedy inference. No reference answer or serial dry run."""
from dataclasses import dataclass

from .session import NGramDraft, RoundTrace, SerialSpecSession


@dataclass(frozen=True)
class Generation:
    token_ids: tuple[int, ...]
    finish_reason: str
    committed_inputs: int
    pending_token: int
    rounds: tuple[RoundTrace, ...]


def generate(target, prompt_ids, *, max_new_tokens, eos_ids=(), mode="off", draft=None):
    """Reset the supplied LFM3ISATarget and execute one independent request.

    Modes: off (ordinary greedy), serial (E4-A), rows2 (E4-B).
    The final emitted token is pending, not in the committed KV/conv prefix.
    """
    prompt, eos = tuple(prompt_ids), tuple(eos_ids)
    if mode not in ("off", "serial", "rows2") or (mode == "off" and draft is not None):
        raise ValueError("Choose off without draft, serial or rows2")
    if not prompt or any(type(i) is not int or not 0 <= i < target.a.vocab
                         for i in prompt + eos):
        raise ValueError("Expected a nonempty prompt and valid token IDs")
    if type(max_new_tokens) is not int or max_new_tokens < 1:
        raise ValueError("max_new_tokens must be a positive integer")
    if len(prompt) + max_new_tokens > min(128, target.image.cap + 1):
        raise ValueError("Request exceeds supported context")
    kernel = None
    if mode == "rows2":
        from .rows import RowsKernel
        from .multi_session import MultiSpecSession
        kernel = RowsKernel(target, max_rows=2)
    target.reset()
    seed = target.prefill(prompt)
    tokens = [seed]
    traces = []
    if mode == "off":
        while len(tokens) < max_new_tokens and tokens[-1] not in eos:
            tokens.append(target.feed(tokens[-1], target.position))
    else:
        proposal = NGramDraft() if draft is None else draft
        if kernel is None:
            session = SerialSpecSession(target, proposal, prompt, seed, eos)
        else:
            session = MultiSpecSession(target, kernel, proposal, prompt, seed, eos)
        while len(tokens) < max_new_tokens and not session.stopped:
            trace = session.advance(max_new_tokens - len(tokens), gamma=1)
            traces.append(trace)
            tokens.extend(trace.emitted_ids)
    reason = "eos" if tokens[-1] in eos else "length"
    if target.position != len(prompt) + len(tokens) - 1 or (
            reason == "length" and len(tokens) != max_new_tokens):
        raise RuntimeError("Incomplete generation or invalid committed prefix")
    return Generation(tuple(tokens), reason, target.position, tokens[-1], tuple(traces))
