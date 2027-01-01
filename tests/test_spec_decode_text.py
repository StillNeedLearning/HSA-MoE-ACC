"""Local text formatting must preserve template bytes and generation blocks."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

from tokenizers import Tokenizer, models, pre_tokenizers

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.spec_decode.text import tokenize_prompt


class TextTests(unittest.TestCase):
    def test_local_generation_template(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tokenizer = Tokenizer(models.WordLevel({"[UNK]": 0, "BOS": 1, "Hi": 2, "reply": 3}, unk_token="[UNK]"))
            tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
            tokenizer.save(str(root / "tokenizer.json"))
            (root / "tokenizer_config.json").write_text(json.dumps({"bos_token": "BOS", "eos_token": "EOS"}))
            template = '{{ bos_token }} {{ messages[0]["content"] }} {% generation %}reply{% endgeneration %}'
            (root / "chat_template.jinja").write_text(template)
            _, rendered, ids = tokenize_prompt(root, "Hi")
            self.assertEqual(rendered, "BOS Hi reply")
            self.assertEqual(ids, [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
