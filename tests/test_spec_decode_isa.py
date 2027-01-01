"""Numerical integration through the team's existing LFM3 compiler/ISA adapter."""

import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.spec_decode.lfm3_target import (
    LFM3ISATarget, NumpyCheckpoint, RandomWeights, reduced_architecture,
)
from tools.spec_decode.run_isa import compare


class ISATests(unittest.TestCase):
    def test_all_e4_a_paths_match_real_numerical_isa(self):
        a = reduced_architecture()
        target = LFM3ISATarget(a, RandomWeights(a))
        result = compare(target, [1, 2, 3, 1], max_new=8)
        self.assertTrue(result["passed"])
        self.assertEqual(len(result["cases"]), 8)
        self.assertEqual(result["reference_steps"][-1]["position"], 10)
        self.assertTrue(all(step["static_instructions"] > 100
                            for step in result["reference_steps"]))
        # Ensure forced cases actually exercise their intended acceptance points.
        by_name = {c["case"]: c for c in result["cases"]}
        for gamma in (1, 3):
            full = by_name[f"oracle-g{gamma}-reject-None"]["rounds"][0]
            self.assertEqual(full["accepted_drafts"], gamma)
            for reject in range(gamma):
                trace = by_name[f"oracle-g{gamma}-reject-{reject}"]["rounds"][0]
                self.assertEqual(trace["accepted_drafts"], reject)
                self.assertEqual(len(trace["emitted_ids"]), reject + 1)

    def test_mixed_quantization_and_eos(self):
        a = reduced_architecture()
        target = LFM3ISATarget(a, RandomWeights(a), mode="mixed-subvocab")
        first = compare(target, [1, 2], max_new=3, cover_forced=False)
        eos = first["reference_ids"][1]
        result = compare(target, [1, 2], max_new=5, eos_ids=(eos,), cover_forced=False)
        self.assertEqual(result["reference_ids"][-1], eos)
        self.assertTrue(result["passed"])

    def test_output_subset_uses_global_ids_and_excludes_padding(self):
        a = reduced_architecture()
        ids = [127, 3, 19, 0, 62]
        target = LFM3ISATarget(a, RandomWeights(a), vocab_ids=ids)
        result = compare(target, [1, 2], max_new=4, cover_forced=False)
        self.assertTrue(set(result["reference_ids"]).issubset(ids))
        self.assertTrue(result["passed"])


class CheckpointTests(unittest.TestCase):
    def test_numpy_checkpoint_f32_f16_bf16_and_language_prefix(self):
        # Create actual safetensors bytes; no torch/safetensors dependency required.
        with tempfile.TemporaryDirectory() as folder:
            values = np.array([1.0, -2.0, 0.5], dtype="<f4")
            payloads = {"F32": values.tobytes(), "F16": values.astype("<f2").tobytes(),
                        "BF16": (values.view("<u4") >> 16).astype("<u2").tobytes()}
            data = bytearray()
            header = {}
            for dtype, raw in payloads.items():
                key = f"model.language_model.{dtype}"
                header[key] = {"dtype": dtype, "shape": [3],
                               "data_offsets": [len(data), len(data) + len(raw)]}
                data.extend(raw)
            encoded = json.dumps(header).encode()
            path = Path(folder) / "model.safetensors"
            path.write_bytes(struct.pack("<Q", len(encoded)) + encoded + data)
            with NumpyCheckpoint(folder) as reader:
                for dtype in payloads:
                    np.testing.assert_array_equal(reader[f"model.{dtype}"], values)
            # Reader has not changed the checkpoint.
            self.assertEqual(path.read_bytes(), struct.pack("<Q", len(encoded)) + encoded + data)

    def test_missing_checkpoint_is_explicit(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                NumpyCheckpoint(folder)


if __name__ == "__main__":
    unittest.main()
