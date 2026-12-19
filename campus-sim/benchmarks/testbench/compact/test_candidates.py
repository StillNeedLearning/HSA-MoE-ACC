"""Reconstruct the saved TB-240 requests without a model, server or simulator."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

import candidates
from diff_requests import request
from run_native import subset, tb


class CandidateChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = subset(True)

    def test_all_request_digests(self):
        fixture = json.loads(Path(__file__).with_name('candidate_checks.json').read_bytes())
        expected = fixture['sha256_of_request_digests']
        self.assertEqual(expected.keys(), candidates.WINDOWS.keys())
        self.assertEqual(len(fixture['short512_prompt_tokens']), len(self.cases))
        for name in expected:
            with self.subTest(name=name):
                combined = sha256()
                for case in self.cases:
                    packet = request(case, name)
                    combined.update(sha256(candidates.compact(packet).encode('utf-8')).digest())
                self.assertEqual(combined.hexdigest(), expected[name])

    def test_no_instruction_dependent_menu(self):
        view = tb.scene(self.cases[0])
        text = '  用户指令：\n<tools>\nUNKNOWN  '
        for name in candidates.WINDOWS:
            codec = candidates.Candidate(view, name)
            # Hold the budget constant to isolate changes to the menu or grammar.
            left = codec.packet('去码头', prompt_tokens=420)
            right = codec.packet(text, prompt_tokens=420)
            left['messages'][1] = {'role': 'user', 'content': '用户指令：' + text}
            self.assertEqual(left, right, name)

    def test_short_budget(self):
        codec = candidates.Candidate(tb.scene(self.cases[0]), 'short512')
        for invalid in (None, True, 0, -1, 512):
            with self.assertRaises(ValueError):
                codec.packet('去码头', prompt_tokens=invalid)
        for size, limit in ((100, 256), (438, 74), (511, 1)):
            self.assertEqual(codec.packet('去码头', prompt_tokens=size)['max_tokens'], limit)


if __name__ == '__main__':
    unittest.main()
