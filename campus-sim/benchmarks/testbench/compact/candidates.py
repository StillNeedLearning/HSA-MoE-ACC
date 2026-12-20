"""TB-240 candidates. Build one request from a snapshot and unmodified user text."""

import e8
from ablation import Lean
from e7 import StrictCatalog
from harness_v2.carrier import compact, cargo_context, cargo_prefix, readiness
from model_config import LOCAL_MODEL

# Total context of the reported runs, configured separately on the server.
WINDOWS = {'M-work': 8192, 'E7-neutral': 8192, 'B-loaders': 768,
           'B-work': 768, 'B-neutral': 768, 'short512': 512}


class Candidate(StrictCatalog):
    """Reuse E7's XML grammar and decoder, including both refusal forms."""

    def __init__(self, view, variant):
        if variant not in WINDOWS:
            raise ValueError(variant)
        self.variant = variant
        super().__init__(view)
        if variant == 'E7-neutral':
            prefix = super().packet('')['messages'][0]['content']
        elif variant == 'M-work':
            tools = '\n'.join(e8.medium_view(self.schemas))
            prefix = self.system + '\n' + e8.common_values(self.schemas) + '\n\n<tools>\n' + tools + '\n</tools>'
        else:
            prefix = cargo_prefix(self.system, self.schemas, self.devices)
        self.prompt = prefix + '\n' + self.state + readiness(view, self.devices, variant)

    def _context(self, view, names):
        if self.variant == 'E7-neutral':
            return super()._context(view, names)
        if self.variant == 'M-work':
            return Lean._context(view, names)
        return cargo_context(view, names, self.variant == 'short512')

    def messages(self, text):
        return [dict(role='system', content=self.prompt), dict(role='user', content='用户指令：' + text)]

    def packet(self, text, *, prompt_tokens=None):
        """For short512, measure messages(text) after applying the model's template."""
        limit = 256
        if self.variant == 'short512':
            if type(prompt_tokens) is not int or not 0 < prompt_tokens < 512:
                raise ValueError('Expected a positive template count below 512')
            limit = min(limit, 512 - prompt_tokens)
        return dict(messages=self.messages(text), temperature=0, max_tokens=limit, stream=False,
                    model=LOCAL_MODEL, grammar=self.grammar())
