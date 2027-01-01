"""Text-only use of local official tokenizer and chat template, no remote code."""

import json
from pathlib import Path


def tokenize_prompt(folder, text):
    return tokenize_messages(folder, [{"role": "user", "content": text}])


def tokenize_messages(folder, messages):
    if not isinstance(messages, list) or len(messages) not in (1, 3) or any(
            not isinstance(m, dict) or m.get("role") != ("assistant" if i % 2 else "user")
            or not isinstance(m.get("content"), str) or not m["content"].strip()
            for i, m in enumerate(messages)):
        raise ValueError("Expected one or two user turns with an intervening assistant reply")
    from jinja2 import nodes
    from jinja2.ext import Extension
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    from tokenizers import Tokenizer
    folder = Path(folder)
    config = json.loads((folder / "tokenizer_config.json").read_text(encoding="utf-8"))
    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    class GenerationBlock(Extension):
        # HF's generation marker annotates assistant-token masks. Text rendering
        # is unchanged; this text-only runner does not request those masks.
        tags = {"generation"}

        def parse(self, parser):
            line = next(parser.stream).lineno
            body = parser.parse_statements(("name:endgeneration",), drop_needle=True)
            return nodes.Scope(body).set_lineno(line)

    environment = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True,
                                               extensions=["jinja2.ext.loopcontrols", GenerationBlock])

    def fail(message):
        raise ValueError(message)

    template = environment.from_string((folder / "chat_template.jinja").read_text(encoding="utf-8"))
    rendered = template.render(messages=messages,
                               bos_token=config["bos_token"], eos_token=config["eos_token"],
                               add_generation_prompt=True, enable_thinking=False,
                               tools=None, raise_exception=fail)
    ids = tokenizer.encode(rendered, add_special_tokens=False).ids
    if not ids:
        raise ValueError("Tokenizer produced no prompt IDs")
    return tokenizer, rendered, ids
